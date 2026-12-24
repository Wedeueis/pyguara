//! The sound card on Windows and macOS, through cpal.

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{FromSample, SampleFormat, SizedSample, StreamConfig};

use super::engine::{BLOCK, Engine};

pub type Stream = cpal::Stream;

/// Open the default output device at its own rate.
///
/// Returns the stream (playing), the rate it runs at, and its name.
pub fn open(engine: Engine) -> Result<(Stream, u32, String), String> {
    let host = cpal::default_host();
    let device = host
        .default_output_device()
        .ok_or_else(|| "no output device".to_owned())?;
    let name = device
        .description()
        .map(|description| description.to_string())
        .unwrap_or_else(|_| "output device".to_owned());
    let supported = device.default_output_config().map_err(|error| error.to_string())?;
    let format = supported.sample_format();
    let config: StreamConfig = supported.into();
    let rate = config.sample_rate;
    let stream = match format {
        SampleFormat::F32 => build::<f32>(&device, config, engine),
        SampleFormat::I16 => build::<i16>(&device, config, engine),
        SampleFormat::U16 => build::<u16>(&device, config, engine),
        SampleFormat::I32 => build::<i32>(&device, config, engine),
        other => Err(format!("the device wants {other:?} samples")),
    }?;
    stream.play().map_err(|error| error.to_string())?;
    Ok((stream, rate, name))
}

fn build<T>(device: &cpal::Device, config: StreamConfig, mut engine: Engine) -> Result<Stream, String>
where
    T: SizedSample + FromSample<f32>,
{
    let channels = usize::from(config.channels).max(1);
    let mut mix = vec![0.0f32; BLOCK * 2];
    device
        .build_output_stream(
            config,
            move |data: &mut [T], _| {
                for block in data.chunks_mut(BLOCK * channels) {
                    let mix = &mut mix[..block.len() / channels * 2];
                    engine.render(mix);
                    for (frame, pair) in block.chunks_exact_mut(channels).zip(mix.chunks_exact(2)) {
                        if channels == 1 {
                            frame[0] = T::from_sample((pair[0] + pair[1]) * 0.5);
                            continue;
                        }
                        frame[0] = T::from_sample(pair[0]);
                        frame[1] = T::from_sample(pair[1]);
                        frame[2..].fill(T::from_sample(0.0));
                    }
                }
            },
            |error| eprintln!("pyguara audio: {error}"),
            None,
        )
        .map_err(|error| error.to_string())
}
