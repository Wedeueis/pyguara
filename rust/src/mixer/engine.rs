//! The half of the mixer the audio thread owns.
//!
//! An `Engine` is moved into the audio callback and nothing else can reach
//! it. It never waits: what the game asks for arrives through a ring of
//! `Command`s, music arrives through a ring of its own for each track, and
//! what has ended leaves through a ring of `Retired` buffers, so the memory of
//! a finished sound is freed by whoever drains that ring and never here.
//! Everything it needs is allocated by `link`, before it starts.
//!
//! The other half, `Control` in `mixer.rs`, never starts more voices than
//! the engine has room for, and that is what bounds both the voice list and
//! the ring of retired buffers.

use std::sync::Arc;
use std::sync::atomic::{AtomicU32, AtomicU64, Ordering};

use rtrb::{Consumer, Producer, PushError, RingBuffer};

/// Frames mixed at a time, whatever the device asks for.
pub const BLOCK: usize = 1024;
/// How many effects can be playing, or stopping, at once.
pub const MAX_EFFECTS: usize = 1024;
/// How many tracks of music can be playing, those fading out included.
pub const MAX_TRACKS: usize = 32;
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
    pub duck: Option<Duck>,
    pub finished: bool,
}

/// Music playing: one or more layers, decoded as they are heard.
pub struct Track {
    pub id: u64,
    /// A stereo pair for every layer, frame by frame, so that no layer can get
    /// ahead of another. Its other end is dropped after the last frame.
    pub ring: Consumer<f32>,
    /// Each layer's level, ramping when the game changes it.
    pub levels: Vec<Fade>,
    pub gain: f32,
    pub fade: Option<Fade>,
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
    }

    fn mix_samples(&mut self, samples: &[f32], out: &mut [f32]) {
        let back = self.loop_start as usize;
        let mut seam = self.seam();
        for frame in out.as_chunks_mut::<2>().0 {
            if self.cursor >= self.loop_end {
                if !self.wrap() {
                    self.finished = true;
                    return;
                }
                seam = self.seam();
            }
            let (left, right) = sample_at(samples, self.cursor, seam, back);
            frame[0] += left * self.gain_left;
            frame[1] += right * self.gain_right;
            self.cursor += self.step;
        }
        // A voice whose last frame was this block's has ended now, not at
        // the start of the next.
        if self.loops == 0 && self.cursor >= self.loop_end {
            self.finished = true;
        }
    }
}

impl Track {
    /// Fade from wherever this track's fade is now to silence, then end.
    fn fade_out(&mut self, frames: u64) {
        let from = self.fade.map_or(1.0, |fade| fade.gain());
        self.fade = Some(Fade::new(from, 0.0, frames, true));
    }

    /// How many frames are decoded and waiting, and whether they are the last.
    fn ready(&self) -> (usize, bool) {
        // In this order: once the other end is gone, nothing is added.
        let last = self.ring.is_abandoned();
        (self.ring.slots() / (2 * self.levels.len()), last)
    }

    /// Add this track's next `out.len() / 2` frames into `out`.
    ///
    /// Returns how many of them had not been decoded in time, and are silent.
    fn mix_into(&mut self, out: &mut [f32]) -> usize {
        let width = 2 * self.levels.len();
        let wanted = out.len() / 2;
        let (ready, last) = self.ready();
        let frames = ready.min(wanted);
        let missed = if last { 0 } else { wanted - frames };
        // A track whose last frame is this block's has ended now, not at the
        // start of the next.
        self.finished |= last && ready <= wanted;
        if let Ok(chunk) = self.ring.read_chunk(frames * width) {
            // The ring holds a whole number of frames, so none is split.
            let (first, second) = chunk.as_slices();
            let decoded = first.chunks_exact(width).chain(second.chunks_exact(width));
            for (frame, layers) in out.as_chunks_mut::<2>().0.iter_mut().zip(decoded) {
                let gain = self.gain * self.fade.as_mut().map_or(1.0, Fade::next);
                for (pair, level) in layers.as_chunks::<2>().0.iter().zip(&mut self.levels) {
                    let gain = gain * level.next();
                    frame[0] += pair[0] * gain;
                    frame[1] += pair[1] * gain;
                }
            }
            chunk.commit_all();
        }
        if let Some(fade) = &mut self.fade {
            // A track that has stalled fades out all the same.
            fade.elapsed = fade.elapsed.saturating_add(missed as u64);
            if fade.done() {
                self.finished |= fade.stop_at_end;
                self.fade = None;
            }
        }
        missed
    }
}

/// What the game asks of the engine.
pub enum Command {
    Start(Voice),
    /// Start a track, fading the others out over `crossfade` frames if it is
    /// given.
    StartTrack { track: Track, crossfade: Option<u64> },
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

/// What has ended, to be freed elsewhere.
pub enum Retired {
    /// A voice's id, and what it was playing.
    Voice(u64, #[allow(dead_code)] Option<Arc<Vec<f32>>>),
    Track(Track),
}

/// The control side's ends of the two rings.
pub struct Link {
    pub commands: Producer<Command>,
    pub retired: Consumer<Retired>,
    /// How far the music is dipped, as the bits of an `f32`.
    pub duck: Arc<AtomicU32>,
    /// Frames of music that were silent because they were not decoded in time.
    pub missed: Arc<AtomicU64>,
}

/// The voices, and how to mix them.
pub struct Engine {
    voices: Vec<Voice>,
    tracks: Vec<Track>,
    commands: Consumer<Command>,
    retired: Producer<Retired>,
    paused: [bool; GROUPS],
    /// How far the music is dipped now: 0 not at all, 1 to silence.
    duck: f64,
    /// How fast the music comes back, per frame.
    duck_release: f64,
    duck_shown: Arc<AtomicU32>,
    missed: Arc<AtomicU64>,
    /// The music's mix before the duck is applied.
    music_mix: Vec<f32>,
}

/// Make an engine and the link that drives it.
pub fn link() -> (Link, Engine) {
    let (commands, incoming) = RingBuffer::new(MAX_COMMANDS);
    let (outgoing, retired) = RingBuffer::new(MAX_EFFECTS + MAX_TRACKS);
    let duck = Arc::new(AtomicU32::new(0));
    let missed = Arc::new(AtomicU64::new(0));
    let engine = Engine {
        voices: Vec::with_capacity(MAX_EFFECTS),
        tracks: Vec::with_capacity(MAX_TRACKS),
        commands: incoming,
        retired: outgoing,
        paused: [false; GROUPS],
        duck: 0.0,
        duck_release: 1.0,
        duck_shown: duck.clone(),
        missed: missed.clone(),
        music_mix: vec![0.0; BLOCK * 2],
    };
    (Link { commands, retired, duck, missed }, engine)
}

/// Hand what has ended to the control side.
fn retire(retired: &mut Producer<Retired>, ended: Retired) {
    // The ring holds as many as there can be, so it is never full. If it were,
    // leaking a buffer beats freeing one on the audio thread.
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
            self.remove_tracks(|track| track.finished);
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
                        retire(&mut self.retired, Retired::Voice(voice.id, voice.samples.take()));
                    }
                }
                Command::StartTrack { track, crossfade } => {
                    if let Some(frames) = crossfade {
                        self.tracks.iter_mut().for_each(|playing| playing.fade_out(frames));
                    }
                    if self.tracks.len() < self.tracks.capacity() {
                        self.tracks.push(track);
                    } else {
                        retire(&mut self.retired, Retired::Track(track));
                    }
                }
                Command::Stop(id) => self.remove(|voice| voice.id == id),
                Command::StopEffects => self.remove(|_| true),
                Command::StopMusic => self.remove_tracks(|_| true),
                Command::FadeMusic(frames) => {
                    if self.paused[GROUP_MUSIC] {
                        // A paused fade would never end.
                        self.remove_tracks(|_| true);
                    }
                    self.tracks.iter_mut().for_each(|track| track.fade_out(frames));
                }
                Command::Gains { voice, left, right } => {
                    if let Some(found) = self.voices.iter_mut().find(|v| v.id == voice) {
                        found.gain_left = left;
                        found.gain_right = right;
                    }
                }
                Command::MusicGain(gain) => {
                    self.tracks.iter_mut().for_each(|track| track.gain = gain);
                }
                Command::LayerLevel { track, layer, level, frames } => {
                    let found = self.tracks.iter_mut().find(|playing| playing.id == track);
                    if let Some(old) = found.and_then(|track| track.levels.get_mut(layer)) {
                        *old = Fade::new(old.gain(), level, frames, false);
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

    /// Whether a track has fewer than `frames` frames decoded, and more to come.
    pub fn is_waiting_for(&self, frames: usize) -> bool {
        !self.paused[GROUP_MUSIC]
            && self.tracks.iter().map(Track::ready).any(|(ready, last)| !last && ready < frames)
    }

    /// Take the voices `ended` picks out of the list, in place.
    fn remove(&mut self, ended: impl Fn(&Voice) -> bool) {
        let retired = &mut self.retired;
        self.voices.retain_mut(|voice| {
            if !ended(voice) {
                return true;
            }
            retire(retired, Retired::Voice(voice.id, voice.samples.take()));
            false
        });
    }

    /// Take the tracks `ended` picks out of the list, in place.
    fn remove_tracks(&mut self, ended: impl Fn(&Track) -> bool) {
        while let Some(index) = self.tracks.iter().position(&ended) {
            let track = self.tracks.swap_remove(index);
            retire(&mut self.retired, Retired::Track(track));
        }
    }

    fn mix(&mut self, out: &mut [f32]) {
        out.fill(0.0);
        let (target, attack) = self.duck_target();
        let paused = self.paused;
        for voice in self.voices.iter_mut().filter(|voice| !paused[voice.group]) {
            voice.mix_into(out);
        }
        let tracks = self.tracks.iter_mut().filter(|_| !paused[GROUP_MUSIC]);
        let missed: usize;
        if target == 0.0 && self.duck == 0.0 {
            // Nothing ducks the music: it mixes straight in.
            missed = tracks.map(|track| track.mix_into(out)).sum();
        } else {
            let music = &mut self.music_mix[..out.len()];
            music.fill(0.0);
            missed = tracks.map(|track| track.mix_into(music)).sum();
            // The duck moves a frame at a time, so a dip is a ramp, not a step.
            let heard = music.as_chunks::<2>().0;
            for (frame, heard) in out.as_chunks_mut::<2>().0.iter_mut().zip(heard) {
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
        if missed > 0 {
            self.missed.fetch_add(missed as u64, Ordering::Relaxed);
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
            duck: None,
            finished: false,
        }
    }

    fn flat(frames: usize, value: f32) -> Vec<f32> {
        vec![value; frames * 2]
    }

    /// A track whose every layer holds its own value, and the end that feeds it.
    fn track(id: u64, frames: usize, values: &[f32]) -> (Track, Producer<f32>) {
        let (mut fill, ring) = RingBuffer::new(frames * 2 * values.len());
        for _ in 0..frames {
            for &value in values {
                assert!(fill.push(value).is_ok() && fill.push(value).is_ok());
            }
        }
        let levels = vec![Fade::steady(1.0); values.len()];
        (Track { id, ring, levels, gain: 1.0, fade: None, finished: false }, fill)
    }

    fn play(link: &mut Link, track: Track) {
        send(link, Command::StartTrack { track, crossfade: None });
    }

    fn send(link: &mut Link, command: Command) {
        assert!(link.commands.push(command).is_ok(), "the ring is full");
    }

    fn left(engine: &mut Engine, frames: usize) -> Vec<f32> {
        let mut out = vec![0.0; frames * 2];
        engine.render(&mut out);
        out.as_chunks::<2>().0.iter().map(|frame| frame[0]).collect()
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
        let (old, _feed) = track(8, 5000, &[0.1]);
        play(&mut link, old);
        let (new, _feed) = track(9, 5000, &[0.1; 8]);
        send(&mut link, Command::StartTrack { track: new, crossfade: Some(300) });
        send(&mut link, Command::LayerLevel { track: 9, layer: 3, level: 0.0, frames: 100 });
        send(&mut link, Command::Stop(2));
        send(&mut link, Command::FadeMusic(700));
        // More than one block, so sounds start, duck, fade and end in here.
        let mut out = vec![0.0; BLOCK * 6];
        let touched = crate::counting::allocations(|| engine.render(&mut out));
        assert_eq!(touched, 0);
        assert!(engine.voices.is_empty() && engine.tracks.is_empty());
        let ended = std::iter::from_fn(|| link.retired.pop().ok()).count();
        assert_eq!(ended, 66);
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
        assert!(matches!(ended, Retired::Voice(1, _)));
        drop(ended);
        assert_eq!(Arc::strong_count(&samples), 1);
    }

    #[test]
    fn every_voice_there_is_room_for_can_end_uncollected() {
        let (mut link, mut engine) = link();
        for id in 0..MAX_EFFECTS as u64 {
            if link.commands.is_full() {
                engine.apply();
            }
            send(&mut link, Command::Start(voice(id + 1, flat(4, 0.0))));
        }
        left(&mut engine, 8);
        assert_eq!(link.retired.slots(), MAX_EFFECTS);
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
        let (music, _feed) = track(1, 4000, &[0.5]);
        play(&mut link, music);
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
    fn a_track_plays_its_layers_at_their_levels() {
        let (mut link, mut engine) = link();
        let (mut music, _feed) = track(5, 64, &[0.1, 0.2, 0.4]);
        music.levels[2] = Fade::steady(0.0);
        play(&mut link, music);
        assert!(left(&mut engine, 8).iter().all(|&value| (value - 0.3).abs() < 1e-6));
        send(&mut link, Command::LayerLevel { track: 5, layer: 2, level: 1.0, frames: 4 });
        let heard = left(&mut engine, 8);
        for (value, expected) in heard.iter().zip([0.3, 0.4, 0.5, 0.6, 0.7, 0.7]) {
            assert!((value - expected).abs() < 1e-6, "{heard:?}");
        }
    }

    #[test]
    fn a_track_ends_after_its_last_frame_and_not_before() {
        let (mut link, mut engine) = link();
        let (music, mut feed) = track(5, 10, &[0.1]);
        play(&mut link, music);
        assert_eq!(left(&mut engine, 12)[9..], [0.1, 0.0, 0.0]);
        assert_eq!(link.missed.load(Ordering::Relaxed), 2);
        assert_eq!(engine.tracks.len(), 1, "more may be decoded yet");
        assert!(feed.push(0.2).is_ok() && feed.push(0.2).is_ok());
        drop(feed);
        assert_eq!(left(&mut engine, 2), [0.2, 0.0]);
        assert!(engine.tracks.is_empty());
        assert_eq!(link.missed.load(Ordering::Relaxed), 2);
    }

    #[test]
    fn a_track_that_has_stalled_still_fades_out() {
        let (mut link, mut engine) = link();
        let (music, _feed) = track(5, 4, &[0.1]);
        play(&mut link, music);
        send(&mut link, Command::FadeMusic(100));
        left(&mut engine, 90);
        assert_eq!(engine.tracks.len(), 1);
        left(&mut engine, 20);
        assert!(engine.tracks.is_empty());
    }

    #[test]
    fn stopping_paused_music_with_a_fade_ends_it() {
        let (mut link, mut engine) = link();
        let (music, _feed) = track(1, 64, &[0.1]);
        play(&mut link, music);
        send(&mut link, Command::Pause { group: GROUP_MUSIC, paused: true });
        send(&mut link, Command::FadeMusic(48_000));
        left(&mut engine, 8);
        assert!(engine.tracks.is_empty());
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
