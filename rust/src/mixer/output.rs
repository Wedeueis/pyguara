//! What takes the mix: a device, or a clock when there is none.

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use super::engine::{BLOCK, Engine};

/// How often the clock wakes.
const TICK: Duration = Duration::from_millis(10);

/// A thread that renders until this is dropped, which waits for it to end.
pub struct Worker {
    running: Arc<AtomicBool>,
    thread: Option<JoinHandle<()>>,
}

impl Worker {
    /// Start `work`, which returns once the flag it is given is false.
    pub fn start(
        name: &str,
        work: impl FnOnce(&AtomicBool) + Send + 'static,
    ) -> Result<Self, String> {
        let running = Arc::new(AtomicBool::new(true));
        let flag = running.clone();
        let thread = thread::Builder::new()
            .name(name.to_owned())
            .spawn(move || work(&flag))
            .map_err(|error| format!("no thread for the audio: {error}"))?;
        Ok(Self { running, thread: Some(thread) })
    }
}

impl Drop for Worker {
    fn drop(&mut self) {
        self.running.store(false, Ordering::Relaxed);
        if let Some(thread) = self.thread.take() {
            // A panic there has been reported already, and the thread is gone.
            let _ = thread.join();
        }
    }
}

/// Renders and discards in real time, so sounds end when they would have.
pub fn silent_clock(mut engine: Engine, rate: u32) -> Result<Worker, String> {
    Worker::start("pyguara-silent", move |running| discard(&mut engine, rate, running))
}

/// Render at `rate` and drop what comes out, until `running` is false.
pub fn discard(engine: &mut Engine, rate: u32, running: &AtomicBool) {
    let mut buffer = vec![0.0f32; BLOCK * 2];
    let mut last = Instant::now();
    // The part of a frame the last tick was short of.
    let mut owed = 0.0f64;
    while running.load(Ordering::Relaxed) {
        thread::sleep(TICK);
        let now = Instant::now();
        // A machine that slept does not have its sounds played back.
        let passed = (now - last).as_secs_f64().min(1.0);
        last = now;
        owed += passed * f64::from(rate);
        while owed >= 1.0 {
            let frames = (owed as usize).min(BLOCK);
            engine.render(&mut buffer[..frames * 2]);
            owed -= frames as f64;
        }
    }
}
