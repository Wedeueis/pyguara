//! Decodes a track as it is heard.
//!
//! A thread for each track keeps a ring of about a second of it full. The ring
//! holds a stereo pair for every layer, frame by frame, so the layers of a
//! piece cannot drift apart, whatever each takes to decode. The thread ends with
//! the track: at its last frame, when it is replaced before it has started, or
//! once the engine's end of the ring is gone.

use std::fs::File;
use std::io::{Cursor, Read, Result as IoResult, Seek, SeekFrom};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::Duration;

use pyo3::prelude::*;
use pyo3::pybacked::PyBackedBytes;
use rtrb::{Consumer, Producer, RingBuffer};
use symphonia::core::io::MediaSource;

use super::engine::BLOCK;
use crate::audio::{Decoder, Resampler};

/// Frames handed over at a time.
const CHUNK: usize = 1024;
/// How often a thread with a full ring looks for room. The ring lasts far longer.
const NAP: Duration = Duration::from_millis(20);

/// Where a layer's encoded audio is.
#[derive(FromPyObject)]
pub enum Source {
    /// `(name, file, offset, size)`: part of a file, or all of it.
    Part(String, String, u64, u64),
    /// `(name, bytes)`.
    Held(String, Shared),
}

/// Bytes Python made, shared by every pass over them.
#[derive(Clone)]
pub struct Shared(Arc<PyBackedBytes>);

impl AsRef<[u8]> for Shared {
    fn as_ref(&self) -> &[u8] {
        &self.0
    }
}

impl<'py> FromPyObject<'py> for Shared {
    fn extract_bound(object: &Bound<'py, PyAny>) -> PyResult<Self> {
        Ok(Self(Arc::new(object.extract()?)))
    }
}

/// Part of a file, as if it were all of one.
struct Part {
    file: File,
    offset: u64,
    size: u64,
    at: u64,
}

impl Read for Part {
    fn read(&mut self, buffer: &mut [u8]) -> IoResult<usize> {
        let left = usize::try_from(self.size - self.at).unwrap_or(usize::MAX);
        let most = buffer.len().min(left);
        let read = self.file.read(&mut buffer[..most])?;
        self.at += read as u64;
        Ok(read)
    }
}

impl Seek for Part {
    fn seek(&mut self, to: SeekFrom) -> IoResult<u64> {
        let (from, by) = match to {
            SeekFrom::Start(at) => (at, 0),
            SeekFrom::Current(by) => (self.at, by),
            SeekFrom::End(by) => (self.size, by),
        };
        let at = from.checked_add_signed(by).ok_or(std::io::ErrorKind::InvalidInput)?.min(self.size);
        self.file.seek(SeekFrom::Start(self.offset + at))?;
        self.at = at;
        Ok(at)
    }
}

impl MediaSource for Part {
    fn is_seekable(&self) -> bool {
        true
    }

    fn byte_len(&self) -> Option<u64> {
        Some(self.size)
    }
}

/// One layer being decoded.
struct Layer {
    decoder: Decoder,
    /// Made by the first packet, and again if the rate or the channels change.
    resampler: Option<(u32, usize, Resampler)>,
    /// Decoded and not handed over yet, from `taken` on.
    samples: Vec<f32>,
    taken: usize,
    ended: bool,
}

impl Layer {
    fn frames(&self) -> usize {
        (self.samples.len() - self.taken) / 2
    }

    /// Decode until `CHUNK` frames are waiting, or the layer has ended.
    fn fill(&mut self, rate: u32) -> Result<(), String> {
        self.samples.drain(..self.taken);
        self.taken = 0;
        while self.frames() < CHUNK && !self.ended {
            let Some(packet) = self.decoder.next()? else {
                self.ended = true;
                break;
            };
            let kind = (packet.rate, packet.channels);
            if kind.0 == 0 || kind.1 == 0 {
                continue;
            }
            if !matches!(&self.resampler, Some((from, channels, _)) if (*from, *channels) == kind) {
                finish(&mut self.resampler, &mut self.samples);
                self.resampler = Some((kind.0, kind.1, Resampler::new(kind.1, kind.0, rate)));
            }
            if let Some((_, _, resampler)) = &mut self.resampler {
                resampler.push(packet.samples, &mut self.samples);
            }
        }
        if self.ended {
            finish(&mut self.resampler, &mut self.samples);
        }
        Ok(())
    }

    /// The next frame, or silence after the last.
    fn next(&mut self) -> [f32; 2] {
        if self.frames() == 0 {
            return [0.0; 2];
        }
        self.taken += 2;
        [self.samples[self.taken - 2], self.samples[self.taken - 1]]
    }
}

/// Put out the last of what a resampler holds, and let it go.
fn finish(resampler: &mut Option<(u32, usize, Resampler)>, samples: &mut Vec<f32>) {
    if let Some((_, _, mut resampler)) = resampler.take() {
        resampler.finish(samples);
    }
}

impl Source {
    fn open(&self) -> Result<Layer, String> {
        let (source, name): (Box<dyn MediaSource>, &str) = match self {
            Source::Part(name, file, offset, size) => {
                let failed = |error| format!("{name}: {error}");
                let mut part = Part { file: File::open(file).map_err(failed)?, offset: *offset, size: *size, at: 0 };
                part.rewind().map_err(failed)?;
                (Box::new(part), name)
            }
            Source::Held(name, bytes) => (Box::new(Cursor::new(bytes.clone())), name),
        };
        let decoder = Decoder::open(source, name)?;
        Ok(Layer { decoder, resampler: None, samples: Vec::new(), taken: 0, ended: false })
    }
}

/// Whether a track is still wanted, and its thread, to wake it.
///
/// Dropping it ends the thread soon, and does not wait for that.
pub struct Handle {
    cancelled: Arc<AtomicBool>,
    thread: thread::Thread,
}

impl Handle {
    /// Have the thread look at once for room in its ring.
    pub fn wake(&self) {
        self.thread.unpark();
    }
}

impl Drop for Handle {
    fn drop(&mut self) {
        self.cancelled.store(true, Ordering::Relaxed);
        self.thread.unpark();
    }
}

/// How a track comes to be heard, or why it does not.
pub type Outcome = Result<Consumer<f32>, String>;

/// Start decoding a track on a thread of its own.
///
/// `ready` is called once: with the track's ring when enough of it is decoded to
/// start on, or with why there is none. The thread is given back too, for whoever
/// must know that it has let go of its sources.
pub fn stream(
    sources: Vec<Source>,
    rate: u32,
    looping: bool,
    ready: impl FnOnce(Outcome) + Send + 'static,
) -> Result<(Handle, thread::JoinHandle<()>), String> {
    let cancelled = Arc::new(AtomicBool::new(false));
    let flag = cancelled.clone();
    let decoding = thread::Builder::new()
        .name("pyguara-music".to_owned())
        .spawn(move || {
            let width = 2 * sources.len();
            let frames = (rate as usize).max(4 * BLOCK);
            let (ring, taken) = RingBuffer::new(frames * width);
            let mut feed = Feed { ring, width, begin: Some((taken, ready)), start: frames / 4, cancelled: flag };
            // A decoder that panics on a file must not leave the game waiting.
            let run = std::panic::AssertUnwindSafe(|| feed.run(&sources, rate, looping));
            let ended = std::panic::catch_unwind(run)
                .unwrap_or_else(|_| Err("could not be decoded: its decoder failed".to_owned()));
            feed.end(ended);
        })
        .map_err(|error| format!("has no thread to decode on: {error}"))?;
    let thread = decoding.thread().clone();
    Ok((Handle { cancelled, thread }, decoding))
}

/// The thread's end of a track.
struct Feed<F: FnOnce(Outcome)> {
    ring: Producer<f32>,
    width: usize,
    /// The other end, until there is enough in the ring to start.
    begin: Option<(Consumer<f32>, F)>,
    /// How many frames that is.
    start: usize,
    cancelled: Arc<AtomicBool>,
}

impl<F: FnOnce(Outcome)> Feed<F> {
    /// Decode the track into the ring, pass after pass if it loops.
    fn run(&mut self, sources: &[Source], rate: u32, looping: bool) -> Result<(), String> {
        loop {
            let mut layers = sources.iter().map(Source::open).collect::<Result<Vec<_>, _>>()?;
            let mut frames = 0;
            loop {
                layers.iter_mut().try_for_each(|layer| layer.fill(rate))?;
                // Up to where a layer needs decoding again. One that has ended
                // is silent until the longest has.
                let playing = layers.iter().filter(|layer| !layer.ended).map(Layer::frames).min();
                let left = || layers.iter().map(Layer::frames).max().unwrap_or(0);
                let count = playing.unwrap_or_else(left).min(CHUNK);
                if count == 0 {
                    break;
                }
                if !self.put(&mut layers, count) {
                    return Ok(());
                }
                frames += count;
            }
            if frames == 0 {
                return Err("holds no audio".to_owned());
            }
            if !looping {
                return Ok(());
            }
        }
    }

    /// Hand over frames once there is room. Returns false if nobody wants them.
    fn put(&mut self, layers: &mut [Layer], frames: usize) -> bool {
        let samples = frames * self.width;
        loop {
            if self.cancelled.load(Ordering::Relaxed) || self.ring.is_abandoned() {
                return false;
            }
            if self.ring.slots() >= samples {
                break;
            }
            thread::park_timeout(NAP);
        }
        let Ok(chunk) = self.ring.write_chunk_uninit(samples) else {
            return false;
        };
        let count = layers.len();
        chunk.fill_from_iter((0..frames * count).flat_map(|index| layers[index % count].next()));
        let waiting = self.ring.buffer().capacity() - self.ring.slots();
        if waiting >= self.start * self.width {
            self.begin(None);
        }
        true
    }

    /// Say that the track can start, or why it cannot, if that is not known yet.
    fn begin(&mut self, failed: Option<String>) {
        if let Some((ring, ready)) = self.begin.take() {
            ready(failed.map_or(Ok(ring), Err));
        }
    }

    fn end(mut self, ended: Result<(), String>) {
        match ended {
            Err(reason) if self.begin.is_none() => {
                eprintln!("pyguara audio: music {reason}; it ends there");
            }
            Err(reason) => self.begin(Some(reason)),
            // A short track is all in the ring already.
            Ok(()) => self.begin(None),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use std::sync::mpsc;

    /// A mono WAV of samples counting up from `from`.
    fn counting(path: &std::path::Path, from: i16, frames: i16, before: &[u8]) -> Source {
        let data: Vec<u8> = (from..from + frames).flat_map(i16::to_le_bytes).collect();
        let mut wav = Vec::new();
        wav.extend_from_slice(b"RIFF");
        wav.extend_from_slice(&(36 + data.len() as u32).to_le_bytes());
        wav.extend_from_slice(b"WAVEfmt \x10\0\0\0\x01\0\x01\0");
        wav.extend_from_slice(&8000u32.to_le_bytes());
        wav.extend_from_slice(&16000u32.to_le_bytes());
        wav.extend_from_slice(b"\x02\0\x10\0data");
        wav.extend_from_slice(&(data.len() as u32).to_le_bytes());
        wav.extend_from_slice(&data);
        let mut file = File::create(path).expect("a temporary file");
        for part in [before, &wav, b"after it"] {
            file.write_all(part).expect("it was just made");
        }
        let file = path.to_str().expect("it is text").to_owned();
        Source::Part("count.wav".to_owned(), file, before.len() as u64, wav.len() as u64)
    }

    fn folder(name: &str) -> std::path::PathBuf {
        let folder = std::env::temp_dir().join(format!("pyguara-music-{name}-{}", std::process::id()));
        std::fs::create_dir_all(&folder).expect("a temporary folder");
        folder
    }

    fn started(sources: Vec<Source>, looping: bool) -> (Handle, Outcome) {
        let (tell, told) = mpsc::channel();
        let handle = stream(sources, 8000, looping, move |outcome| {
            let _ = tell.send(outcome);
        });
        (handle.expect("there is a thread").0, told.recv().expect("it says how it went"))
    }

    #[test]
    fn layers_of_two_lengths_loop_together() {
        let folder = folder("layers");
        let long = counting(&folder.join("long.wav"), 1, 3000, b"");
        let short = counting(&folder.join("short.wav"), 10_001, 700, b"in the middle of a file");
        let (_handle, ring) = started(vec![long, short], true);
        let mut ring = ring.expect("it decodes");
        let mut heard = Vec::new();
        while heard.len() < 4 * 20_000 {
            match ring.pop() {
                Ok(sample) => heard.push((sample * 32768.0) as i32),
                Err(_) => thread::yield_now(),
            }
        }
        for (index, frame) in heard.as_chunks::<4>().0.iter().enumerate() {
            let at = (index % 3000) as i32;
            let second = if at < 700 { 10_001 + at } else { 0 };
            assert_eq!(*frame, [at + 1, at + 1, second, second], "frame {index}");
        }
        let _ = std::fs::remove_dir_all(folder);
    }

    #[test]
    fn a_track_heard_once_ends_with_its_last_frame() {
        let folder = folder("once");
        let (_handle, ring) = started(vec![counting(&folder.join("a.wav"), 1, 50, b"")], false);
        let ring = ring.expect("it decodes");
        while !ring.is_abandoned() {
            thread::yield_now();
        }
        assert_eq!(ring.slots(), 100);
        let _ = std::fs::remove_dir_all(folder);
    }

    #[test]
    fn a_track_nobody_wants_any_more_stops_being_decoded() {
        let folder = folder("cancel");
        for drop_the_ring in [true, false] {
            let source = counting(&folder.join("a.wav"), 1, 3000, b"");
            let (handle, ring) = started(vec![source], true);
            let mut ring = Some(ring.expect("it decodes"));
            let mut handle = Some(handle);
            let cancelled = Arc::downgrade(&handle.as_ref().expect("it is held").cancelled);
            if drop_the_ring {
                drop(ring.take());
            } else {
                drop(handle.take());
            }
            let mut naps = 0;
            // Only the thread's own hold on the flag is left to go.
            while cancelled.strong_count() > usize::from(drop_the_ring) {
                thread::sleep(Duration::from_millis(5));
                naps += 1;
                assert!(naps < 1000, "the thread is still there");
            }
        }
        let _ = std::fs::remove_dir_all(folder);
    }

    #[test]
    fn a_file_that_is_no_music_says_so() {
        let gone = Source::Part("file.ogg".to_owned(), "/no/such".to_owned(), 0, 10);
        assert!(started(vec![gone], true).1.is_err_and(|why| why.contains("file.ogg")));
        let folder = folder("empty");
        let empty = counting(&folder.join("a.wav"), 1, 0, b"");
        assert!(started(vec![empty], true).1.is_err());
        let _ = std::fs::remove_dir_all(folder);
    }
}
