//! The native audio backend's mixer, and the device it plays to.
//!
//! Voices are summed into one stereo stream and written to the sound card.
//! Owning that is what makes three things simple:
//!
//! - **Pitch is continuous.** A voice steps through its clip by its pitch,
//!   interpolating linearly, so there is no rendered copy per pitch to
//!   quantise and cache.
//! - **Loop regions are native.** A voice wraps from its loop end to its
//!   loop start in the same sample loop that plays it: no queued segments,
//!   no frame-rate dependence, no seam.
//! - **Music decodes off the frame.** A track is decoded on a worker thread
//!   and starts when it is ready, fading in.
//!
//! Policy stays in Python (`NativeAudioSystem`): which bus a sound is on,
//! how loud that makes it, which voice to steal. A voice here has a gain
//! per side and a group that can be paused, and nothing else.
//!
//! **Two halves.** `engine::Engine` holds the voices and mixes them. It is
//! owned by whatever takes the mix, and takes no lock there. `Control` is
//! the game's half: it sends requests through a ring, and frees what comes
//! back through another. It is behind a mutex, which only the game's thread
//! and the decoding threads ever take. So what the game sees is what it
//! asked for: a voice it stopped is not playing, though the device may have
//! a block of it left.
//!
//! **Three outputs.** The device (the `audio-output` feature, on in every
//! wheel): cpal on Windows and macOS, and on Linux ALSA loaded at run time,
//! so the extension never links `libasound`. A silent clock, when there is
//! no device or the feature is off: it renders and discards in real time,
//! so a sound still ends when it would have. And offline, where nothing
//! runs until `render` is called, which is what tests and
//! `tools/audio_capture.py` use.

use std::collections::{HashMap, VecDeque};
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread;

use pyo3::exceptions::{PyIndexError, PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyBytes;

use crate::audio;

#[cfg(all(feature = "audio-output", target_os = "linux"))]
#[path = "mixer/device_alsa.rs"]
mod device;
#[cfg(all(feature = "audio-output", not(target_os = "linux")))]
#[path = "mixer/device_cpal.rs"]
mod device;
mod engine;
mod output;

use engine::{Command, Duck, Engine, Fade, GROUP_MUSIC, GROUPS, Link, MAX_EFFECTS, MAX_MUSIC, Voice};

/// The most layers one track may have.
const MAX_LAYERS: usize = 32;
/// Far past any pitch that is a variation, and near enough that a cursor
/// stays exact.
const MAX_PITCH: f64 = 1024.0;

/// Decoded audio, stereo float at the mixer's rate, shared by every voice
/// playing it.
#[pyclass(frozen)]
pub struct MixerClip {
    samples: Arc<Vec<f32>>,
}

#[pymethods]
impl MixerClip {
    /// Its length in frames.
    #[getter]
    fn frames(&self) -> usize {
        self.samples.len() / 2
    }
}

/// A track's id and the level each of its layers was last asked to be at.
#[derive(Default)]
struct Track {
    id: u64,
    levels: Vec<f32>,
}

/// The game's half of the mixer.
struct Control {
    /// The way to the engine; None once the mixer is closed.
    link: Option<Link>,
    /// Requests the ring had no room for, in order.
    backlog: VecDeque<Command>,
    /// The voices playing, as the game knows it, and the track of each: 0
    /// for an effect.
    playing: HashMap<u64, u64>,
    /// The engine's voices, stopped ones it has not given back included.
    effects_used: usize,
    music_used: usize,
    last_id: u64,
    /// Bumped by every start and stop of the music, so a track whose decode
    /// finishes after it was replaced is dropped rather than started.
    generation: u64,
    /// The track being decoded, and the one that plays.
    pending: Option<Track>,
    current: Track,
    /// The music's loudness, which a track starts at whenever it is ready.
    music_gain: f32,
}

impl Control {
    fn new(link: Link) -> Self {
        Self {
            link: Some(link),
            backlog: VecDeque::new(),
            playing: HashMap::new(),
            effects_used: 0,
            music_used: 0,
            last_id: 0,
            generation: 0,
            pending: None,
            current: Track::default(),
            music_gain: 1.0,
        }
    }

    fn new_id(&mut self) -> u64 {
        self.last_id += 1;
        self.last_id
    }

    /// Free what has ended, and send on what was waiting for room.
    fn catch_up(&mut self) {
        let Some(link) = &mut self.link else {
            return;
        };
        while let Ok(ended) = link.retired.pop() {
            self.playing.remove(&ended.id);
            if ended.music {
                self.music_used -= 1;
            } else {
                self.effects_used -= 1;
            }
        }
        while !link.commands.is_full() {
            let Some(command) = self.backlog.pop_front() else {
                return;
            };
            // There is room: this is the only producer.
            let _ = link.commands.push(command);
        }
    }

    /// Ask something of the engine. Nothing is lost if the ring is full: the
    /// request waits for the next `catch_up`.
    fn send(&mut self, command: Command) {
        let Some(link) = &mut self.link else {
            return;
        };
        if self.backlog.is_empty() {
            match link.commands.push(command) {
                Ok(()) => return,
                Err(rtrb::PushError::Full(command)) => return self.backlog.push_back(command),
            }
        }
        // A device that has stalled takes nothing, while the game goes on
        // moving its sounds. Only the last place of each matters.
        if let Command::Gains { voice, .. } = command {
            let same = |waiting: &&mut Command| matches!(waiting, Command::Gains { voice: v, .. } if *v == voice);
            if let Some(waiting) = self.backlog.iter_mut().find(same) {
                *waiting = command;
                return;
            }
        }
        self.backlog.push_back(command);
    }

    /// Start a voice, unless the engine has no room for it.
    fn start(&mut self, voice: Voice) -> bool {
        let (used, most) = if voice.track == 0 {
            (&mut self.effects_used, MAX_EFFECTS)
        } else {
            (&mut self.music_used, MAX_MUSIC)
        };
        if self.link.is_none() || *used >= most {
            return false;
        }
        *used += 1;
        self.playing.insert(voice.id, voice.track);
        self.send(Command::Start(voice));
        true
    }

    /// The track the game means: the one being decoded, if there is one.
    fn track(&mut self) -> &mut Track {
        self.pending.as_mut().unwrap_or(&mut self.current)
    }

    fn drop_music(&mut self) {
        self.playing.retain(|_, track| *track == 0);
        self.send(Command::StopMusic);
    }

    /// Start a decoded track in place of the current one.
    ///
    /// Returns why it cannot, if there is no room for its layers.
    fn begin(&mut self, track: Track, layers: Vec<Vec<f32>>, looping: bool, fade: u64, crossfade: bool) -> Result<(), String> {
        if self.music_used + layers.len() > MAX_MUSIC {
            return Err("too many tracks are fading out at once".to_owned());
        }
        for (layer, samples) in layers.into_iter().enumerate() {
            let frames = (samples.len() / 2) as f64;
            let id = self.new_id();
            self.start(Voice {
                id,
                group: GROUP_MUSIC,
                samples: Some(Arc::new(samples)),
                cursor: 0.0,
                step: 1.0,
                loop_start: 0.0,
                loop_end: frames,
                loops: if looping { -1 } else { 0 },
                gain_left: self.music_gain,
                gain_right: self.music_gain,
                fade: (fade > 0).then(|| Fade::new(0.0, 1.0, fade, false)),
                track: track.id,
                layer,
                level: Fade::steady(track.levels[layer]),
                duck: None,
                waiting: true,
                finished: false,
            });
        }
        self.send(Command::BeginTrack { track: track.id, crossfade: crossfade.then_some(fade) });
        self.current = track;
        Ok(())
    }
}

type Shared = Arc<Mutex<Control>>;

fn lock(control: &Shared) -> MutexGuard<'_, Control> {
    // A decoding thread that panicked leaves the state sound enough to go on
    // playing, which beats a game falling silent for good.
    control.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// Where the mix goes.
enum Output {
    /// Nowhere, until `render` asks for it.
    Offline(Box<Engine>),
    Silent { _clock: output::Worker },
    #[cfg(feature = "audio-output")]
    Device { _stream: device::Stream },
    Closed,
}

/// Convert interleaved i16 PCM at any rate and channel count to the mixer's
/// stereo float.
fn to_stereo_float(samples: &[i16], channels: usize, from_rate: u32, to_rate: u32) -> Vec<f32> {
    let float = |sample: i16| f32::from(sample) / 32768.0;
    if from_rate == to_rate && channels == 2 {
        return samples.iter().map(|&sample| float(sample)).collect();
    }
    let step = f64::from(from_rate) / f64::from(to_rate);
    audio::resample(samples, channels, 2, step).into_iter().map(float).collect()
}

/// Refuse a gain that would poison the whole mix.
fn check_gain(name: &str, gain: f32) -> PyResult<()> {
    if gain.is_finite() {
        return Ok(());
    }
    Err(PyValueError::new_err(format!("{name} must be a finite number, got {gain}")))
}

fn check_group(group: usize) -> PyResult<()> {
    if group < GROUPS {
        return Ok(());
    }
    Err(PyValueError::new_err(format!("there are {GROUPS} groups, 0 to {}; got {group}", GROUPS - 1)))
}

/// The mixer.
///
/// Made and used on one thread (`unsendable`): a cpal stream is not `Send`
/// on every platform. The mix itself runs on the audio thread, which shares
/// no lock with this one.
#[pyclass(unsendable)]
pub struct NativeMixer {
    control: Shared,
    rate: u32,
    output: Output,
    description: String,
}

impl NativeMixer {
    /// Ask `ask` of the control half, up to date with what has ended.
    ///
    /// Offline there is no other thread to do what it sends, so it is done
    /// before this returns.
    fn with<T>(&mut self, ask: impl FnOnce(&mut Control) -> T) -> T {
        let mut control = lock(&self.control);
        control.catch_up();
        if let Output::Offline(engine) = &mut self.output {
            engine.apply();
            control.catch_up();
            let answer = ask(&mut control);
            engine.apply();
            control.catch_up();
            return answer;
        }
        ask(&mut control)
    }

    fn frames(&self, milliseconds: u64) -> u64 {
        milliseconds.saturating_mul(u64::from(self.rate)) / 1000
    }
}

impl Drop for NativeMixer {
    fn drop(&mut self) {
        self.close();
    }
}

#[pymethods]
impl NativeMixer {
    /// Open a mixer.
    ///
    /// Args:
    ///     rate: The rate to mix at offline. A device runs at its own rate,
    ///         which `rate` then reports.
    ///     output: `"device"` for the sound card, falling back to a silent
    ///         clock when there is none; `"silent"` for the clock; or
    ///         `"offline"`, where nothing plays until `render` is called.
    ///
    /// Raises:
    ///     ValueError: If the rate is 0 or the output is not one of these.
    ///     RuntimeError: If the machine has no thread to spare for it.
    #[new]
    #[pyo3(signature = (rate=44100, output="device"))]
    fn new(rate: u32, output: &str) -> PyResult<Self> {
        if rate == 0 {
            return Err(PyValueError::new_err("the rate must be positive"));
        }
        let (link, engine) = engine::link();
        let (link, output, rate, description) = match output {
            "offline" => (link, Output::Offline(Box::new(engine)), rate, "offline".to_owned()),
            "silent" => silent(link, engine, rate, "asked for").map_err(PyRuntimeError::new_err)?,
            "device" => open_device(link, engine, rate).map_err(PyRuntimeError::new_err)?,
            other => {
                return Err(PyValueError::new_err(format!(
                    "output must be 'device', 'silent' or 'offline', got {other:?}"
                )));
            }
        };
        let control = Arc::new(Mutex::new(Control::new(link)));
        Ok(Self { control, rate, output, description })
    }

    /// The rate the mix runs at, in frames per second.
    #[getter]
    fn rate(&self) -> u32 {
        self.rate
    }

    /// Where the mix goes: `device: <name>`, `silent: <why>` or `offline`.
    #[getter]
    fn output(&self) -> &str {
        &self.description
    }

    /// How many voices `play` can have going at once.
    #[getter]
    fn max_voices(&self) -> usize {
        MAX_EFFECTS
    }

    /// Make a clip from PCM, converted to the mixer's rate and stereo.
    ///
    /// Args:
    ///     pcm: Interleaved little-endian signed 16-bit samples.
    ///     rate: The rate `pcm` is at.
    ///     channels: Its channel count.
    fn clip(&self, py: Python<'_>, pcm: &[u8], rate: u32, channels: usize) -> PyResult<MixerClip> {
        if rate == 0 || channels == 0 {
            return Err(PyValueError::new_err("rate and channels must be positive"));
        }
        if pcm.len() % (2 * channels) != 0 {
            return Err(PyValueError::new_err(format!(
                "{} bytes is not a whole number of {channels}-channel frames",
                pcm.len()
            )));
        }
        let to_rate = self.rate;
        let samples = py.detach(|| {
            let samples: Vec<i16> = pcm
                .chunks_exact(2)
                .map(|pair| i16::from_le_bytes([pair[0], pair[1]]))
                .collect();
            to_stereo_float(&samples, channels, rate, to_rate)
        });
        Ok(MixerClip { samples: Arc::new(samples) })
    }

    /// Start a voice.
    ///
    /// Args:
    ///     clip: What to play.
    ///     left: Gain on the left.
    ///     right: Gain on the right.
    ///     pitch: Playback rate; 2.0 is an octave up and half as long.
    ///     loops: Times to wrap: 0 plays once, -1 forever.
    ///     loop_start: Where a wrap lands, in the clip's frames.
    ///     loop_end: Where a wrap happens; None is the clip's end.
    ///     group: Which of the four groups `pause` can hold it with. The
    ///         music track is in group 1.
    ///
    /// Returns:
    ///     The voice's id, or None if `max_voices` are going, or the mixer
    ///     is closed.
    ///
    /// Raises:
    ///     ValueError: If a gain is not finite, the pitch is not above 0 and
    ///         at most 1024, the loop region is empty, or there is no such
    ///         group.
    #[pyo3(signature = (clip, left, right, pitch=1.0, loops=0, loop_start=0.0, loop_end=None, group=0))]
    #[allow(clippy::too_many_arguments)]
    fn play(
        &mut self,
        clip: &MixerClip,
        left: f32,
        right: f32,
        pitch: f64,
        loops: i64,
        loop_start: f64,
        loop_end: Option<f64>,
        group: usize,
    ) -> PyResult<Option<u64>> {
        check_gain("left", left)?;
        check_gain("right", right)?;
        check_group(group)?;
        if !(pitch > 0.0 && pitch <= MAX_PITCH) {
            return Err(PyValueError::new_err(format!(
                "pitch must be above 0 and at most {MAX_PITCH}, got {pitch}"
            )));
        }
        let frames = (clip.samples.len() / 2) as f64;
        let loop_end = loop_end.unwrap_or(frames).min(frames);
        if !(0.0 <= loop_start && loop_start < loop_end) {
            return Err(PyValueError::new_err(format!(
                "the loop region {loop_start}..{loop_end} is empty"
            )));
        }
        let samples = clip.samples.clone();
        Ok(self.with(|control| {
            let id = control.new_id();
            let started = control.start(Voice {
                id,
                group,
                samples: Some(samples),
                cursor: 0.0,
                step: pitch,
                loop_start,
                loop_end,
                loops,
                gain_left: left,
                gain_right: right,
                fade: None,
                track: 0,
                layer: 0,
                level: Fade::steady(1.0),
                duck: None,
                waiting: false,
                finished: false,
            });
            started.then_some(id)
        }))
    }

    /// Change a playing voice's gains. A voice that has ended is ignored.
    ///
    /// Raises:
    ///     ValueError: If a gain is not finite.
    fn set_gains(&mut self, voice: u64, left: f32, right: f32) -> PyResult<()> {
        check_gain("left", left)?;
        check_gain("right", right)?;
        self.with(|control| {
            if control.playing.contains_key(&voice) {
                control.send(Command::Gains { voice, left, right });
            }
        });
        Ok(())
    }

    /// Stop a voice now. A voice that has ended is ignored.
    fn stop(&mut self, voice: u64) {
        self.with(|control| {
            if control.playing.remove(&voice).is_some() {
                control.send(Command::Stop(voice));
            }
        });
    }

    /// Whether a voice is still playing (or paused, unfinished).
    fn is_playing(&mut self, voice: u64) -> bool {
        self.with(|control| control.playing.contains_key(&voice))
    }

    /// The voices `play` started that are still playing, or paused.
    fn playing(&mut self) -> Vec<u64> {
        self.with(|control| {
            control.playing.iter().filter(|(_, track)| **track == 0).map(|(id, _)| *id).collect()
        })
    }

    /// How many voices `play` started are still playing.
    #[getter]
    fn voice_count(&mut self) -> usize {
        self.with(|control| control.playing.values().filter(|track| **track == 0).count())
    }

    /// Hold every voice of a group where it is, those started later included.
    ///
    /// Raises:
    ///     ValueError: If there is no such group.
    fn pause(&mut self, group: usize) -> PyResult<()> {
        check_group(group)?;
        self.with(|control| control.send(Command::Pause { group, paused: true }));
        Ok(())
    }

    /// Let a group `pause` held go on.
    ///
    /// Raises:
    ///     ValueError: If there is no such group.
    fn resume(&mut self, group: usize) -> PyResult<()> {
        check_group(group)?;
        self.with(|control| control.send(Command::Pause { group, paused: false }));
        Ok(())
    }

    /// Stop every voice `play` started.
    fn stop_effects(&mut self) {
        self.with(|control| {
            control.playing.retain(|_, track| *track != 0);
            control.send(Command::StopEffects);
        });
    }

    /// Decode a music file on a worker thread, then play it, fading in.
    ///
    /// Replaces the current track at once. A file that will not decode is
    /// reported to stderr and plays nothing; the game carries on.
    ///
    /// Args:
    ///     path: The file.
    ///     looping: Play it forever rather than once.
    ///     fade_ms: The fade in.
    ///     gain: Its loudness, which `set_music_gain` changes from then on.
    ///     crossfade: Fade the current track out over `fade_ms` once this
    ///         one has decoded, rather than stopping it now.
    ///
    /// Raises:
    ///     ValueError: If the gain is not finite.
    #[pyo3(signature = (path, looping=true, fade_ms=0, gain=1.0, crossfade=false))]
    fn play_music(&mut self, path: String, looping: bool, fade_ms: u64, gain: f32, crossfade: bool) -> PyResult<()> {
        self.start_music(vec![MusicSource::File(path)], vec![1.0], looping, fade_ms, gain, crossfade)
    }

    /// Play music held in memory, as `play_music` plays a file.
    ///
    /// What a packed track is played with: `pyguara.assets` reads the
    /// bytes, and they are decoded on a worker thread like a file.
    ///
    /// Args:
    ///     data: The file's contents.
    ///     name: The track's path, a hint to the format probe.
    ///     looping: Play it forever rather than once.
    ///     fade_ms: The fade in.
    ///     gain: As `play_music`.
    ///     crossfade: As `play_music`.
    ///
    /// Raises:
    ///     ValueError: If the gain is not finite.
    #[pyo3(signature = (data, name, looping=true, fade_ms=0, gain=1.0, crossfade=false))]
    fn play_music_bytes(
        &mut self,
        data: Vec<u8>,
        name: String,
        looping: bool,
        fade_ms: u64,
        gain: f32,
        crossfade: bool,
    ) -> PyResult<()> {
        self.start_music(vec![MusicSource::Bytes(data, name)], vec![1.0], looping, fade_ms, gain, crossfade)
    }

    /// Play several tracks as layers of one piece, started on the same frame.
    ///
    /// Each is decoded on a worker thread, as `play_music_bytes` decodes
    /// one, and none starts until all have. A shorter layer is padded with
    /// silence to the longest, so looping layers stay in step. A layer that
    /// will not decode is reported to stderr and the piece plays nothing.
    ///
    /// Args:
    ///     data: Each layer's file contents.
    ///     names: Each layer's path, a hint to the format probe.
    ///     levels: Each layer's starting level, 0 to 1.
    ///     looping: Play it forever rather than once.
    ///     fade_ms: The fade in, and the fade out of a crossfaded track.
    ///     gain: As `play_music`.
    ///     crossfade: As `play_music`.
    ///
    /// Raises:
    ///     ValueError: If there are no layers or more than 32, the three
    ///         lists differ in length, or a level or the gain is not finite.
    #[pyo3(signature = (data, names, levels, looping=true, fade_ms=0, gain=1.0, crossfade=false))]
    #[allow(clippy::too_many_arguments)]
    fn play_music_layers_bytes(
        &mut self,
        data: Vec<Vec<u8>>,
        names: Vec<String>,
        levels: Vec<f32>,
        looping: bool,
        fade_ms: u64,
        gain: f32,
        crossfade: bool,
    ) -> PyResult<()> {
        if data.is_empty() || data.len() != names.len() || data.len() != levels.len() {
            return Err(PyValueError::new_err(format!(
                "a layered track needs as many names and levels as layers, and at least one; \
                 got {} layers, {} names and {} levels",
                data.len(),
                names.len(),
                levels.len()
            )));
        }
        if data.len() > MAX_LAYERS {
            return Err(PyValueError::new_err(format!(
                "a track has at most {MAX_LAYERS} layers, got {}",
                data.len()
            )));
        }
        let sources = data.into_iter().zip(names).map(|(bytes, name)| MusicSource::Bytes(bytes, name)).collect();
        self.start_music(sources, levels, looping, fade_ms, gain, crossfade)
    }

    /// Move one layer of the current track to a level over `fade_ms`.
    ///
    /// A track still decoding starts at it.
    ///
    /// Raises:
    ///     IndexError: If the current track has no such layer.
    ///     ValueError: If the level is not finite.
    #[pyo3(signature = (layer, level, fade_ms=0))]
    fn set_music_layer_level(&mut self, layer: usize, level: f32, fade_ms: u64) -> PyResult<()> {
        check_gain("level", level)?;
        let frames = self.frames(fade_ms);
        self.with(|control| {
            let track = control.track();
            let count = track.levels.len();
            let Some(slot) = track.levels.get_mut(layer) else {
                return Err(PyIndexError::new_err(format!(
                    "the music has {count} layer(s); there is no layer {layer}"
                )));
            };
            *slot = level;
            let track = track.id;
            control.send(Command::LayerLevel { track, layer, level, frames });
            Ok(())
        })
    }

    /// Dip the music while a voice plays, and bring it back after.
    ///
    /// The music falls by `depth` over `attack_ms` once the voice starts and
    /// rises back over `release_ms` once it ends. While several voices duck
    /// it, the deepest wins. Asking again of the same voice replaces what it
    /// was asked. A voice that has already ended ducks nothing.
    ///
    /// Args:
    ///     voice: The voice the music dips under, as `play` returned it.
    ///     depth: How far it dips: 0 not at all, 1 to silence.
    ///     attack_ms: How long the dip takes.
    ///     release_ms: How long coming back takes.
    ///
    /// Raises:
    ///     ValueError: If `depth` is outside 0 to 1.
    #[pyo3(signature = (voice, depth, attack_ms=50, release_ms=500))]
    fn duck_music(&mut self, voice: u64, depth: f32, attack_ms: u64, release_ms: u64) -> PyResult<()> {
        if !(0.0..=1.0).contains(&depth) {
            return Err(PyValueError::new_err(format!("a duck's depth must be from 0 to 1, got {depth}")));
        }
        let depth = f64::from(depth);
        let per_frame = |milliseconds: u64| depth / self.frames(milliseconds).max(1) as f64;
        let duck = (depth > 0.0).then(|| Duck { depth, attack: per_frame(attack_ms), release: per_frame(release_ms) });
        self.with(|control| {
            if control.playing.contains_key(&voice) {
                control.send(Command::Duck { voice, duck });
            }
        });
        Ok(())
    }

    /// How far the music is dipped now: 0 not at all, 1 to silence.
    #[getter]
    fn music_duck(&self) -> f32 {
        let control = lock(&self.control);
        control.link.as_ref().map_or(0.0, |link| f32::from_bits(link.duck.load(Ordering::Relaxed)))
    }

    /// Whether a track is still being decoded to play.
    #[getter]
    fn music_decoding(&self) -> bool {
        lock(&self.control).pending.is_some()
    }

    /// How many layers the current track has; 0 with none.
    #[getter]
    fn music_layer_count(&self) -> usize {
        lock(&self.control).track().levels.len()
    }

    /// Fade the music out over `fade_ms`, then stop it.
    #[pyo3(signature = (fade_ms=0))]
    fn stop_music(&mut self, fade_ms: u64) {
        let frames = self.frames(fade_ms);
        self.with(|control| {
            control.generation += 1;
            control.pending = None;
            control.current = Track::default();
            if frames == 0 {
                control.drop_music();
            } else {
                control.send(Command::FadeMusic(frames));
            }
        });
    }

    /// Set the music's loudness: the track playing, and the one decoding.
    ///
    /// Raises:
    ///     ValueError: If the gain is not finite.
    fn set_music_gain(&mut self, gain: f32) -> PyResult<()> {
        check_gain("gain", gain)?;
        self.with(|control| {
            control.music_gain = gain;
            control.send(Command::MusicGain(gain));
        });
        Ok(())
    }

    /// Whether a track is playing or still being decoded to play.
    #[getter]
    fn music_playing(&mut self) -> bool {
        self.with(|control| control.pending.is_some() || control.playing.values().any(|track| *track != 0))
    }

    /// Mix the next `frames` frames and return them.
    ///
    /// Only for an `offline` mixer: on any other the audio thread is
    /// already consuming the mix.
    ///
    /// Returns:
    ///     Interleaved stereo little-endian 32-bit floats.
    ///
    /// Raises:
    ///     RuntimeError: If the mixer is not offline, or is closed.
    fn render<'py>(&mut self, py: Python<'py>, frames: usize) -> PyResult<Bound<'py, PyBytes>> {
        let Output::Offline(engine) = &mut self.output else {
            return Err(PyRuntimeError::new_err("only an offline mixer can be rendered"));
        };
        let bytes = frames.checked_mul(8).ok_or_else(|| PyValueError::new_err("too many frames"))?;
        PyBytes::new_with(py, bytes, |bytes| {
            let mut mix = vec![0.0f32; engine::BLOCK * 2];
            for block in bytes.chunks_mut(mix.len() * 4) {
                // Requests the ring had no room for go in as it empties.
                lock(&self.control).catch_up();
                let mix = &mut mix[..block.len() / 4];
                engine.render(mix);
                for (out, sample) in block.chunks_exact_mut(4).zip(mix) {
                    out.copy_from_slice(&sample.to_le_bytes());
                }
            }
            Ok(())
        })
    }

    /// Stop everything and release the output. Idempotent.
    fn close(&mut self) {
        // The output first: its thread lets go of what it was playing.
        self.output = Output::Closed;
        self.description = "closed".to_owned();
        let mut control = lock(&self.control);
        control.link = None;
        control.backlog.clear();
        control.playing.clear();
        control.generation += 1;
        control.pending = None;
        control.current = Track::default();
    }
}

/// The parts of an open mixer: its link, its output, the rate, and what the
/// output is called.
type Opened = (Link, Output, u32, String);

fn silent(link: Link, engine: Engine, rate: u32, why: &str) -> Result<Opened, String> {
    let clock = output::silent_clock(engine, rate)?;
    Ok((link, Output::Silent { _clock: clock }, rate, format!("silent: {why}")))
}

/// Open the device, or fall back to the silent clock and say why.
#[cfg(feature = "audio-output")]
fn open_device(link: Link, engine: Engine, rate: u32) -> Result<Opened, String> {
    match device::open(engine) {
        Ok((stream, rate, name)) => Ok((link, Output::Device { _stream: stream }, rate, format!("device: {name}"))),
        Err(reason) => {
            // The device took the engine with it.
            let (link, engine) = engine::link();
            silent(link, engine, rate, &reason)
        }
    }
}

/// Without the `audio-output` feature there is only the silent clock.
#[cfg(not(feature = "audio-output"))]
fn open_device(link: Link, engine: Engine, rate: u32) -> Result<Opened, String> {
    silent(link, engine, rate, "this build has no audio output (the audio-output feature is off)")
}

/// Where a track's encoded audio comes from.
enum MusicSource {
    File(String),
    Bytes(Vec<u8>, String),
}

impl MusicSource {
    fn decode(self, rate: u32) -> Result<Vec<f32>, String> {
        let (samples, from_rate, channels) = match self {
            MusicSource::File(path) => audio::decode_to_samples(&path),
            MusicSource::Bytes(data, name) => audio::decode_bytes_to_samples(data, &name),
        }?;
        Ok(to_stereo_float(&samples, channels, from_rate, rate))
    }
}

/// Decode every layer, each padded with silence to the longest.
fn decode_layers(sources: Vec<MusicSource>, rate: u32) -> Result<Vec<Vec<f32>>, String> {
    let mut layers = sources.into_iter().map(|source| source.decode(rate)).collect::<Result<Vec<_>, _>>()?;
    let longest = layers.iter().map(Vec::len).max().unwrap_or(0);
    if longest == 0 {
        return Err("holds no audio".to_owned());
    }
    for samples in &mut layers {
        samples.resize(longest, 0.0);
    }
    Ok(layers)
}

impl NativeMixer {
    /// Replace the music with a track of one or more layers, decoded on a
    /// worker thread.
    ///
    /// Without `crossfade` the current track stops now. With it, the
    /// current track plays on until the new one has decoded, then fades
    /// out over `fade_ms` while the new one fades in; if the new one fails
    /// to decode, the current one carries on.
    fn start_music(
        &mut self,
        sources: Vec<MusicSource>,
        levels: Vec<f32>,
        looping: bool,
        fade_ms: u64,
        gain: f32,
        crossfade: bool,
    ) -> PyResult<()> {
        check_gain("gain", gain)?;
        levels.iter().try_for_each(|&level| check_gain("a level", level))?;
        let fade = self.frames(fade_ms);
        let rate = self.rate;
        let generation = self.with(|control| {
            control.generation += 1;
            control.music_gain = gain;
            if !crossfade {
                control.current = Track::default();
                control.drop_music();
            }
            let id = control.new_id();
            control.pending = control.link.is_some().then_some(Track { id, levels });
            control.generation
        });
        let shared = self.control.clone();
        thread::spawn(move || {
            let decoded = decode_layers(sources, rate);
            let mut control = lock(&shared);
            if control.generation != generation {
                return;
            }
            control.catch_up();
            let Some(track) = control.pending.take() else {
                return;
            };
            let begun = decoded.and_then(|layers| control.begin(track, layers, looping, fade, crossfade));
            if let Err(reason) = begun {
                eprintln!("pyguara audio: music {reason}");
            }
        });
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn effect(control: &mut Control) -> Voice {
        Voice {
            id: control.new_id(),
            group: 0,
            samples: Some(Arc::new(vec![0.1; 32])),
            cursor: 0.0,
            step: 1.0,
            loop_start: 0.0,
            loop_end: 16.0,
            loops: 0,
            gain_left: 1.0,
            gain_right: 1.0,
            fade: None,
            track: 0,
            layer: 0,
            level: Fade::steady(1.0),
            duck: None,
            waiting: false,
            finished: false,
        }
    }

    #[test]
    fn a_stalled_device_gets_the_last_of_every_request() {
        let (link, mut engine) = engine::link();
        let mut control = Control::new(link);
        let voice = Voice { loops: -1, ..effect(&mut control) };
        let id = voice.id;
        assert!(control.start(voice));
        for step in 0..100_000 {
            let gain = step as f32 / 100_000.0;
            control.send(Command::Gains { voice: id, left: gain, right: 0.0 });
        }
        control.send(Command::Gains { voice: id, left: 0.0, right: 1.0 });
        assert_eq!(control.backlog.len(), 1);
        let mut out = vec![0.0; 16];
        engine.render(&mut out);
        control.catch_up();
        assert!(control.backlog.is_empty());
        engine.render(&mut out);
        assert_eq!((out[0], out[1]), (0.0, 0.1));
    }

    #[test]
    fn a_voice_is_refused_until_the_engine_gives_one_back() {
        let (link, mut engine) = engine::link();
        let mut control = Control::new(link);
        for _ in 0..MAX_EFFECTS {
            let voice = effect(&mut control);
            assert!(control.start(voice));
        }
        let voice = effect(&mut control);
        assert!(!control.start(voice));
        let mut out = vec![0.0; 64];
        engine.render(&mut out);
        control.catch_up();
        engine.render(&mut out);
        control.catch_up();
        assert_eq!((control.effects_used, control.playing.len()), (0, 0));
        let voice = effect(&mut control);
        assert!(control.start(voice));
    }

    #[test]
    fn a_track_starts_at_the_gain_and_levels_of_when_it_is_ready() {
        let (link, mut engine) = engine::link();
        let mut control = Control::new(link);
        control.pending = Some(Track { id: 7, levels: vec![1.0, 1.0] });
        control.music_gain = 0.5;
        control.track().levels[1] = 0.0;
        let track = control.pending.take().expect("it was just set");
        let begun = control.begin(track, vec![vec![0.4; 64], vec![0.9; 64]], true, 0, false);
        assert_eq!(begun, Ok(()));
        let mut out = vec![0.0; 16];
        engine.render(&mut out);
        assert!(out.iter().all(|value| (value - 0.2).abs() < 1e-6), "{out:?}");
    }

    #[test]
    fn a_track_there_is_no_room_for_is_refused_whole() {
        let (link, _engine) = engine::link();
        let mut control = Control::new(link);
        let layers = |count: usize| vec![vec![0.0; 8]; count];
        for id in 0..(MAX_MUSIC / MAX_LAYERS) as u64 {
            let track = Track { id: id + 1, levels: vec![1.0; MAX_LAYERS] };
            assert_eq!(control.begin(track, layers(MAX_LAYERS), true, 9, true), Ok(()));
        }
        let before = control.playing.len();
        let track = Track { id: 99, levels: vec![1.0] };
        assert!(control.begin(track, layers(1), true, 9, true).is_err());
        assert_eq!(control.playing.len(), before);
        assert_ne!(control.current.id, 99);
    }
}
