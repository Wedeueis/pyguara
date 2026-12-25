//! The sans-IO core for Steam: `renet` keyed by Steam ID, with no `renetcode`.
//!
//! Over Steam's networking, Steam does what `renetcode` does over UDP: it
//! authenticates who sent each packet (a Steam ID it has verified), encrypts
//! it, and -- through its relay -- carries it without either side learning the
//! other's address. So this core keeps `renet` for what it does everywhere
//! (channels, acks, slicing, backpressure, link stats) and drops `renetcode`.
//! Datagrams in and out are Steam messages, sent unreliably; I/O is someone
//! else's job (5b's binding, or `SimulatedNetwork` in the tests).
//!
//! **A Steam ID is not trust.** Steam proves who a sender is, not that they
//! were invited. The host admits only IDs it was told to (`allow`, which 5c's
//! lobby drives), or anyone when opened for development; everyone else gets a
//! `REFUSED`, rate-limited, and nothing else.
//!
//! The wire, one tag byte then a body:
//!
//! | tag | who | body |
//! | --- | --- | --- |
//! | `HELLO` | client | the user data, up to 256 bytes: versions, content hash |
//! | `WELCOME` | host | nothing; the answer to every `HELLO` from a peer |
//! | `PAYLOAD` | both | one `renet` packet |
//! | `BYE` | both | why, as UTF-8; sent three times |
//! | `KEEPALIVE` | both | nothing; when quiet for 250 ms |
//! | `REFUSED` | host | why, as UTF-8 |
//!
//! A client's reasons are `renetcode`'s names (`ConnectionDenied`,
//! `ConnectionTimedOut`, `ConnectionRequestTimedOut`, `DisconnectedByServer`),
//! so the session explains a Steam disconnect to a player in the same words.
//!
//! A client repeats `HELLO` every 100 ms until it hears the host, so a lost
//! `WELCOME` costs a resend rather than a deadlock (the trap `core.rs`'s
//! module docs describe for `renetcode`). Either side drops the other after
//! ten seconds of silence, as `renetcode` did.
//!
//! `renet`'s slice panic (`core.rs`) is reachable here exactly as there, by a
//! peer the host admitted; `catch_unwind` still drops that peer and no one else.

use std::collections::{HashMap, HashSet};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::time::Duration;

use renet::{RenetClient, RenetServer, ServerEvent};

use super::link::{
    self, Bucket, DISCONNECT_REPEATS, Event, FLUSH_TIMEOUT, LinkStats, Mail, PEER_DATAGRAM_BURST,
    PEER_DATAGRAMS_PER_SECOND, PEER_DROPS_BEFORE_KICK, SLICE_SIZE, Side, TIMEOUT_SECONDS,
    UNAUTH_DATAGRAM_BURST, UNAUTH_DATAGRAMS_PER_SECOND, connection_config, is_flushed, send_from,
    send_to,
};

pub const HELLO: u8 = 0x01;
pub const WELCOME: u8 = 0x02;
pub const PAYLOAD: u8 = 0x03;
pub const BYE: u8 = 0x04;
pub const KEEPALIVE: u8 = 0x05;
pub const REFUSED: u8 = 0x06;

/// What a client's `HELLO` may carry, as `renetcode`'s token user data did.
pub const USER_DATA_BYTES: usize = 256;
/// A `renet` packet is at most a slice and its header; anything longer is not one.
const MAX_DATAGRAM_BYTES: usize = SLICE_SIZE + 128;
/// A reason is a sentence, not a payload.
const MAX_REASON_BYTES: usize = 200;
const HELLO_INTERVAL: Duration = Duration::from_millis(100);
const KEEPALIVE_INTERVAL: Duration = Duration::from_millis(250);
const TIMEOUT: Duration = Duration::from_secs(TIMEOUT_SECONDS as u64);
/// A connected client is never quiet for this long, so a `HELLO` after it is
/// from a game that was started again, not one that was delayed on the way.
const REJOIN_SILENCE: Duration = Duration::from_secs(1);

type Outgoing = link::Outgoing<u64>;

fn tagged(tag: u8, body: &[u8]) -> Vec<u8> {
    let mut wire = Vec::with_capacity(1 + body.len());
    wire.push(tag);
    wire.extend_from_slice(body);
    wire
}

fn reason_bytes(reason: &str) -> Vec<u8> {
    let mut end = reason.len().min(MAX_REASON_BYTES);
    while !reason.is_char_boundary(end) {
        end -= 1;
    }
    tagged(BYE, &reason.as_bytes()[..end])
}

fn read_reason(body: &[u8]) -> String {
    String::from_utf8_lossy(&body[..body.len().min(MAX_REASON_BYTES)]).into_owned()
}

struct Peer {
    budget: Bucket,
    consecutive_drops: u32,
    last_heard: Duration,
    /// When it last sent what only a connected client sends.
    last_connected: Option<Duration>,
    since_sent: Duration,
    flush_deadline: Option<Duration>,
    kick_reason: Option<String>,
}

/// The listen server's side.
pub struct SteamHostCore {
    renet: RenetServer,
    peers: HashMap<u64, Peer>,
    /// None admits anyone: development only.
    allowed: Option<HashSet<u64>>,
    max_clients: usize,
    strangers: Bucket,
    now: Duration,
    outgoing: Outgoing,
    mail: Mail,
}

impl SteamHostCore {
    pub fn new(max_clients: usize, send_bytes_per_tick: u64, open: bool) -> Self {
        Self {
            renet: RenetServer::new(connection_config(send_bytes_per_tick)),
            peers: HashMap::new(),
            allowed: if open { None } else { Some(HashSet::new()) },
            max_clients,
            strangers: Bucket::new(UNAUTH_DATAGRAMS_PER_SECOND, UNAUTH_DATAGRAM_BURST),
            now: Duration::ZERO,
            outgoing: Vec::new(),
            mail: Mail::shared_by(max_clients),
        }
    }

    fn admits(&self, id: u64) -> bool {
        self.allowed.as_ref().is_none_or(|allowed| allowed.contains(&id))
    }

    fn refuse(&mut self, source: u64, reason: &str) {
        if self.strangers.take() {
            let mut wire = reason_bytes(reason);
            wire[0] = REFUSED;
            self.outgoing.push((source, wire));
        } else {
            self.mail.counters.unauth_over_budget += 1;
        }
    }

    /// Remove a peer that has gone, at once: it may be joining again already.
    fn leave(&mut self, peer: u64) {
        if let Some(state) = self.peers.get_mut(&peer) {
            state.kick_reason.get_or_insert_with(|| "left".to_string());
        }
        // Its last words came before its goodbye.
        self.pump_peer(peer);
        self.renet.remove_connection(peer);
        self.drain_renet_events();
    }

    /// Say goodbye and remove a peer now. Safe after a panic in that peer's
    /// connection, which is discarded rather than used again.
    fn kick(&mut self, peer: u64, reason: &str) {
        if let Some(state) = self.peers.get_mut(&peer) {
            let reason = state.kick_reason.get_or_insert_with(|| reason.to_string()).clone();
            let wire = reason_bytes(&reason);
            for _ in 0..DISCONNECT_REPEATS {
                self.outgoing.push((peer, wire.clone()));
            }
        }
        self.renet.remove_connection(peer);
    }

    fn drain_renet_events(&mut self) {
        while let Some(event) = self.renet.get_event() {
            if let ServerEvent::ClientDisconnected { client_id, reason } = event {
                let Some(state) = self.peers.remove(&client_id) else {
                    continue;
                };
                self.mail.push(Event::Disconnected {
                    peer: client_id,
                    reason: state.kick_reason.unwrap_or_else(|| format!("{reason:?}")),
                });
            }
        }
    }

    fn pump_messages(&mut self) {
        for peer in self.renet.clients_id() {
            self.pump_peer(peer);
        }
    }

    fn pump_peer(&mut self, peer: u64) {
        self.mail.pump(peer, |channel| self.renet.receive_message(peer, channel));
    }

    fn send_packets(&mut self) {
        for peer in self.renet.clients_id() {
            let result = catch_unwind(AssertUnwindSafe(|| -> Result<(), ()> {
                let packets = self.renet.get_packets_to_send(peer).map_err(|_| ())?;
                let state = self.peers.get_mut(&peer).ok_or(())?;
                if !packets.is_empty() {
                    state.since_sent = Duration::ZERO;
                } else if state.since_sent >= KEEPALIVE_INTERVAL {
                    state.since_sent = Duration::ZERO;
                    self.outgoing.push((peer, vec![KEEPALIVE]));
                }
                for packet in packets {
                    self.outgoing.push((peer, tagged(PAYLOAD, &packet)));
                }
                Ok(())
            }));
            if result.is_err() {
                self.mail.counters.panics += 1;
                self.kick(peer, "dropped: its connection failed internally");
            }
        }
    }
}

impl Side<u64> for SteamHostCore {
    fn mail(&mut self) -> &mut Mail {
        &mut self.mail
    }

    fn outgoing(&mut self) -> &mut Outgoing {
        &mut self.outgoing
    }

    fn on_datagram(&mut self, source: u64, datagram: &mut [u8]) {
        let Some((&tag, body)) = datagram.split_first() else {
            self.mail.counters.implausible += 1;
            return;
        };
        if datagram.len() > MAX_DATAGRAM_BYTES {
            self.mail.counters.implausible += 1;
            return;
        }
        if !self.peers.contains_key(&source) {
            if tag != HELLO {
                self.mail.counters.wrong_source += 1;
                return;
            }
            if body.len() > USER_DATA_BYTES {
                self.mail.counters.implausible += 1;
                return;
            }
            if !self.admits(source) {
                self.mail.counters.wrong_source += 1;
                self.refuse(source, "not invited to this room");
                return;
            }
            if self.peers.len() >= self.max_clients {
                self.refuse(source, "ConnectionDenied");
                return;
            }
            self.peers.insert(
                source,
                Peer {
                    budget: Bucket::new(PEER_DATAGRAMS_PER_SECOND, PEER_DATAGRAM_BURST),
                    consecutive_drops: 0,
                    last_heard: self.now,
                    last_connected: None,
                    since_sent: Duration::ZERO,
                    flush_deadline: None,
                    kick_reason: None,
                },
            );
            self.renet.add_connection(source);
            self.mail.push(Event::Connected { peer: source, user_data: body.to_vec() });
            self.outgoing.push((source, vec![WELCOME]));
            return;
        }

        let now = self.now;
        let Some(peer) = self.peers.get_mut(&source) else {
            return;
        };
        if !peer.budget.take() {
            self.mail.counters.peer_over_budget += 1;
            peer.consecutive_drops += 1;
            if peer.consecutive_drops > PEER_DROPS_BEFORE_KICK {
                self.kick(source, "dropped: sending far over the rate limit");
                self.drain_renet_events();
            }
            return;
        }
        peer.consecutive_drops = peer.consecutive_drops.saturating_sub(1);
        peer.last_heard = now;
        if matches!(tag, PAYLOAD | KEEPALIVE) {
            peer.last_connected = Some(now);
        }
        match tag {
            HELLO
                if peer
                    .last_connected
                    .is_some_and(|last| now.saturating_sub(last) >= REJOIN_SILENCE) =>
            {
                // Its old connection's acks and order mean nothing to it.
                self.leave(source);
                self.on_datagram(source, datagram);
            }
            HELLO => self.outgoing.push((source, vec![WELCOME])),
            PAYLOAD => {
                let outcome = catch_unwind(AssertUnwindSafe(|| {
                    let _ = self.renet.process_packet_from(body, source);
                }));
                if outcome.is_err() {
                    self.mail.counters.panics += 1;
                    self.kick(source, "dropped: a packet from this peer broke the protocol");
                    self.drain_renet_events();
                }
            }
            BYE => self.leave(source),
            KEEPALIVE => {}
            _ => self.mail.counters.implausible += 1,
        }
    }

    fn tick(&mut self, dt: Duration) {
        self.now += dt;
        let seconds = dt.as_secs_f64();
        self.strangers.refill(seconds);
        for peer in self.peers.values_mut() {
            peer.budget.refill(seconds);
            peer.since_sent += dt;
        }
        self.renet.update(dt);

        let now = self.now;
        let silent: Vec<u64> = self
            .peers
            .iter()
            .filter(|(_, peer)| now.saturating_sub(peer.last_heard) > TIMEOUT)
            .map(|(id, _)| *id)
            .collect();
        for peer in silent {
            self.kick(peer, "timed out");
        }
        let due: Vec<u64> = self
            .peers
            .iter()
            .filter(|(id, peer)| is_flushed(&self.renet, **id, peer.flush_deadline, self.now))
            .map(|(id, _)| *id)
            .collect();
        for peer in due {
            self.kick(peer, "disconnected by the host");
        }
        for peer in self.renet.disconnections_id() {
            self.kick(peer, "the connection failed");
        }
        self.drain_renet_events();
        self.pump_messages();
        self.send_packets();
    }

    fn send(&mut self, peer: u64, channel: u8, data: &[u8]) -> bool {
        send_to(&mut self.renet, peer, channel, data)
    }

    fn disconnect(&mut self, peer: u64, flush: bool) {
        if flush {
            let deadline = self.now + FLUSH_TIMEOUT;
            if let Some(state) = self.peers.get_mut(&peer) {
                state.flush_deadline = Some(deadline);
            }
        } else {
            self.kick(peer, "disconnected by the host");
            self.drain_renet_events();
        }
    }

    fn shutdown(&mut self) {
        let peers: Vec<u64> = self.peers.keys().copied().collect();
        for peer in peers {
            self.kick(peer, "the host closed");
        }
        self.drain_renet_events();
    }

    fn stats(&self, peer: u64) -> Option<LinkStats> {
        self.renet.network_info(peer).ok().map(LinkStats::from)
    }

    fn allow(&mut self, id: u64) {
        if let Some(allowed) = &mut self.allowed {
            allowed.insert(id);
        }
    }

    /// Stop admitting `id`, and drop it if connected.
    fn revoke(&mut self, id: u64) {
        if let Some(allowed) = &mut self.allowed {
            allowed.remove(&id);
        }
        if self.peers.contains_key(&id) {
            self.kick(id, "removed from the room");
            self.drain_renet_events();
        }
    }
}

#[derive(PartialEq)]
enum ClientState {
    Joining { since_hello: Duration },
    Connected,
    Gone,
}

/// A joining player's side.
pub struct SteamClientCore {
    renet: RenetClient,
    server: u64,
    user_data: Vec<u8>,
    state: ClientState,
    now: Duration,
    last_heard: Duration,
    since_sent: Duration,
    outgoing: Outgoing,
    mail: Mail,
}

impl SteamClientCore {
    pub fn new(server: u64, user_data: &[u8], send_bytes_per_tick: u64) -> Self {
        Self {
            renet: RenetClient::new(connection_config(send_bytes_per_tick)),
            server,
            user_data: user_data.to_vec(),
            state: ClientState::Joining { since_hello: HELLO_INTERVAL },
            now: Duration::ZERO,
            last_heard: Duration::ZERO,
            since_sent: Duration::ZERO,
            outgoing: Vec::new(),
            mail: Mail::shared_by(1),
        }
    }

    fn fail(&mut self, reason: &str, tell_host: bool) {
        if self.state == ClientState::Gone {
            return;
        }
        if tell_host {
            let wire = reason_bytes(reason);
            for _ in 0..DISCONNECT_REPEATS {
                self.outgoing.push((self.server, wire.clone()));
            }
        }
        self.state = ClientState::Gone;
        self.renet.disconnect_due_to_transport();
        self.mail.push(Event::Disconnected { peer: 0, reason: reason.to_string() });
    }

    fn pump_messages(&mut self) {
        self.mail.pump(0, |channel| self.renet.receive_message(channel));
    }
}

impl Side<u64> for SteamClientCore {
    fn mail(&mut self) -> &mut Mail {
        &mut self.mail
    }

    fn outgoing(&mut self) -> &mut Outgoing {
        &mut self.outgoing
    }

    fn on_datagram(&mut self, source: u64, datagram: &mut [u8]) {
        if source != self.server {
            self.mail.counters.wrong_source += 1;
            return;
        }
        let Some((&tag, body)) = datagram.split_first() else {
            self.mail.counters.implausible += 1;
            return;
        };
        if datagram.len() > MAX_DATAGRAM_BYTES || self.state == ClientState::Gone {
            self.mail.counters.implausible += 1;
            return;
        }
        match tag {
            // Until it is welcomed, what else arrives was for this player's last
            // game, which the host may not know has gone.
            PAYLOAD | KEEPALIVE if matches!(self.state, ClientState::Joining { .. }) => {}
            WELCOME | PAYLOAD | KEEPALIVE => {
                self.last_heard = self.now;
                if matches!(self.state, ClientState::Joining { .. }) {
                    self.state = ClientState::Connected;
                    self.renet.set_connected();
                    self.mail.push(Event::Connected { peer: 0, user_data: Vec::new() });
                }
                if tag == PAYLOAD {
                    let outcome = catch_unwind(AssertUnwindSafe(|| self.renet.process_packet(body)));
                    if outcome.is_err() {
                        self.mail.counters.panics += 1;
                        self.fail("the connection failed internally", true);
                    }
                }
            }
            BYE | REFUSED => {
                // Hand out what arrived before the goodbye: a refusal sent on
                // CONTROL has to be readable.
                self.pump_messages();
                let reason = if tag == BYE { "DisconnectedByServer".to_string() } else { read_reason(body) };
                self.fail(&reason, false);
            }
            _ => self.mail.counters.implausible += 1,
        }
    }

    fn tick(&mut self, dt: Duration) {
        self.now += dt;
        self.since_sent += dt;
        self.renet.update(dt);
        match &mut self.state {
            ClientState::Gone => {}
            ClientState::Joining { since_hello } => {
                *since_hello += dt;
                if self.now > TIMEOUT {
                    self.fail("ConnectionRequestTimedOut", false);
                } else if *since_hello >= HELLO_INTERVAL {
                    *since_hello = Duration::ZERO;
                    self.outgoing.push((self.server, tagged(HELLO, &self.user_data)));
                }
            }
            ClientState::Connected => {
                self.pump_messages();
                if self.now.saturating_sub(self.last_heard) > TIMEOUT {
                    self.fail("ConnectionTimedOut", false);
                    return;
                }
                if let Some(reason) = self.renet.disconnect_reason() {
                    self.fail(&format!("{reason:?}"), true);
                    return;
                }
                let packets = self.renet.get_packets_to_send();
                if !packets.is_empty() {
                    self.since_sent = Duration::ZERO;
                } else if self.since_sent >= KEEPALIVE_INTERVAL {
                    self.since_sent = Duration::ZERO;
                    self.outgoing.push((self.server, vec![KEEPALIVE]));
                }
                for packet in packets {
                    self.outgoing.push((self.server, tagged(PAYLOAD, &packet)));
                }
            }
        }
    }

    fn send(&mut self, _peer: u64, channel: u8, data: &[u8]) -> bool {
        self.state == ClientState::Connected && send_from(&mut self.renet, channel, data)
    }

    fn disconnect(&mut self, _peer: u64, _flush: bool) {
        self.shutdown();
    }

    fn shutdown(&mut self) {
        self.fail("left", true);
    }

    fn stats(&self, _peer: u64) -> Option<LinkStats> {
        (self.state == ClientState::Connected).then(|| self.renet.network_info().into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const HOST: u64 = 7;
    const STEP: Duration = Duration::from_millis(50);

    fn carry(from: u64, side: &mut dyn Side<u64>, to: &mut dyn Side<u64>) {
        for (_, mut wire) in std::mem::take(side.outgoing()) {
            to.on_datagram(from, &mut wire);
        }
    }

    fn joined(id: u64) -> (SteamHostCore, SteamClientCore) {
        let mut host = SteamHostCore::new(2, 60_000, false);
        host.allow(id);
        let mut client = SteamClientCore::new(HOST, b"hello", 60_000);
        for _ in 0..4 {
            client.tick(STEP);
            carry(id, &mut client, &mut host);
            host.tick(STEP);
            carry(HOST, &mut host, &mut client);
        }
        (host, client)
    }

    #[test]
    fn a_guest_who_was_invited_joins_and_leaves() {
        let (mut host, mut client) = joined(1);
        assert!(client.state == ClientState::Connected && host.peers.contains_key(&1));
        client.shutdown();
        carry(1, &mut client, &mut host);
        assert!(host.peers.is_empty());
    }

    #[test]
    fn a_stranger_is_told_so_and_gets_no_seat() {
        let mut host = SteamHostCore::new(2, 60_000, false);
        host.on_datagram(5, &mut [HELLO]);
        assert!(host.peers.is_empty());
        assert_eq!(host.outgoing[0].1[0], REFUSED);
        assert_eq!(host.mail.counters.wrong_source, 1);
    }

    #[test]
    fn a_guest_no_longer_welcome_is_dropped() {
        let (mut host, mut client) = joined(1);
        host.revoke(1);
        assert!(host.peers.is_empty());
        carry(HOST, &mut host, &mut client);
        assert!(client.state == ClientState::Gone);
    }

    #[test]
    fn a_long_reason_is_cut_between_letters() {
        let wire = reason_bytes(&"é".repeat(MAX_REASON_BYTES));
        assert_eq!(wire[0], BYE);
        assert_eq!(read_reason(&wire[1..]), "é".repeat(MAX_REASON_BYTES / 2));
    }
}
