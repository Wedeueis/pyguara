//! The half of the mixer the audio thread owns.
//!
//! An `Engine` is moved into the audio callback and nothing else can reach
//! it. It never waits: what the game asks for arrives through a ring of
//! `Command`s, and what a voice was playing leaves through a ring of
//! `Retired` buffers, so the memory of a finished sound is freed by whoever
//! drains that ring and never here. Everything it needs is allocated by
//! `link`, before it starts.
//!
//! The other half, `Control` in `mixer.rs`, never starts more voices than
//! the engine has room for, and that is what bounds both the voice list and
//! the ring of retired buffers.

use std::sync::Arc;
use std::sync::atomic::{AtomicU32, Ordering};

use rtrb::{Consumer, Producer, PushError, RingBuffer};

/// Frames mixed at a time, whatever the device asks for.
pub const BLOCK: usize = 1024;
/// How many effects can be playing, or stopping, at once.
pub const MAX_EFFECTS: usize = 1024;
/// How many layers of music can be playing, tracks fading out included.
pub const MAX_MUSIC: usize = 256;
const MAX_VOICES: usize = MAX_EFFECTS + MAX_MUSIC;
/// Requests in flight; what does not fit waits on the control side.
const MAX_COMMANDS: usize = 1024;

/// How many groups of voices can be paused apart from each other.
pub const GROUPS: usize = 4;
/// The group the music track is in.
pub const GROUP_MUSIC: usize = 1;

/// A gain moving to a target over a number of frames.
///
/// Worked out from the frame it is on, not stepped: a step over a long fade
/// is smaller than an `f32` near 1 can be moved by.
#[derive(Clone, Copy)]
pub struct Fade {
    from: f32,
    to: f32,
    frames: u64,
    elapsed: u64,
    stop_at_end: bool,
}

impl Fade {
    pub fn new(from: f32, to: f32, frames: u64, stop_at_end: bool) -> Self {
        Self { from, to, frames: frames.max(1), elapsed: 0, stop_at_end }
    }

    /// A gain that stays where it is.
    pub fn steady(gain: f32) -> Self {
        Self { from: gain, to: gain, frames: 0, elapsed: 0, stop_at_end: false }
    }

    fn gain(&self) -> f32 {
        if self.done() {
            return self.to;
        }
        let share = self.elapsed as f64 / self.frames as f64;
        self.from + (f64::from(self.to - self.from) * share) as f32
    }

    /// The gain for this frame; moves on to the next.
    fn next(&mut self) -> f32 {
        let gain = self.gain();
        self.elapsed = self.elapsed.saturating_add(1);
        gain
    }

    fn done(&self) -> bool {
        self.elapsed >= self.frames
    }
}

/// How the music dips while a voice plays.
#[derive(Clone, Copy)]
pub struct Duck {
    pub depth: f64,
    /// The dip's rate going down and coming back, per frame.
    pub attack: f64,
    pub release: f64,
}

/// One sound playing.
pub struct Voice {
    pub id: u64,
    pub group: usize,
    /// Interleaved stereo. Taken out when the voice ends, so that dropping
    /// the voice frees nothing.
    pub samples: Option<Arc<Vec<f32>>>,
    /// Position in source frames.
    pub cursor: f64,
    pub step: f64,
    pub loop_start: f64,
    pub loop_end: f64,
    /// Wraps still to make: -1 forever, 0 none.
    pub loops: i64,
    pub gain_left: f32,
    pub gain_right: f32,
    pub fade: Option<Fade>,
    /// A music voice's track and its layer in it; 0 and 0 for an effect.
    pub track: u64,
    pub layer: usize,
    /// A layer's level, ramping when the game changes it.
    pub level: Fade,
    pub duck: Option<Duck>,
    /// A layer sent before the rest of its track: silent until `BeginTrack`.
    pub waiting: bool,
    pub finished: bool,
}

/// The sample pair at a fractional position, interpolated.
///
/// The frame after `seam`, the last of a looping region, is `back`, its
/// first, so a wrap interpolates across the seam rather than into silence.
#[inline]
fn sample_at(samples: &[f32], position: f64, seam: usize, back: usize) -> (f32, f32) {
    let frames = samples.len() / 2;
    let whole = position as usize;
    if whole >= frames {
        return (0.0, 0.0);
    }
    let fraction = (position - whole as f64) as f32;
    let next = if whole >= seam { back } else { whole + 1 }.min(frames - 1);
    let (a_left, a_right) = (samples[whole * 2], samples[whole * 2 + 1]);
    let (b_left, b_right) = (samples[next * 2], samples[next * 2 + 1]);
    (a_left + (b_left - a_left) * fraction, a_right + (b_right - a_right) * fraction)
}

impl Voice {
    /// Fade from wherever this voice's fade is now to silence, then end.
    fn fade_out(&mut self, frames: u64) {
        let from = self.fade.map_or(1.0, |fade| fade.gain());
        self.fade = Some(Fade::new(from, 0.0, frames, true));
    }

    /// Bring a cursor past the loop's end back into it.
    ///
    /// By as many passes as it takes: at a high pitch one frame can cross a
    /// short region several times.
    ///
    /// Returns whether the voice still has something to play.
    fn wrap(&mut self) -> bool {
        let span = self.loop_end - self.loop_start;
        let mut passes = ((self.cursor - self.loop_end) / span).floor() + 1.0;
        if self.loops >= 0 {
            passes = passes.min(self.loops as f64);
            self.loops -= passes as i64;
        }
        self.cursor -= passes * span;
        self.cursor < self.loop_end
    }

    /// The last frame of the loop, which its first follows; past any frame
    /// once there are no wraps left.
    fn seam(&self) -> usize {
        if self.loops == 0 { usize::MAX } else { (self.loop_end.ceil() as usize).saturating_sub(1) }
    }

    /// Add this voice's next `out.len() / 2` frames into `out`.
    fn mix_into(&mut self, out: &mut [f32]) {
        let Some(samples) = self.samples.take() else {
            self.finished = true;
            return;
        };
        self.mix_samples(&samples, out);
        self.samples = Some(samples);
        if !self.level.done() {
            return;
        }
        self.level = Fade::steady(self.level.to);
    }

    fn mix_samples(&mut self, samples: &[f32], out: &mut [f32]) {
        // A steady level folds into the gains once, rather than per frame.
        let ramping = !self.level.done();
        let steady = if ramping { 1.0 } else { self.level.to };
        let (gain_left, gain_right) = (self.gain_left * steady, self.gain_right * steady);
        let back = self.loop_start as usize;
        let mut seam = self.seam();
        for frame in out.chunks_exact_mut(2) {
            if self.cursor >= self.loop_end {
                if !self.wrap() {
                    self.finished = true;
                    return;
                }
                seam = self.seam();
            }
            let (left, right) = sample_at(samples, self.cursor, seam, back);
            let mut fade = match &mut self.fade {
                Some(fade) => fade.next(),
                None => 1.0,
            };
            if ramping {
                fade *= self.level.next();
            }
            frame[0] += left * gain_left * fade;
            frame[1] += right * gain_right * fade;
            self.cursor += self.step;
        }
        // A voice whose last frame was this block's has ended now, not at
        // the start of the next.
        if self.loops == 0 && self.cursor >= self.loop_end {
            self.finished = true;
        }
        if let Some(fade) = self.fade {
            if fade.done() {
                if fade.stop_at_end {
                    self.finished = true;
                } else {
                    self.fade = None;
                }
            }
        }
    }
}

/// What the game asks of the engine.
pub enum Command {
    Start(Voice),
    /// Start every waiting layer of a track on one frame, fading the other
    /// tracks out over `crossfade` frames if it is given.
    BeginTrack { track: u64, crossfade: Option<u64> },
    Stop(u64),
    StopEffects,
    StopMusic,
    FadeMusic(u64),
    Gains { voice: u64, left: f32, right: f32 },
    MusicGain(f32),
    LayerLevel { track: u64, layer: usize, level: f32, frames: u64 },
    /// Dip the music under a voice, or stop doing so.
    Duck { voice: u64, duck: Option<Duck> },
    Pause { group: usize, paused: bool },
}

/// A voice that has ended, and what it was playing, to be freed elsewhere.
pub struct Retired {
    pub id: u64,
    pub music: bool,
    _samples: Option<Arc<Vec<f32>>>,
}

/// The control side's ends of the two rings.
pub struct Link {
    pub commands: Producer<Command>,
    pub retired: Consumer<Retired>,
    /// How far the music is dipped, as the bits of an `f32`.
    pub duck: Arc<AtomicU32>,
}

/// The voices, and how to mix them.
pub struct Engine {
    voices: Vec<Voice>,
    commands: Consumer<Command>,
    retired: Producer<Retired>,
    paused: [bool; GROUPS],
    /// How far the music is dipped now: 0 not at all, 1 to silence.
    duck: f64,
    /// How fast the music comes back, per frame.
    duck_release: f64,
    duck_shown: Arc<AtomicU32>,
    /// The music's mix before the duck is applied.
    music_mix: Vec<f32>,
}

/// Make an engine and the link that drives it.
pub fn link() -> (Link, Engine) {
    let (commands, incoming) = RingBuffer::new(MAX_COMMANDS);
    let (outgoing, retired) = RingBuffer::new(MAX_VOICES);
    let duck = Arc::new(AtomicU32::new(0));
    let engine = Engine {
        voices: Vec::with_capacity(MAX_VOICES),
        commands: incoming,
        retired: outgoing,
        paused: [false; GROUPS],
        duck: 0.0,
        duck_release: 1.0,
        duck_shown: duck.clone(),
        music_mix: vec![0.0; BLOCK * 2],
    };
    (Link { commands, retired, duck }, engine)
}

/// Hand a voice's samples to the control side.
fn retire(retired: &mut Producer<Retired>, voice: &mut Voice) {
    let ended = Retired { id: voice.id, music: voice.track != 0, _samples: voice.samples.take() };
    // The ring holds as many as there can be voices, so it is never full. If
    // it were, leaking a buffer beats freeing one on the audio thread.
    if let Err(PushError::Full(ended)) = retired.push(ended) {
        std::mem::forget(ended);
    }
}

impl Engine {
    /// Fill `out` with the next `out.len() / 2` frames.
    ///
    /// Takes no lock and neither allocates nor frees.
    pub fn render(&mut self, out: &mut [f32]) {
        for block in out.chunks_mut(BLOCK * 2) {
            self.apply();
            self.mix(block);
            self.remove(|voice| voice.finished);
        }
        self.duck_shown.store((self.duck as f32).to_bits(), Ordering::Relaxed);
    }

    /// Do everything asked for so far.
    pub fn apply(&mut self) {
        while let Ok(command) = self.commands.pop() {
            match command {
                Command::Start(mut voice) => {
                    if self.voices.len() < self.voices.capacity() {
                        self.voices.push(voice);
                    } else {
                        retire(&mut self.retired, &mut voice);
                    }
                }
                Command::BeginTrack { track, crossfade } => {
                    for voice in self.music() {
                        if voice.track == track {
                            voice.waiting = false;
                        } else if let Some(frames) = crossfade {
                            voice.fade_out(frames);
                        }
                    }
                }
                Command::Stop(id) => self.remove(|voice| voice.id == id),
                Command::StopEffects => self.remove(|voice| voice.track == 0),
                Command::StopMusic => self.remove(|voice| voice.track != 0),
                Command::FadeMusic(frames) => {
                    if self.paused[GROUP_MUSIC] {
                        // A paused fade would never end.
                        self.remove(|voice| voice.track != 0);
                    }
                    for voice in self.music() {
                        voice.fade_out(frames);
                    }
                }
                Command::Gains { voice, left, right } => {
                    if let Some(found) = self.voices.iter_mut().find(|v| v.id == voice) {
                        found.gain_left = left;
                        found.gain_right = right;
                    }
                }
                Command::MusicGain(gain) => {
                    for voice in self.music() {
                        voice.gain_left = gain;
                        voice.gain_right = gain;
                    }
                }
                Command::LayerLevel { track, layer, level, frames } => {
                    for voice in self.music().filter(|v| v.track == track && v.layer == layer) {
                        voice.level = Fade::new(voice.level.gain(), level, frames, false);
                    }
                }
                Command::Duck { voice, duck } => {
                    if let Some(found) = self.voices.iter_mut().find(|v| v.id == voice) {
                        found.duck = duck;
                    }
                }
                Command::Pause { group, paused } => self.paused[group] = paused,
            }
        }
    }

    fn music(&mut self) -> impl Iterator<Item = &mut Voice> {
        self.voices.iter_mut().filter(|voice| voice.track != 0)
    }

    /// Take the voices `ended` picks out of the list, in place.
    fn remove(&mut self, ended: impl Fn(&Voice) -> bool) {
        let retired = &mut self.retired;
        self.voices.retain_mut(|voice| {
            if !ended(voice) {
                return true;
            }
            retire(retired, voice);
            false
        });
    }

    fn mix(&mut self, out: &mut [f32]) {
        out.fill(0.0);
        let (target, attack) = self.duck_target();
        let paused = self.paused;
        let playing = self.voices.iter_mut().filter(|voice| !voice.waiting && !paused[voice.group]);
        if target == 0.0 && self.duck == 0.0 {
            // Nothing ducks the music: it mixes straight in.
            for voice in playing {
                voice.mix_into(out);
            }
        } else {
            let music = &mut self.music_mix[..out.len()];
            music.fill(0.0);
            for voice in playing {
                voice.mix_into(if voice.track != 0 { &mut *music } else { &mut *out });
            }
            // The duck moves a frame at a time, so a dip is a ramp, not a step.
            for (frame, heard) in out.chunks_exact_mut(2).zip(music.chunks_exact(2)) {
                if self.duck < target {
                    self.duck = (self.duck + attack).min(target);
                } else if self.duck > target {
                    self.duck = (self.duck - self.duck_release).max(target);
                }
                let gain = (1.0 - self.duck) as f32;
                frame[0] += heard[0] * gain;
                frame[1] += heard[1] * gain;
            }
        }
        // A hard clip, as SDL's mixer has: a sum over full scale is
        // distortion either way, and wrapping round would be worse.
        for sample in out.iter_mut() {
            *sample = sample.clamp(-1.0, 1.0);
        }
    }

    /// How far the music should be dipped, and how fast to get there.
    ///
    /// The deepest duck whose voice is still playing wins. Its release is
    /// kept while the music is no deeper than it asks, so the music comes
    /// back at the release of the duck that took it down, whichever others
    /// end meanwhile.
    fn duck_target(&mut self) -> (f64, f64) {
        let deepest = self
            .voices
            .iter()
            .filter_map(|voice| voice.duck)
            .max_by(|a, b| a.depth.total_cmp(&b.depth));
        let Some(deepest) = deepest else {
            return (0.0, 1.0);
        };
        if self.duck <= deepest.depth {
            self.duck_release = deepest.release;
        }
        (deepest.depth, deepest.attack)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::thread;

    fn voice(id: u64, samples: Vec<f32>) -> Voice {
        let frames = (samples.len() / 2) as f64;
        Voice {
            id,
            group: 0,
            samples: Some(Arc::new(samples)),
            cursor: 0.0,
            step: 1.0,
            loop_start: 0.0,
            loop_end: frames,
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

    fn flat(frames: usize, value: f32) -> Vec<f32> {
        vec![value; frames * 2]
    }

    fn music(id: u64, track: u64, value: f32) -> Voice {
        Voice { group: GROUP_MUSIC, track, loops: -1, ..voice(id, flat(64, value)) }
    }

    fn send(link: &mut Link, command: Command) {
        assert!(link.commands.push(command).is_ok(), "the ring is full");
    }

    fn left(engine: &mut Engine, frames: usize) -> Vec<f32> {
        let mut out = vec![0.0; frames * 2];
        engine.render(&mut out);
        out.chunks_exact(2).map(|frame| frame[0]).collect()
    }

    #[test]
    fn rendering_neither_allocates_nor_frees() {
        let (mut link, mut engine) = link();
        let duck = Duck { depth: 0.5, attack: 0.01, release: 0.01 };
        for id in 1..=64 {
            send(&mut link, Command::Start(voice(id, flat(500, 0.01))));
            send(&mut link, Command::Gains { voice: id, left: 0.5, right: 0.5 });
        }
        send(&mut link, Command::Duck { voice: 1, duck: Some(duck) });
        for layer in 0..8 {
            send(&mut link, Command::Start(Voice { waiting: true, layer, ..music(100 + layer as u64, 9, 0.1) }));
        }
        send(&mut link, Command::BeginTrack { track: 9, crossfade: Some(300) });
        send(&mut link, Command::Stop(2));
        send(&mut link, Command::FadeMusic(700));
        // More than one block, so sounds start, duck, fade and end in here.
        let mut out = vec![0.0; BLOCK * 6];
        let touched = crate::allocations(|| engine.render(&mut out));
        assert_eq!(touched, 0);
        assert!(engine.voices.is_empty());
        let ended = std::iter::from_fn(|| link.retired.pop().ok()).count();
        assert_eq!(ended, 72);
    }

    #[test]
    fn a_finished_sound_is_freed_by_whoever_collects_it() {
        let (mut link, mut engine) = link();
        let samples = Arc::new(flat(8, 0.1));
        let mut playing = voice(1, Vec::new());
        playing.samples = Some(samples.clone());
        playing.loop_end = 8.0;
        send(&mut link, Command::Start(playing));
        left(&mut engine, 16);
        assert_eq!(Arc::strong_count(&samples), 2, "the ring holds it");
        let ended = link.retired.pop().expect("it was retired");
        assert_eq!((ended.id, ended.music), (1, false));
        drop(ended);
        assert_eq!(Arc::strong_count(&samples), 1);
    }

    #[test]
    fn every_voice_there_is_room_for_can_end_uncollected() {
        let (mut link, mut engine) = link();
        for id in 0..MAX_VOICES as u64 {
            if link.commands.is_full() {
                engine.apply();
            }
            send(&mut link, Command::Start(voice(id + 1, flat(4, 0.0))));
        }
        left(&mut engine, 8);
        assert_eq!(link.retired.slots(), MAX_VOICES);
    }

    #[test]
    fn a_short_loop_is_crossed_as_many_times_as_the_pitch_asks() {
        let ramp: Vec<f32> = (0..16).flat_map(|n| [n as f32 / 100.0; 2]).collect();
        let (mut link, mut engine) = link();
        let looped = Voice { step: 7.0, loop_start: 4.0, loop_end: 6.0, loops: -1, ..voice(1, ramp) };
        send(&mut link, Command::Start(looped));
        let heard = left(&mut engine, 40);
        assert_eq!(heard[0], 0.0);
        assert!(heard[1..].iter().all(|&value| (0.04..0.06).contains(&value)), "{heard:?}");
    }

    #[test]
    fn a_counted_loop_ends_after_its_passes() {
        let ramp: Vec<f32> = (0..8).flat_map(|n| [(n + 1) as f32 / 100.0; 2]).collect();
        for (step, frames) in [(1.0, 8 + 2 * 4), (2.0, 4 + 2 * 2), (100.0, 1)] {
            let (mut link, mut engine) = link();
            let looped = Voice { step, loop_start: 4.0, loops: 2, ..voice(1, ramp.clone()) };
            send(&mut link, Command::Start(looped));
            let heard = left(&mut engine, 32);
            assert_eq!(heard.iter().filter(|&&value| value != 0.0).count(), frames, "at {step}");
            assert!(engine.voices.is_empty());
        }
    }

    #[test]
    fn a_fade_of_minutes_arrives_on_time() {
        let frames = 48_000 * 600;
        let mut fade = Fade::new(0.0, 1.0, frames, false);
        fade.elapsed = frames / 2;
        assert!((fade.gain() - 0.5).abs() < 1e-6);
        let before = fade.gain();
        for _ in 0..48_000 {
            fade.next();
        }
        assert!(fade.gain() > before);
        fade.elapsed = frames;
        assert!(fade.done());
        assert_eq!(fade.gain(), 1.0);
    }

    #[test]
    fn the_music_comes_back_at_the_release_of_the_duck_that_took_it_down() {
        let (mut link, mut engine) = link();
        send(&mut link, Command::Start(music(1, 1, 0.5)));
        send(&mut link, Command::Start(Voice { loops: -1, ..voice(2, flat(8, 0.0)) }));
        send(&mut link, Command::Start(Voice { loops: -1, ..voice(3, flat(8, 0.0)) }));
        let deep = Duck { depth: 0.8, attack: 1.0, release: 0.001 };
        let shallow = Duck { depth: 0.2, attack: 1.0, release: 1.0 };
        send(&mut link, Command::Duck { voice: 2, duck: Some(deep) });
        send(&mut link, Command::Duck { voice: 3, duck: Some(shallow) });
        left(&mut engine, 16);
        assert!((engine.duck - 0.8).abs() < 1e-9);
        // The shallow one ends first and leaves nothing behind.
        send(&mut link, Command::Stop(3));
        left(&mut engine, 16);
        send(&mut link, Command::Stop(2));
        left(&mut engine, 100);
        assert!((engine.duck - 0.7).abs() < 1e-6, "{}", engine.duck);
        left(&mut engine, BLOCK);
        assert_eq!(engine.duck, 0.0);
    }

    #[test]
    fn the_layers_of_a_track_wait_for_the_last_of_them() {
        let (mut link, mut engine) = link();
        for layer in 0..3 {
            send(&mut link, Command::Start(Voice { waiting: true, ..music(layer + 1, 5, 0.1) }));
            assert!(left(&mut engine, 8).iter().all(|&value| value == 0.0));
        }
        send(&mut link, Command::BeginTrack { track: 5, crossfade: None });
        assert!(left(&mut engine, 8).iter().all(|&value| (value - 0.3).abs() < 1e-6));
    }

    #[test]
    fn stopping_paused_music_with_a_fade_ends_it() {
        let (mut link, mut engine) = link();
        send(&mut link, Command::Start(music(1, 1, 0.1)));
        send(&mut link, Command::Pause { group: GROUP_MUSIC, paused: true });
        send(&mut link, Command::FadeMusic(48_000));
        left(&mut engine, 8);
        assert!(engine.voices.is_empty());
    }

    #[test]
    fn a_sum_over_full_scale_is_clipped() {
        let (mut link, mut engine) = link();
        for id in 1..=3 {
            send(&mut link, Command::Start(voice(id, flat(8, 0.9))));
        }
        assert!(left(&mut engine, 8).iter().all(|&value| value == 1.0));
    }

    #[test]
    fn a_game_and_a_device_on_two_threads_lose_nothing() {
        let (mut link, mut engine) = link();
        let device = thread::spawn(move || {
            let mut out = vec![0.0; 128];
            while !engine.commands.is_abandoned() || !engine.commands.is_empty() {
                engine.render(&mut out);
            }
            engine.render(&mut out);
            engine.voices.len()
        });
        let (mut started, mut ended) = (0u64, 0u64);
        while started < 20_000 {
            while link.retired.pop().is_ok() {
                ended += 1;
            }
            if started - ended < MAX_EFFECTS as u64 {
                let command = Command::Start(voice(started + 1, flat(16, 0.001)));
                if link.commands.push(command).is_ok() {
                    started += 1;
                }
            }
        }
        while ended < started {
            ended += link.retired.pop().is_ok() as u64;
        }
        drop(link);
        assert_eq!(device.join().expect("the device thread panicked"), 0);
    }
}
