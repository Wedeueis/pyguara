//! Decoding and resampling for the native audio backend.
//!
//! The first native code with **no Python counterpart**: `pygame.mixer` cannot
//! pitch-shift at all, so there is no second store to run a parity suite
//! against, and `tests/test_native_audio.py` asserts against constructed PCM
//! and measured properties instead. That is also why everything here is a
//! pure function from samples to samples with no device anywhere near it --
//! the offline sink ADR 0004 asks of a backend with no reference is simply
//! that the mix's inputs are bytes a test can read.
//!
//! The mixer that plays what this decodes, and owns the device, is
//! `mixer.rs`.
//!
//! Resampling is **linear interpolation**, so a pitch above 1.0 aliases a
//! little rather than being band-limited. Pitch here is SFX variation of a
//! few percent, where that is inaudible; it is the first thing to replace if
//! the range in use widens.

use std::fs::File;
use std::path::Path;

use pyo3::exceptions::{PyOSError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use symphonia::core::audio::SampleBuffer;
use symphonia::core::codecs::{CODEC_TYPE_NULL, DecoderOptions};
use symphonia::core::errors::Error as SymphoniaError;
use symphonia::core::formats::{FormatOptions, FormatReader};
use symphonia::core::io::{MediaSource, MediaSourceStream};
use symphonia::core::meta::MetadataOptions;
use symphonia::core::probe::Hint;

const BYTES_PER_SAMPLE: usize = 2;

/// Decodes a file a packet at a time.
pub(crate) struct Decoder {
    name: String,
    format: Box<dyn FormatReader>,
    codec: Box<dyn symphonia::core::codecs::Decoder>,
    track: u32,
    buffer: Option<SampleBuffer<i16>>,
}

/// One packet's samples, interleaved, with the rate and channel count of them.
pub(crate) struct Packet<'a> {
    pub samples: &'a [i16],
    pub rate: u32,
    pub channels: usize,
}

impl Decoder {
    /// Open a source. `name` is its path: a hint to the format, and what an
    /// error names.
    pub fn open(source: Box<dyn MediaSource>, name: &str) -> Result<Self, String> {
        let stream = MediaSourceStream::new(source, Default::default());
        let mut hint = Hint::new();
        if let Some(extension) = Path::new(name).extension().and_then(|e| e.to_str()) {
            hint.with_extension(extension);
        }
        let format_options = FormatOptions {
            enable_gapless: true,
            ..Default::default()
        };
        let probed = symphonia::default::get_probe()
            .format(&hint, stream, &format_options, &MetadataOptions::default())
            .map_err(|error| format!("{name}: {error}"))?;
        let track = probed
            .format
            .tracks()
            .iter()
            .find(|track| track.codec_params.codec != CODEC_TYPE_NULL)
            .ok_or_else(|| format!("{name}: no decodable audio track"))?;
        let codec = symphonia::default::get_codecs()
            .make(&track.codec_params, &DecoderOptions::default())
            .map_err(|error| format!("{name}: {error}"))?;
        let track = track.id;
        Ok(Self { name: name.to_owned(), format: probed.format, codec, track, buffer: None })
    }

    /// The next packet's samples, or None at the end.
    pub fn next(&mut self) -> Result<Option<Packet<'_>>, String> {
        loop {
            let packet = match self.format.next_packet() {
                Ok(packet) => packet,
                // How every format reader reports the end of the stream.
                Err(SymphoniaError::IoError(error))
                    if error.kind() == std::io::ErrorKind::UnexpectedEof =>
                {
                    return Ok(None);
                }
                Err(error) => return Err(format!("{}: {error}", self.name)),
            };
            if packet.track_id() != self.track {
                continue;
            }
            let decoded = match self.codec.decode(&packet) {
                Ok(decoded) => decoded,
                // One corrupt packet is a click, not an unusable file.
                Err(SymphoniaError::DecodeError(_)) => continue,
                Err(error) => return Err(format!("{}: {error}", self.name)),
            };
            let spec = *decoded.spec();
            let channels = spec.channels.count();
            let capacity = decoded.capacity() as u64;
            let target = self.buffer.get_or_insert_with(|| SampleBuffer::new(capacity, spec));
            if (target.capacity() as u64) < capacity * channels as u64 {
                *target = SampleBuffer::new(capacity, spec);
            }
            target.copy_interleaved_ref(decoded);
            let samples = self.buffer.as_ref().expect("it was just filled").samples();
            return Ok(Some(Packet { samples, rate: spec.rate, channels }));
        }
    }
}

/// Decode a whole file to interleaved signed 16-bit samples.
///
/// Returns the samples with the file's own rate and channel count.
fn decode_to_samples(path: &str) -> Result<(Vec<i16>, u32, usize), String> {
    let file = File::open(path).map_err(|error| format!("{path}: {error}"))?;
    decode_source(Box::new(file), path)
}

/// Decode audio held in memory, as `decode_to_samples` decodes a file.
fn decode_bytes_to_samples(data: Vec<u8>, name: &str) -> Result<(Vec<i16>, u32, usize), String> {
    decode_source(Box::new(std::io::Cursor::new(data)), name)
}

fn decode_source(source: Box<dyn MediaSource>, name: &str) -> Result<(Vec<i16>, u32, usize), String> {
    let mut decoder = Decoder::open(source, name)?;
    let mut samples: Vec<i16> = Vec::new();
    let (mut rate, mut channels) = (0, 0);
    while let Some(packet) = decoder.next()? {
        samples.extend_from_slice(packet.samples);
        (rate, channels) = (packet.rate, packet.channels);
    }
    if channels == 0 {
        return Err(format!("{name}: no audio decoded"));
    }
    Ok((samples, rate, channels))
}

/// Map one interleaved frame to `dst` channels.
///
/// Mono spreads to every output; several channels to mono averages them;
/// anything else keeps the first `dst`, repeating the last if there are fewer.
fn map_frame(frame: &[i16], dst: usize, out: &mut [i32]) {
    if dst == 1 && frame.len() > 1 {
        let sum: i32 = frame.iter().map(|&sample| i32::from(sample)).sum();
        out[0] = sum / frame.len() as i32;
        return;
    }
    for (index, slot) in out.iter_mut().enumerate().take(dst) {
        *slot = i32::from(frame[index.min(frame.len() - 1)]);
    }
}

/// Resample interleaved samples by linear interpolation.
///
/// Positions are computed from the output index rather than accumulated, so
/// a long clip does not drift by the rounding of `step`. The output ends at
/// the last position inside the input, so `step == 1.0` is the identity.
pub(crate) fn resample(
    input: &[i16],
    src_channels: usize,
    dst_channels: usize,
    step: f64,
) -> Vec<i16> {
    let frames = input.len() / src_channels;
    if frames == 0 {
        return Vec::new();
    }
    let out_frames = ((frames - 1) as f64 / step).floor() as usize + 1;
    let mut output = Vec::with_capacity(out_frames * dst_channels);
    let mut left = vec![0i32; dst_channels];
    let mut right = vec![0i32; dst_channels];

    for index in 0..out_frames {
        let position = index as f64 * step;
        let whole = position as usize;
        let fraction = position - whole as f64;
        let next = (whole + 1).min(frames - 1);
        map_frame(
            &input[whole * src_channels..(whole + 1) * src_channels],
            dst_channels,
            &mut left,
        );
        map_frame(
            &input[next * src_channels..(next + 1) * src_channels],
            dst_channels,
            &mut right,
        );
        for channel in 0..dst_channels {
            output.push(between(left[channel], right[channel], fraction));
        }
    }
    output
}

/// Turns samples that arrive a packet at a time into stereo float at another
/// rate, as `resample` would turn all of them at once.
pub(crate) struct Resampler {
    channels: usize,
    step: f64,
    /// The next frame to put out, counted from the start.
    next: u64,
    /// Frames of input that are finished with, and those that are not.
    dropped: usize,
    kept: Vec<i16>,
}

impl Resampler {
    pub fn new(channels: usize, from_rate: u32, to_rate: u32) -> Self {
        let step = f64::from(from_rate) / f64::from(to_rate);
        Self { channels, step, next: 0, dropped: 0, kept: Vec::new() }
    }

    /// Take more input, and append the output it completes.
    pub fn push(&mut self, input: &[i16], out: &mut Vec<f32>) {
        if self.step == 1.0 && self.channels == 2 {
            out.extend(input.iter().map(|&sample| to_float(sample)));
            return;
        }
        self.kept.extend_from_slice(input);
        self.run(None, out);
    }

    /// Append what is left, now that there is no more input.
    pub fn finish(&mut self, out: &mut Vec<f32>) {
        let frames = self.dropped + self.kept.len() / self.channels;
        if !self.kept.is_empty() {
            self.run(Some(((frames - 1) as f64 / self.step).floor() as u64 + 1), out);
        }
    }

    /// Put out frames up to `end`, or as many as have the one after them.
    fn run(&mut self, end: Option<u64>, out: &mut Vec<f32>) {
        let frames = self.dropped + self.kept.len() / self.channels;
        let (mut left, mut right) = ([0i32; 2], [0i32; 2]);
        loop {
            let position = self.next as f64 * self.step;
            let whole = position as usize;
            if end.map_or(whole + 1 >= frames, |end| self.next >= end) {
                break;
            }
            let frame = |index: usize| {
                let at = (index - self.dropped) * self.channels;
                &self.kept[at..at + self.channels]
            };
            map_frame(frame(whole), 2, &mut left);
            map_frame(frame((whole + 1).min(frames - 1)), 2, &mut right);
            for channel in 0..2 {
                out.push(to_float(between(left[channel], right[channel], position - whole as f64)));
            }
            self.next += 1;
        }
        let done = ((self.next as f64 * self.step) as usize).min(frames) - self.dropped;
        self.kept.drain(..done * self.channels);
        self.dropped += done;
    }
}

/// A sample as the mixer has it.
pub(crate) fn to_float(sample: i16) -> f32 {
    f32::from(sample) / 32768.0
}

/// The sample a fraction of the way from one to the next.
fn between(from: i32, to: i32, fraction: f64) -> i16 {
    let (from, to) = (f64::from(from), f64::from(to));
    let value = (from + (to - from) * fraction).round();
    value.clamp(f64::from(i16::MIN), f64::from(i16::MAX)) as i16
}

fn samples_to_bytes(samples: &[i16]) -> Vec<u8> {
    let mut bytes = Vec::with_capacity(samples.len() * BYTES_PER_SAMPLE);
    for sample in samples {
        bytes.extend_from_slice(&sample.to_le_bytes());
    }
    bytes
}

fn bytes_to_samples(bytes: &[u8]) -> Vec<i16> {
    bytes
        .as_chunks::<BYTES_PER_SAMPLE>()
        .0
        .iter()
        .map(|&pair| i16::from_le_bytes(pair))
        .collect()
}

/// Decode an audio file to PCM.
///
/// Args:
///     path: The file. Its extension is a hint; the content decides.
///
/// Returns:
///     `(pcm, rate, channels)`: interleaved little-endian signed 16-bit
///     samples, with the file's own rate and channel count.
///
/// Raises:
///     OSError: If the file cannot be read or holds no decodable audio.
#[pyfunction]
pub fn decode_audio<'py>(
    py: Python<'py>,
    path: &str,
) -> PyResult<(Bound<'py, PyBytes>, u32, usize)> {
    let (samples, rate, channels) = py
        .detach(|| decode_to_samples(path))
        .map_err(PyOSError::new_err)?;
    let bytes = py.detach(|| samples_to_bytes(&samples));
    Ok((PyBytes::new(py, &bytes), rate, channels))
}

/// Decode audio held in memory to interleaved signed 16-bit PCM.
///
/// What a packed asset is decoded with; see `decode_audio`.
///
/// Args:
///     data: The file's contents.
///     name: The asset's path: its extension is a hint to the format
///         probe, and it names the asset in errors.
///
/// Returns:
///     `(pcm, rate, channels)`, as `decode_audio`.
///
/// Raises:
///     OSError: If the bytes hold no decodable audio.
#[pyfunction]
pub fn decode_audio_bytes<'py>(
    py: Python<'py>,
    data: Vec<u8>,
    name: &str,
) -> PyResult<(Bound<'py, PyBytes>, u32, usize)> {
    let name = name.to_owned();
    let (samples, rate, channels) = py
        .detach(|| decode_bytes_to_samples(data, &name))
        .map_err(PyOSError::new_err)?;
    let bytes = py.detach(|| samples_to_bytes(&samples));
    Ok((PyBytes::new(py, &bytes), rate, channels))
}

/// Convert PCM to another rate, channel count and playback rate.
///
/// Pitch is resampling, so **a pitch above 1.0 also shortens the sound**.
///
/// Args:
///     pcm: Interleaved little-endian signed 16-bit samples.
///     src_rate: The rate `pcm` is at.
///     src_channels: The channel count of `pcm`.
///     dst_rate: The rate to produce.
///     dst_channels: The channel count to produce.
///     pitch: Playback rate multiplier; 1.0 keeps the sound's own pitch.
///
/// Returns:
///     The converted PCM, in the same sample format.
///
/// Raises:
///     ValueError: If a rate, a channel count or `pitch` is not positive, or
///         `pcm` is not a whole number of frames.
#[pyfunction]
#[pyo3(signature = (pcm, src_rate, src_channels, dst_rate, dst_channels, pitch=1.0))]
pub fn resample_pcm<'py>(
    py: Python<'py>,
    pcm: &[u8],
    src_rate: u32,
    src_channels: usize,
    dst_rate: u32,
    dst_channels: usize,
    pitch: f64,
) -> PyResult<Bound<'py, PyBytes>> {
    if src_rate == 0 || dst_rate == 0 || src_channels == 0 || dst_channels == 0 {
        return Err(PyValueError::new_err(
            "rates and channel counts must be positive",
        ));
    }
    if !(pitch.is_finite() && pitch > 0.0) {
        return Err(PyValueError::new_err(format!(
            "pitch must be positive, got {pitch}"
        )));
    }
    if !pcm.len().is_multiple_of(BYTES_PER_SAMPLE * src_channels) {
        return Err(PyValueError::new_err(format!(
            "{} bytes is not a whole number of {src_channels}-channel frames",
            pcm.len()
        )));
    }
    let step = f64::from(src_rate) / f64::from(dst_rate) * pitch;
    let bytes = py.detach(|| {
        let samples = bytes_to_samples(pcm);
        samples_to_bytes(&resample(&samples, src_channels, dst_channels, step))
    });
    Ok(PyBytes::new(py, &bytes))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_packet_at_a_time_resamples_as_the_whole_does() {
        let input: Vec<i16> = (0..6000).map(|n: i32| ((n * 7919) % 60_001 - 30_000) as i16).collect();
        for channels in [1, 2, 3] {
            for (from, to) in [(44_100, 44_100), (22_050, 48_000), (48_000, 44_100), (96_000, 11_025)] {
                for packet in [1, 7, 512, 9999] {
                    let mut resampler = Resampler::new(channels, from, to);
                    let mut out = Vec::new();
                    for part in input.chunks(packet * channels) {
                        resampler.push(part, &mut out);
                        assert!(resampler.kept.len() < (packet + 20) * channels);
                    }
                    resampler.finish(&mut out);
                    let whole = resample(&input, channels, 2, f64::from(from) / f64::from(to));
                    let whole: Vec<f32> = whole.into_iter().map(to_float).collect();
                    assert_eq!(out, whole, "{channels} channels, {from} to {to}, by {packet}");
                }
            }
        }
    }
}
