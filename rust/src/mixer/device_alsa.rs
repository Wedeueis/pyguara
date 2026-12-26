//! Linux's device: ALSA, loaded with `dlopen` when a mixer opens one.
//!
//! **Not cpal, and not linked**, because a linked `libasound.so.2` is a
//! load-time dependency of the whole extension: on a machine without it --
//! a slim container, a server, a minimal CI image -- `import
//! pyguara.pyguara_core_rs` failed, taking every native store with it. Loaded
//! here, a missing ALSA is one more reason the mixer is silent.
//!
//! It plays through ALSA's `default` device, which on a desktop is
//! PipeWire's or PulseAudio's plugin, as cpal's did. Only the simple API is
//! used: `snd_pcm_set_params` asks for 16-bit stereo at 48 kHz and lets the
//! plug layer convert, and a thread mixes a period at a time into the
//! blocking `snd_pcm_writei`. `PYGUARA_ALSA_DEVICE` names another device;
//! ALSA's `null` takes samples with no card, which is how this is tested.

use std::ffi::{CStr, CString, c_char, c_int, c_long, c_uint, c_ulong, c_void};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use libloading::Library;

use super::engine::Engine;
use super::output::{Worker, discard};

/// A playing device; dropping it stops the writer and closes ALSA.
pub type Stream = Worker;

const RATE: u32 = 48_000;
/// Frames mixed per write: about 5 ms.
const PERIOD: usize = 256;
/// What ALSA may hold, in microseconds.
const LATENCY_US: c_uint = 40_000;
const SND_PCM_STREAM_PLAYBACK: c_int = 0;
const SND_PCM_FORMAT_S16_LE: c_int = 2;
const SND_PCM_ACCESS_RW_INTERLEAVED: c_int = 3;

type Open = unsafe extern "C" fn(*mut *mut c_void, *const c_char, c_int, c_int) -> c_int;
type SetParams =
    unsafe extern "C" fn(*mut c_void, c_int, c_int, c_uint, c_uint, c_int, c_uint) -> c_int;
type Writei = unsafe extern "C" fn(*mut c_void, *const c_void, c_ulong) -> c_long;
type Recover = unsafe extern "C" fn(*mut c_void, c_int, c_int) -> c_int;
type Close = unsafe extern "C" fn(*mut c_void) -> c_int;
type StrError = unsafe extern "C" fn(c_int) -> *const c_char;
type Quiet = unsafe extern "C" fn(*const c_char, c_int, *const c_char, c_int, *const c_char, ...);
type SetErrorHandler = unsafe extern "C" fn(Option<Quiet>) -> c_int;

/// Takes ALSA's error reports while a device opens, and drops them.
///
/// ALSA prints its config's complaints straight to stderr -- eight lines
/// of `ALSA lib confmisc.c` on a machine with no card -- where the mixer
/// already says in one why it is silent. Variadic, as ALSA declares it.
unsafe extern "C" fn quiet(_: *const c_char, _: c_int, _: *const c_char, _: c_int, _: *const c_char, _: ...) {}

struct Alsa {
    // Held so the functions below stay loaded.
    _library: Library,
    open: Open,
    set_params: SetParams,
    writei: Writei,
    recover: Recover,
    drop_pcm: Close,
    close: Close,
    strerror: StrError,
    set_error_handler: SetErrorHandler,
}

impl Alsa {
    fn load() -> Result<Self, String> {
        // SAFETY: libasound's initialisers have no preconditions, and each
        // symbol is read with the signature alsa/pcm.h gives it.
        unsafe {
            let library = Library::new("libasound.so.2")
                .map_err(|error| format!("ALSA is not installed ({error})"))?;
            macro_rules! symbol {
                ($name:literal) => {
                    *library
                        .get($name)
                        .map_err(|error| format!("ALSA lacks a function: {error}"))?
                };
            }
            Ok(Self {
                open: symbol!(b"snd_pcm_open\0"),
                set_params: symbol!(b"snd_pcm_set_params\0"),
                writei: symbol!(b"snd_pcm_writei\0"),
                recover: symbol!(b"snd_pcm_recover\0"),
                drop_pcm: symbol!(b"snd_pcm_drop\0"),
                close: symbol!(b"snd_pcm_close\0"),
                strerror: symbol!(b"snd_strerror\0"),
                set_error_handler: symbol!(b"snd_lib_error_set_handler\0"),
                _library: library,
            })
        }
    }

    fn error(&self, code: c_int) -> String {
        // SAFETY: snd_strerror returns a static string for any code.
        unsafe { CStr::from_ptr((self.strerror)(code)) }.to_string_lossy().into_owned()
    }
}

/// An open playback handle, closed when dropped.
struct Pcm {
    alsa: Arc<Alsa>,
    handle: *mut c_void,
}

// SAFETY: ALSA's handles may be used from any thread, one at a time, and a
// `Pcm` is owned: opened here, then moved to the writer.
unsafe impl Send for Pcm {}

impl Drop for Pcm {
    fn drop(&mut self) {
        // SAFETY: the handle is open, and nothing can use it after this.
        unsafe {
            (self.alsa.drop_pcm)(self.handle);
            (self.alsa.close)(self.handle);
        }
    }
}

impl Pcm {
    /// Open `name` for 16-bit stereo playback at `RATE`.
    fn open(alsa: Arc<Alsa>, name: &str) -> Result<Self, String> {
        let c_name = CString::new(name).map_err(|_| "bad device name".to_owned())?;
        let mut handle: *mut c_void = std::ptr::null_mut();
        // SAFETY: `handle` is only written to, and only by a call that opens it.
        let code = unsafe { (alsa.open)(&mut handle, c_name.as_ptr(), SND_PCM_STREAM_PLAYBACK, 0) };
        if code < 0 {
            return Err(format!("ALSA could not open {name:?}: {}", alsa.error(code)));
        }
        let pcm = Self { alsa, handle };
        // SAFETY: the handle was opened above, and `pcm` closes it if this fails.
        let code = unsafe {
            (pcm.alsa.set_params)(
                pcm.handle,
                SND_PCM_FORMAT_S16_LE,
                SND_PCM_ACCESS_RW_INTERLEAVED,
                2,
                RATE,
                1,
                LATENCY_US,
            )
        };
        if code < 0 {
            return Err(format!("ALSA refused 16-bit stereo at {RATE} Hz: {}", pcm.alsa.error(code)));
        }
        Ok(pcm)
    }

    /// Write whole stereo frames, waiting for the device to take them.
    ///
    /// Returns ALSA's reason if the device has stopped for good. An underrun
    /// or a suspend is recovered from.
    fn write(&mut self, samples: &[i16], running: &AtomicBool) -> Result<(), String> {
        let mut rest = samples;
        while !rest.is_empty() && running.load(Ordering::Relaxed) {
            // SAFETY: `rest` holds that many whole frames, and the handle is open.
            let wrote = unsafe {
                (self.alsa.writei)(self.handle, rest.as_ptr().cast(), (rest.len() / 2) as c_ulong)
            };
            if wrote >= 0 {
                rest = &rest[(wrote as usize * 2).min(rest.len())..];
                continue;
            }
            // SAFETY: the handle is open.
            if unsafe { (self.alsa.recover)(self.handle, wrote as c_int, 1) } < 0 {
                return Err(self.alsa.error(wrote as c_int));
            }
        }
        Ok(())
    }
}

/// Open the device and start writing to it.
///
/// Returns the stream, the rate it runs at, and its name.
pub fn open(engine: Engine) -> Result<(Stream, u32, String), String> {
    let alsa = Arc::new(Alsa::load()?);
    let name = std::env::var("PYGUARA_ALSA_DEVICE").unwrap_or_else(|_| "default".to_owned());
    // SAFETY: `quiet` has the signature ALSA calls its handler with.
    unsafe { (alsa.set_error_handler)(Some(quiet)) };
    let opened = Pcm::open(alsa.clone(), &name);
    // SAFETY: None is ALSA's documented way back to its own handler, and the
    // library is loaded while `alsa` is held.
    unsafe { (alsa.set_error_handler)(None) };
    let pcm = opened?;
    let stream = Worker::start("pyguara-alsa", move |running| write(pcm, engine, running))?;
    Ok((stream, RATE, format!("ALSA {name}")))
}

/// Mix a period at a time into the device until `running` is false.
///
/// A device that stops for good is reported, and the game plays on in
/// silence, its sounds still ending when they would have.
fn write(mut pcm: Pcm, mut engine: Engine, running: &AtomicBool) {
    let mut mix = vec![0.0f32; PERIOD * 2];
    let mut samples = vec![0i16; PERIOD * 2];
    while running.load(Ordering::Relaxed) {
        engine.render(&mut mix);
        for (out, &value) in samples.iter_mut().zip(&mix) {
            *out = (value * 32767.0) as i16;
        }
        if let Err(reason) = pcm.write(&samples, running) {
            eprintln!("pyguara audio: ALSA stopped: {reason}");
            drop(pcm);
            discard(&mut engine, RATE, running);
            return;
        }
    }
}
