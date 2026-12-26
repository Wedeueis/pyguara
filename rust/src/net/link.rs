//! What both transports have in common: the channels and their limits, what is
//! kept for Python and how much of it, and the shell around either side that
//! contains a panic.

use std::collections::{HashMap, VecDeque};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::{Mutex, MutexGuard};
use std::time::Duration;

use renet::{
    Bytes, ChannelConfig, ConnectionConfig, NetworkInfo, RenetClient, RenetServer, SendType,
};

pub const TIMEOUT_SECONDS: i32 = 10;

/// `renet`'s `SLICE_SIZE`, which it does not export. Pinned with the crate.
pub const SLICE_SIZE: usize = 1200;

/// Per peer, once authenticated. A connected client's normal load is a few
/// hundred datagrams a second.
pub const PEER_DATAGRAMS_PER_SECOND: f64 = 1500.0;
pub const PEER_DATAGRAM_BURST: f64 = 2000.0;
pub const PEER_DROPS_BEFORE_KICK: u32 = 30_000;

/// Shared by every address that has not authenticated.
pub const UNAUTH_DATAGRAMS_PER_SECOND: f64 = 200.0;
pub const UNAUTH_DATAGRAM_BURST: f64 = 400.0;

/// Past this, reliable messages wait in `renet`, whose own limit then ends the
/// connection, and unreliable ones are dropped. So a long stall is bounded.
/// Peers share it evenly: see `Inbox`.
pub const INBOX_LIMIT_BYTES: usize = 32 * 1024 * 1024;
/// What keeping a message costs besides its bytes, or empty ones would be free.
const MESSAGE_OVERHEAD_BYTES: usize = 64;

pub const FLUSH_TIMEOUT: Duration = Duration::from_secs(5);
pub const DISCONNECT_REPEATS: usize = 3;

const CONTROL: u8 = 0;
const EVENTS: u8 = 1;
const COMMANDS: u8 = 2;
const SNAPSHOT: u8 = 3;
const LEVEL: u8 = 4;
pub const CHANNEL_COUNT: u8 = 5;

const KIB: usize = 1024;
const MIB: usize = 1024 * KIB;

pub struct ChannelSpec {
    pub id: u8,
    pub reliable: bool,
    pub client_to_host_bytes: usize,
    pub host_to_client_bytes: usize,
}

/// In priority order: `renet` spends each tick's byte budget front to back, so
/// a level transfer can never starve events or snapshots. Client limits are
/// small on purpose. They bound what a client can make the host allocate, and
/// `renet` checks them before allocating for a slice.
pub const CHANNELS: [ChannelSpec; CHANNEL_COUNT as usize] = [
    ChannelSpec { id: CONTROL, reliable: true, client_to_host_bytes: 16 * KIB, host_to_client_bytes: 16 * KIB },
    ChannelSpec { id: COMMANDS, reliable: false, client_to_host_bytes: 64 * KIB, host_to_client_bytes: 64 * KIB },
    ChannelSpec { id: EVENTS, reliable: true, client_to_host_bytes: 256 * KIB, host_to_client_bytes: MIB },
    ChannelSpec { id: SNAPSHOT, reliable: false, client_to_host_bytes: 64 * KIB, host_to_client_bytes: 2 * MIB },
    ChannelSpec { id: LEVEL, reliable: true, client_to_host_bytes: 64 * KIB, host_to_client_bytes: 16 * MIB },
];

pub fn connection_config(send_bytes_per_tick: u64) -> ConnectionConfig {
    let config = |bytes: fn(&ChannelSpec) -> usize| -> Vec<ChannelConfig> {
        CHANNELS
            .iter()
            .map(|spec| ChannelConfig {
                channel_id: spec.id,
                max_memory_usage_bytes: bytes(spec),
                send_type: if spec.reliable {
                    SendType::ReliableOrdered { resend_time: Duration::from_millis(100) }
                } else {
                    SendType::Unreliable
                },
            })
            .collect()
    };
    ConnectionConfig {
        available_bytes_per_tick: send_bytes_per_tick,
        server_channels_config: config(|spec| spec.host_to_client_bytes),
        client_channels_config: config(|spec| spec.client_to_host_bytes),
    }
}

/// What a send may ask `renet` to check, so that a message accepted here cannot
/// end the connection at the other end.
///
/// `renet`'s sender counts actual bytes, but its receiver charges a sliced message
/// as whole slices, against the same limit, and disconnects when over. Rounding
/// can at most double a message's charge (1,201 bytes is charged 2,400), so a
/// reliable channel only accepts a send that would fit in half its limit.
pub fn bytes_to_check(channel: u8, length: usize, limit: fn(&ChannelSpec) -> usize) -> usize {
    let Some(spec) = CHANNELS.iter().find(|spec| spec.id == channel) else {
        return length;
    };
    if spec.reliable {
        length.div_ceil(SLICE_SIZE) * SLICE_SIZE + limit(spec) / 2
    } else {
        length
    }
}

/// What Python sees come out of a core.
pub enum Event {
    Connected { peer: u64, user_data: Vec<u8> },
    Disconnected { peer: u64, reason: String },
    Message { peer: u64, channel: u8, data: Bytes },
    /// The core itself failed. It is inert from here, and says so rather than
    /// leaving Python to wonder why nothing arrives.
    Fatal { reason: String },
}

/// Counted so a test, and a debug overlay, can see what the guards are doing.
#[derive(Default, Clone, Copy)]
pub struct Counters {
    pub implausible: u64,
    pub wrong_source: u64,
    pub unauth_over_budget: u64,
    pub peer_over_budget: u64,
    pub panics: u64,
}

#[derive(Clone, Copy)]
pub struct LinkStats {
    pub rtt: f64,
    pub packet_loss: f64,
    pub bytes_sent_per_second: f64,
    pub bytes_received_per_second: f64,
}

impl From<NetworkInfo> for LinkStats {
    fn from(info: NetworkInfo) -> Self {
        Self {
            rtt: info.rtt,
            packet_loss: info.packet_loss,
            bytes_sent_per_second: info.bytes_sent_per_second,
            bytes_received_per_second: info.bytes_received_per_second,
        }
    }
}

pub struct Bucket {
    tokens: f64,
    rate: f64,
    burst: f64,
}

impl Bucket {
    pub fn new(rate: f64, burst: f64) -> Self {
        Self { tokens: burst, rate, burst }
    }

    pub fn refill(&mut self, seconds: f64) {
        self.tokens = (self.tokens + seconds * self.rate).min(self.burst);
    }

    pub fn take(&mut self) -> bool {
        if self.tokens >= 1.0 {
            self.tokens -= 1.0;
            true
        } else {
            false
        }
    }
}

/// What Python has not taken yet, by who sent it, so that one peer can fill its
/// own share and nobody else's.
pub struct Inbox {
    share: usize,
    held: HashMap<u64, usize>,
}

impl Inbox {
    pub fn shared_by(peers: usize) -> Self {
        Self { share: INBOX_LIMIT_BYTES / peers.max(1), held: HashMap::new() }
    }

    pub fn has_room(&self, peer: u64) -> bool {
        self.held.get(&peer).is_none_or(|held| *held < self.share)
    }

    pub fn add(&mut self, peer: u64, bytes: usize) {
        *self.held.entry(peer).or_default() += bytes + MESSAGE_OVERHEAD_BYTES;
    }

    pub fn clear(&mut self) {
        self.held.clear();
    }
}

/// What a side has for Python: events, and the messages among them.
pub struct Mail {
    events: VecDeque<Event>,
    inbox: Inbox,
    pub counters: Counters,
    fatal: bool,
}

impl Mail {
    pub fn shared_by(peers: usize) -> Self {
        Self {
            events: VecDeque::new(),
            inbox: Inbox::shared_by(peers),
            counters: Counters::default(),
            fatal: false,
        }
    }

    pub fn push(&mut self, event: Event) {
        self.events.push_back(event);
    }

    /// Take a peer's messages out of `renet` while there is room for them.
    pub fn pump(&mut self, peer: u64, mut receive: impl FnMut(u8) -> Option<Bytes>) {
        for spec in &CHANNELS {
            while self.inbox.has_room(peer) {
                let Some(data) = receive(spec.id) else {
                    break;
                };
                self.inbox.add(peer, data.len());
                self.events.push_back(Event::Message { peer, channel: spec.id, data });
            }
        }
    }
}

/// Queue a host's message. False if there is no such peer, or no room for it.
pub fn send_to(renet: &mut RenetServer, peer: u64, channel: u8, data: &[u8]) -> bool {
    let needed = bytes_to_check(channel, data.len(), |spec| spec.host_to_client_bytes);
    if !renet.is_connected(peer) || !renet.can_send_message(peer, channel, needed) {
        return false;
    }
    renet.send_message(peer, channel, data.to_vec());
    true
}

/// Queue a client's message. False if it is not connected, or has no room for it.
pub fn send_from(renet: &mut RenetClient, channel: u8, data: &[u8]) -> bool {
    let needed = bytes_to_check(channel, data.len(), |spec| spec.client_to_host_bytes);
    if !renet.is_connected() || !renet.can_send_message(channel, needed) {
        return false;
    }
    renet.send_message(channel, data.to_vec());
    true
}

/// Whether a peer being let go has read everything, or has had its time.
pub fn is_flushed(renet: &RenetServer, peer: u64, deadline: Option<Duration>, now: Duration) -> bool {
    let read = |spec: &ChannelSpec| {
        renet.channel_available_memory(peer, spec.id) == spec.host_to_client_bytes
    };
    deadline.is_some_and(|deadline| {
        now >= deadline
            || (renet.is_connected(peer) && CHANNELS.iter().filter(|spec| spec.reliable).all(read))
    })
}

pub type Outgoing<Address> = Vec<(Address, Vec<u8>)>;

/// A host's side of a transport, or a client's.
pub trait Side<Address>: Send {
    fn mail(&mut self) -> &mut Mail;
    fn outgoing(&mut self) -> &mut Outgoing<Address>;
    fn on_datagram(&mut self, source: Address, datagram: &mut [u8]);
    fn tick(&mut self, dt: Duration);
    fn send(&mut self, peer: u64, channel: u8, data: &[u8]) -> bool;
    fn disconnect(&mut self, peer: u64, flush: bool);
    fn shutdown(&mut self);
    fn stats(&self, peer: u64) -> Option<LinkStats>;

    /// Admit a peer by its id, where a host keeps a list.
    fn allow(&mut self, _id: u64) {}

    /// Stop admitting `id`, and drop it if connected.
    fn revoke(&mut self, _id: u64) {}

    /// Hand raw bytes to the layer under `renet`, where a test can.
    #[cfg(feature = "test-hooks")]
    fn inject_payload(&mut self, _payload: &[u8]) -> bool {
        false
    }
}

/// Either side of either transport, for the socket thread and Python.
///
/// Once it has failed it is inert: it says so once, and does nothing more.
pub struct Core<Address>(Box<dyn Side<Address>>);

impl<Address> Core<Address> {
    pub fn new(side: impl Side<Address> + 'static) -> Self {
        Self(Box::new(side))
    }

    /// Ask something of the side, unless it has failed.
    ///
    /// A panic that gets this far cannot be pinned on one peer, so the core
    /// stops, says so, and never raises into the frame loop.
    fn ask<T>(&mut self, ask: impl FnOnce(&mut dyn Side<Address>) -> T) -> Option<T> {
        if self.is_fatal() {
            return None;
        }
        let answer = catch_unwind(AssertUnwindSafe(|| ask(&mut *self.0)));
        if answer.is_err() {
            self.fatal("the network core failed internally");
        }
        answer.ok()
    }

    pub fn on_datagram(&mut self, source: Address, datagram: &mut [u8]) {
        self.ask(|side| side.on_datagram(source, datagram));
    }

    pub fn tick(&mut self, dt: Duration) {
        self.ask(|side| side.tick(dt));
    }

    pub fn fatal(&mut self, reason: &str) {
        let mail = self.0.mail();
        if !mail.fatal {
            mail.fatal = true;
            mail.counters.panics += 1;
            mail.push(Event::Fatal { reason: reason.to_string() });
        }
    }

    fn is_fatal(&mut self) -> bool {
        self.0.mail().fatal
    }

    pub fn send(&mut self, peer: u64, channel: u8, data: &[u8]) -> bool {
        self.ask(|side| side.send(peer, channel, data)).unwrap_or(false)
    }

    pub fn disconnect(&mut self, peer: u64, flush: bool) {
        self.ask(|side| side.disconnect(peer, flush));
    }

    pub fn shutdown(&mut self) {
        self.ask(|side| side.shutdown());
    }

    pub fn allow(&mut self, id: u64) {
        self.ask(|side| side.allow(id));
    }

    pub fn revoke(&mut self, id: u64) {
        self.ask(|side| side.revoke(id));
    }

    pub fn take_outgoing(&mut self) -> Outgoing<Address> {
        std::mem::take(self.0.outgoing())
    }

    pub fn take_events(&mut self) -> Vec<Event> {
        let mail = self.0.mail();
        mail.inbox.clear();
        mail.events.drain(..).collect()
    }

    pub fn counters(&mut self) -> Counters {
        self.0.mail().counters
    }

    pub fn stats(&self, peer: u64) -> Option<LinkStats> {
        self.0.stats(peer)
    }

    #[cfg(feature = "test-hooks")]
    pub fn inject_payload(&mut self, payload: &[u8]) -> bool {
        self.0.inject_payload(payload)
    }
}

/// A panic elsewhere must not stop the rest of the network working.
pub fn lock<Address>(core: &Mutex<Core<Address>>) -> MutexGuard<'_, Core<Address>> {
    core.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A side whose every part fails.
    struct Broken(Mail, Outgoing<u8>);

    impl Side<u8> for Broken {
        fn mail(&mut self) -> &mut Mail {
            &mut self.0
        }
        fn outgoing(&mut self) -> &mut Outgoing<u8> {
            &mut self.1
        }
        fn on_datagram(&mut self, _source: u8, _datagram: &mut [u8]) {
            panic!("on_datagram");
        }
        fn tick(&mut self, _dt: Duration) {
            panic!("tick");
        }
        fn send(&mut self, _peer: u64, _channel: u8, _data: &[u8]) -> bool {
            panic!("send");
        }
        fn disconnect(&mut self, _peer: u64, _flush: bool) {
            panic!("disconnect");
        }
        fn shutdown(&mut self) {
            panic!("shutdown");
        }
        fn stats(&self, _peer: u64) -> Option<LinkStats> {
            None
        }
        fn allow(&mut self, _id: u64) {
            panic!("allow");
        }
        fn revoke(&mut self, _id: u64) {
            panic!("revoke");
        }
    }

    #[test]
    fn a_failure_anywhere_is_told_of_once_and_ends_it() {
        let parts: [fn(&mut Core<u8>); 7] = [
            |core| core.on_datagram(1, &mut [0]),
            |core| core.tick(Duration::ZERO),
            |core| assert!(!core.send(1, 0, &[0])),
            |core| core.disconnect(1, false),
            |core| core.shutdown(),
            |core| core.allow(1),
            |core| core.revoke(1),
        ];
        for first in parts {
            let mut core = Core::new(Broken(Mail::shared_by(1), Vec::new()));
            first(&mut core);
            // Inert from then on: nothing else is asked of it.
            parts.iter().for_each(|part| part(&mut core));
            assert!(matches!(core.take_events()[..], [Event::Fatal { .. }]));
            assert_eq!(core.counters().panics, 1);
        }
    }

    #[test]
    fn a_bucket_holds_its_burst_and_no_more() {
        let mut bucket = Bucket::new(10.0, 3.0);
        assert_eq!((0..5).filter(|_| bucket.take()).count(), 3);
        bucket.refill(0.1);
        assert!(bucket.take() && !bucket.take());
        bucket.refill(60.0);
        assert_eq!((0..5).filter(|_| bucket.take()).count(), 3);
    }

    #[test]
    fn one_peer_fills_its_own_share_and_no_other() {
        let mut inbox = Inbox::shared_by(2);
        inbox.add(1, INBOX_LIMIT_BYTES / 2);
        assert!(!inbox.has_room(1) && inbox.has_room(2));
        inbox.clear();
        assert!(inbox.has_room(1));
    }

    #[test]
    fn empty_messages_fill_a_share_too() {
        let mut inbox = Inbox::shared_by(1);
        let most = INBOX_LIMIT_BYTES / MESSAGE_OVERHEAD_BYTES;
        assert_eq!((0..2 * most).take_while(|_| inbox.has_room(1) && { inbox.add(1, 0); true }).count(), most);
    }

    #[test]
    fn a_reliable_message_is_charged_whole_slices_in_half_its_room() {
        let limit = |spec: &ChannelSpec| spec.client_to_host_bytes;
        let half = 16 * KIB / 2;
        assert_eq!(bytes_to_check(CONTROL, 1, limit), SLICE_SIZE + half);
        assert_eq!(bytes_to_check(CONTROL, SLICE_SIZE + 1, limit), 2 * SLICE_SIZE + half);
        assert_eq!(bytes_to_check(SNAPSHOT, 1201, limit), 1201);
    }
}
