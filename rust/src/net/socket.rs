//! The UDP socket and its thread: a thin loop around the sans-IO core.
//!
//! This thread never takes the GIL, so a stalled Python frame delays game state
//! and not the connection: it keeps acknowledging, resending and sending
//! keepalives. Every `recv` and `send` error is survivable. Windows reports an
//! earlier ICMP port-unreachable as a failed `recv_from`, for one, and anyone
//! can provoke that, so an error must never end the loop.

use std::io::ErrorKind;
use std::net::{SocketAddr, UdpSocket};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use rustix::event::{PollFd, PollFlags, Timespec, poll};
use rustix::io::Errno;

use super::link::{self, lock};

pub type UdpCore = link::Core<SocketAddr>;

/// `renet` spends its byte budget per tick, so this also paces sends.
pub const TICK: Duration = Duration::from_micros(8_333);
/// Over any real MTU, so a datagram too large for the protocol arrives whole
/// and is rejected, rather than being truncated into something plausible.
const RECEIVE_BUFFER_BYTES: usize = 2048;

pub struct SocketThread {
    stop: Arc<AtomicBool>,
    handle: JoinHandle<()>,
    pub local_addr: SocketAddr,
}

impl SocketThread {
    pub fn start(core: Arc<Mutex<UdpCore>>, bind: SocketAddr) -> std::io::Result<Self> {
        let socket = UdpSocket::bind(bind)?;
        socket.set_nonblocking(true)?;
        let local_addr = socket.local_addr()?;
        let stop = Arc::new(AtomicBool::new(false));
        let thread_stop = Arc::clone(&stop);
        let handle = std::thread::Builder::new()
            .name("pyguara-net".to_string())
            .spawn(move || run(&core, &socket, &thread_stop))?;
        Ok(Self { stop, handle, local_addr })
    }

    pub fn is_running(&self) -> bool {
        !self.handle.is_finished()
    }

    pub fn stop(self) {
        self.stop.store(true, Ordering::Release);
        let _ = self.handle.join();
    }
}

fn run(core: &Mutex<UdpCore>, socket: &UdpSocket, stop: &AtomicBool) {
    // The core guards each peer. This is the last line behind that: if the loop
    // itself dies, Python is told, because a thread that vanished silently is
    // exactly what the plan forbids.
    let outcome = catch_unwind(AssertUnwindSafe(|| pump(core, socket, stop)));
    if outcome.is_err() {
        lock(core).fatal("the network thread failed");
    }
}

/// The next datagram, waiting no longer than `wait` for one.
///
/// By `poll`, never by a timeout on the socket (`SO_RCVTIMEO`). On Windows the
/// result of a `recv` that had timed out was written over this thread's stack
/// after it had returned, and the game crashed. On Linux the timeout is rounded
/// up to a timer tick, which can be longer than a network tick.
fn receive(
    socket: &UdpSocket,
    buffer: &mut [u8],
    wait: Duration,
) -> std::io::Result<(usize, SocketAddr)> {
    let timeout = Timespec::try_from(wait).map_err(|_| ErrorKind::InvalidInput)?;
    match poll(&mut [PollFd::new(socket, PollFlags::IN)], Some(&timeout)) {
        Ok(0) => Err(ErrorKind::WouldBlock.into()),
        Ok(_) => socket.recv_from(buffer),
        // A signal: the caller works out what is left to wait.
        Err(Errno::INTR) => Err(ErrorKind::Interrupted.into()),
        Err(error) => {
            // The loop must not spin on an error that keeps coming.
            std::thread::sleep(wait);
            Err(error.into())
        }
    }
}

fn pump(core: &Mutex<UdpCore>, socket: &UdpSocket, stop: &AtomicBool) {
    let mut buffer = [0u8; RECEIVE_BUFFER_BYTES];
    let mut last_tick = Instant::now();
    while !stop.load(Ordering::Acquire) {
        let left = TICK.saturating_sub(last_tick.elapsed());
        if let Ok((length, source)) = receive(socket, &mut buffer, left) {
            lock(core).on_datagram(source, &mut buffer[..length]);
        }
        let elapsed = last_tick.elapsed();
        if elapsed >= TICK {
            last_tick += elapsed;
            let outgoing = {
                let mut guard = lock(core);
                guard.tick(elapsed);
                guard.take_outgoing()
            };
            for (address, wire) in outgoing {
                let _ = socket.send_to(&wire, address);
            }
        }
    }

    let outgoing = {
        let mut guard = lock(core);
        guard.shutdown();
        guard.take_outgoing()
    };
    for (address, wire) in outgoing {
        let _ = socket.send_to(&wire, address);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_datagram_is_received_at_once_and_none_is_waited_for_no_longer_than_asked() {
        let socket = UdpSocket::bind("127.0.0.1:0").expect("a free port");
        socket.set_nonblocking(true).expect("it can be");
        let mut buffer = [0u8; 16];
        let began = Instant::now();
        assert!(receive(&socket, &mut buffer, TICK).is_err());
        assert!((TICK..TICK * 60).contains(&began.elapsed()), "waited {:?}", began.elapsed());
        let began = Instant::now();
        assert!(receive(&socket, &mut buffer, Duration::from_millis(1010)).is_err());
        assert!(began.elapsed() >= Duration::from_secs(1), "a whole second is lost");

        let here = socket.local_addr().expect("it is bound");
        socket.send_to(b"hello", here).expect("it is open");
        let began = Instant::now();
        let heard = receive(&socket, &mut buffer, Duration::from_millis(900)).expect("it was sent");
        assert_eq!((heard, &buffer[..5]), ((5, here), &b"hello"[..]));
        assert!(began.elapsed() < Duration::from_millis(500));
    }
}
