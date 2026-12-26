//! The sans-IO network core: datagrams and a time step in, datagrams and
//! messages out. No socket, no thread and no clock, so a test can run two real
//! cores through a seeded fake network.
//!
//! `renetcode` does the handshake, authenticates and encrypts every packet, and
//! detects timeouts. `renet` does acks, channels and slicing. What this file
//! adds is what those two do not promise.
//!
//! **Neither crate is safe to expose as shipped.** Measured against the exact
//! versions `Cargo.toml` pins:
//!
//! - One datagram from anyone, before any authentication, panics `renetcode`:
//!   a sequence length over 8 at `packet.rs:375`, or a body too short for its
//!   MAC at `crypto.rs:10`. `plausible()` rejects both before it is called.
//! - Two slices of one message with different `num_slices` panic `renet` at
//!   `slice_constructor.rs:41`. Only someone holding the invite can reach it,
//!   and `catch_unwind` drops that peer and nobody else.
//! - `renet` alone disconnects a peer on one malformed packet. It only ever
//!   sees what `renetcode` authenticated, so a forged packet cannot do that.
//!
//! **Neither end counts as connected until both know it.** `renetcode` can deadlock
//! a join: if the host's first keepalive is lost, the client ignores payloads while
//! it waits for another, and every payload resets the host's keepalive timer. With
//! a reliable resend every 100 ms against a 250 ms keepalive, the next one never
//! comes, and the host admits a player whose client then times out. So a client
//! sends `CONFIRM` until it hears a payload, and the host neither sends to a peer
//! nor reports it until it has heard one. Any authenticated payload confirms.
//!
//! `catch_unwind` needs `panic = "unwind"`, the release profile's default. If
//! `abort` is ever set, a remote client can kill the host again, which is what
//! `tests/test_net_hostile.py` would catch.
//!
//! **Only authenticated traffic counts against a peer.** A UDP source address
//! is spoofable, so throttling by address before the MAC check would hand any
//! stranger a way to remove a real player. Unauthenticated datagrams share one
//! global budget instead, which can delay a joiner and nothing else. What
//! claims a player's address and is the kind of packet a connected client seals
//! has its MAC checked whatever the rate: it is that player's or it is dropped.

use std::collections::HashMap;
use std::net::SocketAddr;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::time::Duration;

use renet::{RenetClient, RenetServer, ServerEvent};
use renetcode::{
    ClientAuthentication, ConnectToken, NETCODE_KEY_BYTES, NETCODE_MAX_PACKET_BYTES,
    NETCODE_USER_DATA_BYTES, NetcodeClient, NetcodeServer, ServerAuthentication, ServerConfig,
    ServerResult,
};

use super::link::{
    self, Bucket, DISCONNECT_REPEATS, Event, FLUSH_TIMEOUT, LinkStats, Mail, PEER_DATAGRAM_BURST,
    PEER_DATAGRAMS_PER_SECOND, PEER_DROPS_BEFORE_KICK, Side, TIMEOUT_SECONDS,
    UNAUTH_DATAGRAM_BURST, UNAUTH_DATAGRAMS_PER_SECOND, connection_config, is_flushed, send_from,
    send_to,
};

/// Bump on any wire change. Python compares it at session start, which is what
/// turns a stale extension into an error naming `make native`.
pub const PROTOCOL_VERSION: u32 = 3;

/// Fixed for good: a mismatch makes `renetcode` ignore a client in silence, so
/// versions travel in the token's user data, where they can be refused aloud.
const PROTOCOL_ID: u64 = u64::from_le_bytes(*b"PYGUARA1");

/// What both ends agree the token's server address is. Secure mode checks it
/// against the host's public addresses, and a host behind NAT does not know
/// its own. Nothing else reads the value.
const TOKEN_SERVER_ADDRESS: ([u8; 4], u16) = ([127, 0, 0, 1], 1);

/// Netcode time starts at zero on both ends, so no wall clock is ever compared
/// and a guest's wrong clock cannot refuse them. A replayed token still gains
/// nothing: its keys are sealed inside, and one token cannot be used from a
/// second address.
const TOKEN_EXPIRY_SECONDS: u64 = 10 * 365 * 24 * 3600;

const MTU_BYTES: usize = NETCODE_MAX_PACKET_BYTES;
const MAC_BYTES: usize = 16;
const MAX_SEQUENCE_BYTES: u8 = 8;
const MIN_DATAGRAM_BYTES: usize = 2 + MAC_BYTES;

/// Sits outside `renet`'s packet types, so it can never be read as one.
const CONFIRM: [u8; 1] = [0xFF];
const CONFIRM_INTERVAL: Duration = Duration::from_millis(100);

/// Reject what would panic `renetcode` when parsed. See the module docs.
pub fn plausible(datagram: &[u8]) -> bool {
    if datagram.len() < MIN_DATAGRAM_BYTES || datagram.len() > MTU_BYTES {
        return false;
    }
    let sequence_bytes = datagram[0] >> 4;
    sequence_bytes <= MAX_SEQUENCE_BYTES
        && datagram.len() >= 1 + sequence_bytes as usize + MAC_BYTES
}

/// `renetcode`'s packet types, in a datagram's low four bits.
const RESPONSE: u8 = 3;
const KEEPALIVE: u8 = 4;
const DISCONNECT: u8 = 6;

type Outgoing = link::Outgoing<SocketAddr>;

struct Peer {
    addr: SocketAddr,
    budget: Bucket,
    consecutive_drops: u32,
    flush_deadline: Option<Duration>,
    kick_reason: Option<String>,
    /// Held until the client confirms: see the module docs. None once reported.
    unconfirmed_user_data: Option<Vec<u8>>,
}

/// The listen server's side.
pub struct HostCore {
    netcode: NetcodeServer,
    renet: RenetServer,
    peers: HashMap<u64, Peer>,
    addrs: HashMap<SocketAddr, u64>,
    unauth: Bucket,
    now: Duration,
    outgoing: Outgoing,
    mail: Mail,
    /// Whose authenticated payload is being read, for blaming a panic on.
    reading: Option<u64>,
}

impl HostCore {
    pub fn new(key: [u8; NETCODE_KEY_BYTES], max_clients: usize, send_bytes_per_tick: u64) -> Self {
        Self {
            netcode: NetcodeServer::new(ServerConfig {
                current_time: Duration::ZERO,
                max_clients,
                protocol_id: PROTOCOL_ID,
                public_addresses: vec![SocketAddr::from(TOKEN_SERVER_ADDRESS)],
                authentication: ServerAuthentication::Secure { private_key: key },
            }),
            renet: RenetServer::new(connection_config(send_bytes_per_tick)),
            peers: HashMap::new(),
            addrs: HashMap::new(),
            unauth: Bucket::new(UNAUTH_DATAGRAMS_PER_SECOND, UNAUTH_DATAGRAM_BURST),
            now: Duration::ZERO,
            outgoing: Vec::new(),
            mail: Mail::shared_by(max_clients),
            reading: None,
        }
    }

    fn process(&mut self, source: SocketAddr, datagram: &mut [u8]) {
        match self.netcode.process_packet(source, datagram) {
            ServerResult::None => {}
            ServerResult::PacketToSend { addr, payload } => {
                self.outgoing.push((addr, payload.to_vec()));
            }
            ServerResult::Payload { client_id, payload } => {
                let Some(peer) = self.peers.get_mut(&client_id) else {
                    return;
                };
                self.reading = Some(client_id);
                if !peer.budget.take() {
                    self.mail.counters.peer_over_budget += 1;
                    peer.consecutive_drops += 1;
                    if peer.consecutive_drops > PEER_DROPS_BEFORE_KICK {
                        self.kick(client_id, "dropped: sending far over the rate limit");
                    }
                    return;
                }
                peer.consecutive_drops = peer.consecutive_drops.saturating_sub(1);
                if let Some(user_data) = peer.unconfirmed_user_data.take() {
                    self.mail.push(Event::Connected { peer: client_id, user_data });
                }
                if payload != CONFIRM {
                    let _ = self.renet.process_packet_from(payload, client_id);
                }
            }
            ServerResult::ClientConnected { client_id, addr, user_data, payload } => {
                self.outgoing.push((addr, payload.to_vec()));
                // Whoever had this id or address before is reported gone first,
                // or their leaving would take this connection with it.
                self.drain_renet_events();
                self.peers.insert(
                    client_id,
                    Peer {
                        addr,
                        budget: Bucket::new(PEER_DATAGRAMS_PER_SECOND, PEER_DATAGRAM_BURST),
                        consecutive_drops: 0,
                        flush_deadline: None,
                        kick_reason: None,
                        unconfirmed_user_data: Some(user_data.to_vec()),
                    },
                );
                self.addrs.insert(addr, client_id);
                self.renet.add_connection(client_id);
            }
            ServerResult::ClientDisconnected { client_id, addr, payload } => {
                if let Some(payload) = payload {
                    for _ in 0..DISCONNECT_REPEATS {
                        self.outgoing.push((addr, payload.to_vec()));
                    }
                }
                if let Some(peer) = self.peers.get_mut(&client_id) {
                    peer.kick_reason.get_or_insert_with(|| "left".to_string());
                }
                // Their last words came before their goodbye.
                self.pump_peer(client_id);
                self.renet.remove_connection(client_id);
            }
        }
    }

    /// Remove a peer now. Safe after a panic in that peer's connection, because
    /// the whole connection is discarded rather than used again.
    fn kick(&mut self, peer: u64, reason: &str) {
        if let Some(state) = self.peers.get_mut(&peer) {
            state.kick_reason.get_or_insert_with(|| reason.to_string());
        }
        self.end_connection(peer);
    }

    fn end_connection(&mut self, peer: u64) {
        let result = catch_unwind(AssertUnwindSafe(|| {
            match self.netcode.disconnect(peer) {
                ServerResult::ClientDisconnected { addr, payload: Some(payload), .. } => {
                    for _ in 0..DISCONNECT_REPEATS {
                        self.outgoing.push((addr, payload.to_vec()));
                    }
                }
                ServerResult::PacketToSend { addr, payload } => {
                    self.outgoing.push((addr, payload.to_vec()));
                }
                _ => {}
            }
        }));
        if result.is_err() {
            self.mail.counters.panics += 1;
        }
        self.renet.remove_connection(peer);
    }

    fn drain_renet_events(&mut self) {
        while let Some(event) = self.renet.get_event() {
            if let ServerEvent::ClientDisconnected { client_id, reason } = event {
                let state = self.peers.remove(&client_id);
                let kick_reason = state.as_ref().and_then(|peer| peer.kick_reason.clone());
                let was_reported = state
                    .as_ref()
                    .is_some_and(|peer| peer.unconfirmed_user_data.is_none());
                if let Some(state) = state
                    && self.addrs.get(&state.addr) == Some(&client_id)
                {
                    self.addrs.remove(&state.addr);
                }
                if !was_reported {
                    continue;
                }
                self.mail.push(Event::Disconnected {
                    peer: client_id,
                    reason: kick_reason.unwrap_or_else(|| format!("{reason:?}")),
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
                let state = self.peers.get(&peer).ok_or(())?;
                if state.unconfirmed_user_data.is_some() {
                    return Ok(());
                }
                let addr = state.addr;
                let packets = self.renet.get_packets_to_send(peer).map_err(|_| ())?;
                for packet in packets {
                    let (_, wire) = self
                        .netcode
                        .generate_payload_packet(peer, &packet)
                        .map_err(|_| ())?;
                    self.outgoing.push((addr, wire.to_vec()));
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

impl Side<SocketAddr> for HostCore {
    fn mail(&mut self) -> &mut Mail {
        &mut self.mail
    }

    fn outgoing(&mut self) -> &mut Outgoing {
        &mut self.outgoing
    }

    fn on_datagram(&mut self, source: SocketAddr, datagram: &mut [u8]) {
        if !plausible(datagram) {
            self.mail.counters.implausible += 1;
            return;
        }
        let known = self.addrs.contains_key(&source);
        let kind = datagram[0] & 0x0F;
        if known && !(RESPONSE..=DISCONNECT).contains(&kind) {
            // Nothing a connected client sends. A request to join carries no
            // proof of who sent it, and `renetcode` would take it for a sign
            // that the player there is alive.
            self.mail.counters.implausible += 1;
            return;
        }
        // Only what a connected client seals is spared the budget. Its last
        // handshake packet, sent again, is not.
        if !(known && kind >= KEEPALIVE) && !self.unauth.take() {
            self.mail.counters.unauth_over_budget += 1;
            return;
        }
        self.reading = None;
        let outcome = catch_unwind(AssertUnwindSafe(|| self.process(source, datagram)));
        if outcome.is_err() {
            self.mail.counters.panics += 1;
            // By who proved they sent it, never by address: anyone can claim one.
            if let Some(peer) = self.reading.take() {
                self.kick(peer, "dropped: a packet from this peer broke the protocol");
            }
        }
    }

    fn tick(&mut self, dt: Duration) {
        self.now += dt;
        let seconds = dt.as_secs_f64();
        self.unauth.refill(seconds);
        for peer in self.peers.values_mut() {
            peer.budget.refill(seconds);
        }

        self.netcode.update(dt);
        self.renet.update(dt);

        for client_id in self.netcode.clients_id() {
            match self.netcode.update_client(client_id) {
                ServerResult::PacketToSend { addr, payload } => {
                    self.outgoing.push((addr, payload.to_vec()));
                }
                ServerResult::ClientDisconnected { client_id, .. } => {
                    if let Some(peer) = self.peers.get_mut(&client_id) {
                        peer.kick_reason.get_or_insert_with(|| "timed out".to_string());
                    }
                    self.renet.remove_connection(client_id);
                }
                _ => {}
            }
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

        // `renet` ended these itself, and its reason is the useful one.
        for peer in self.renet.disconnections_id() {
            self.end_connection(peer);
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
}

/// A joining player's side.
pub struct ClientCore {
    netcode: NetcodeClient,
    renet: RenetClient,
    server: SocketAddr,
    outgoing: Outgoing,
    mail: Mail,
    announced_connect: bool,
    announced_disconnect: bool,
    heard_payload: bool,
    since_confirm: Duration,
}

impl ClientCore {
    pub fn new(
        key: [u8; NETCODE_KEY_BYTES],
        client_id: u64,
        server: SocketAddr,
        user_data: &[u8; NETCODE_USER_DATA_BYTES],
        send_bytes_per_tick: u64,
    ) -> Result<Self, String> {
        let token = ConnectToken::generate(
            Duration::ZERO,
            PROTOCOL_ID,
            TOKEN_EXPIRY_SECONDS,
            client_id,
            TIMEOUT_SECONDS,
            vec![SocketAddr::from(TOKEN_SERVER_ADDRESS)],
            Some(user_data),
            &key,
        )
        .map_err(|error| error.to_string())?;
        let netcode = NetcodeClient::new(
            Duration::ZERO,
            ClientAuthentication::Secure { connect_token: token },
        )
        .map_err(|error| error.to_string())?;
        Ok(Self {
            netcode,
            renet: RenetClient::new(connection_config(send_bytes_per_tick)),
            server,
            outgoing: Vec::new(),
            mail: Mail::shared_by(1),
            announced_connect: false,
            announced_disconnect: false,
            heard_payload: false,
            since_confirm: CONFIRM_INTERVAL,
        })
    }

    fn fail(&mut self, reason: &str) {
        self.renet.disconnect_due_to_transport();
        if !self.announced_disconnect {
            self.announced_disconnect = true;
            self.mail.push(Event::Disconnected { peer: 0, reason: reason.to_string() });
        }
    }

    fn pump_messages(&mut self) {
        self.mail.pump(0, |channel| self.renet.receive_message(channel));
    }
}

impl Side<SocketAddr> for ClientCore {
    fn mail(&mut self) -> &mut Mail {
        &mut self.mail
    }

    fn outgoing(&mut self) -> &mut Outgoing {
        &mut self.outgoing
    }

    fn on_datagram(&mut self, source: SocketAddr, datagram: &mut [u8]) {
        if source != self.server {
            self.mail.counters.wrong_source += 1;
            return;
        }
        if !plausible(datagram) {
            self.mail.counters.implausible += 1;
            return;
        }
        let outcome = catch_unwind(AssertUnwindSafe(|| {
            if let Some(payload) = self.netcode.process_packet(datagram) {
                self.heard_payload = true;
                self.renet.process_packet(payload);
            }
        }));
        if outcome.is_err() {
            self.mail.counters.panics += 1;
            self.fail("the connection failed internally");
        }
    }

    fn tick(&mut self, dt: Duration) {
        if let Some((wire, _)) = self.netcode.update(dt) {
            self.outgoing.push((self.server, wire.to_vec()));
        }
        self.renet.update(dt);

        if self.netcode.is_connected() {
            self.renet.set_connected();
            if !self.announced_connect {
                self.announced_connect = true;
                self.mail.push(Event::Connected { peer: 0, user_data: Vec::new() });
            }
        }

        // Before noticing a disconnect: `renet` hands out nothing afterwards,
        // and a refused guest has to be able to read why.
        self.pump_messages();

        let netcode_reason = self.netcode.disconnect_reason();
        if netcode_reason.is_some() {
            self.renet.disconnect_due_to_transport();
        }
        if let Some(reason) = self.renet.disconnect_reason() {
            if !self.netcode.is_disconnected()
                && let Ok((_, wire)) = self.netcode.disconnect()
            {
                for _ in 0..DISCONNECT_REPEATS {
                    self.outgoing.push((self.server, wire.to_vec()));
                }
            }
            if !self.announced_disconnect {
                self.announced_disconnect = true;
                let text = match netcode_reason {
                    Some(transport) => format!("{transport:?}"),
                    None => format!("{reason:?}"),
                };
                self.mail.push(Event::Disconnected { peer: 0, reason: text });
            }
            return;
        }

        if self.netcode.is_connected() {
            self.since_confirm += dt;
            if !self.heard_payload && self.since_confirm >= CONFIRM_INTERVAL {
                self.since_confirm = Duration::ZERO;
                if let Ok((_, wire)) = self.netcode.generate_payload_packet(&CONFIRM) {
                    self.outgoing.push((self.server, wire.to_vec()));
                }
            }
            for packet in self.renet.get_packets_to_send() {
                match self.netcode.generate_payload_packet(&packet) {
                    Ok((_, wire)) => self.outgoing.push((self.server, wire.to_vec())),
                    Err(_) => self.renet.disconnect_due_to_transport(),
                }
            }
        }
    }

    fn send(&mut self, _peer: u64, channel: u8, data: &[u8]) -> bool {
        self.netcode.is_connected() && send_from(&mut self.renet, channel, data)
    }

    fn disconnect(&mut self, _peer: u64, _flush: bool) {
        self.shutdown();
    }

    fn shutdown(&mut self) {
        self.renet.disconnect();
        if !self.netcode.is_disconnected()
            && let Ok((_, wire)) = self.netcode.disconnect()
        {
            for _ in 0..DISCONNECT_REPEATS {
                self.outgoing.push((self.server, wire.to_vec()));
            }
        }
    }

    fn stats(&self, _peer: u64) -> Option<LinkStats> {
        Some(self.renet.network_info().into())
    }

    /// Hand raw bytes straight to the encrypted layer, skipping `renet`. Only
    /// tests use this, over a simulated network: it is how the suite proves a hostile invited peer
    /// loses only its own connection.
    #[cfg(feature = "test-hooks")]
    fn inject_payload(&mut self, payload: &[u8]) -> bool {
        match self.netcode.generate_payload_packet(payload) {
            Ok((_, wire)) => {
                self.outgoing.push((self.server, wire.to_vec()));
                true
            }
            Err(_) => false,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::plausible;

    /// The bytes `renetcode` would panic on, or read past, and what it takes.
    #[test]
    fn only_a_datagram_that_can_be_parsed_is_plausible() {
        assert!(!plausible(&[]));
        assert!(!plausible(&[0x14; 17]));
        assert!(plausible(&[0x14; 18]));
        // Nine bytes of sequence, where there are eight at most.
        assert!(!plausible(&[0x94; 200]));
        // Eight, and no room for them and the seal.
        assert!(!plausible(&[0x84; 24]));
        assert!(plausible(&[0x84; 25]));
        assert!(!plausible(&[0x14; 1401]));
    }
}
