//! The Steam core's Python face: `NativeNetEndpoint`'s, keyed by Steam ID.
//!
//! Sans-IO only. Datagrams arrive through `receive` and leave through
//! `drain_transmit`, with each source and destination a Steam ID written in
//! decimal -- so `SimulatedNetwork`, which speaks in address strings, drives it
//! unchanged. Steam's own send and receive are the binding's job (5b).

use std::sync::{Mutex, MutexGuard};

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyList};

use super::link::{Core, lock};
use super::steam_core::{SteamClientCore, SteamHostCore};
use super::{
    check_channel, check_clients, check_user_data, counters_dict, event_tuples, parse_step, stats_dict,
};

fn parse_id(id: &str) -> PyResult<u64> {
    id.parse().map_err(|_| PyValueError::new_err(format!("not a Steam ID: {id:?}")))
}

/// One Steam endpoint, a host or a client.
#[pyclass]
pub struct NativeSteamEndpoint {
    core: Mutex<Core<u64>>,
}

impl NativeSteamEndpoint {
    fn core(&self) -> MutexGuard<'_, Core<u64>> {
        lock(&self.core)
    }
}

#[pymethods]
impl NativeSteamEndpoint {
    /// Create a host. Closed, it admits only the Steam IDs `allow` names;
    /// `open` admits anyone, for development.
    #[staticmethod]
    #[pyo3(signature = (max_clients, send_bytes_per_tick, open = false))]
    fn host(max_clients: usize, send_bytes_per_tick: u64, open: bool) -> PyResult<Self> {
        check_clients(max_clients)?;
        let core = SteamHostCore::new(max_clients, send_bytes_per_tick, open);
        Ok(Self { core: Mutex::new(Core::new(core)) })
    }

    /// Create a client that will join the host with Steam ID `server`.
    #[staticmethod]
    fn client(server: u64, user_data: &[u8], send_bytes_per_tick: u64) -> PyResult<Self> {
        check_user_data(user_data)?;
        let core = SteamClientCore::new(server, user_data, send_bytes_per_tick);
        Ok(Self { core: Mutex::new(Core::new(core)) })
    }

    /// Admit a Steam ID (a host's; a client ignores it).
    fn allow(&self, steam_id: u64) {
        self.core().allow(steam_id);
    }

    /// Stop admitting a Steam ID, dropping it if connected.
    fn revoke(&self, steam_id: u64) {
        self.core().revoke(steam_id);
    }

    /// Feed one received message, from the Steam ID `source`. Hostile bytes
    /// are fine here.
    fn receive(&self, source: &str, datagram: &[u8]) -> PyResult<()> {
        let source = parse_id(source)?;
        self.core().on_datagram(source, &mut datagram.to_vec());
        Ok(())
    }

    /// Advance the core by `dt` seconds.
    fn tick(&self, dt: f64) -> PyResult<()> {
        self.core().tick(parse_step(dt)?);
        Ok(())
    }

    /// Take the messages waiting to go out, as `(steam_id, bytes)`.
    fn drain_transmit<'p>(&self, py: Python<'p>) -> PyResult<Bound<'p, PyList>> {
        let outgoing = self.core().take_outgoing();
        let items = outgoing.iter().map(|(id, wire)| (id.to_string(), PyBytes::new(py, wire)));
        PyList::new(py, items)
    }

    /// Queue a message; see `NativeNetEndpoint.send`.
    fn send(&self, peer: u64, channel: u8, data: &[u8]) -> PyResult<bool> {
        check_channel(channel)?;
        Ok(self.core().send(peer, channel, data))
    }

    /// Everything that happened since the last poll, as tuples.
    fn poll<'p>(&self, py: Python<'p>) -> PyResult<Bound<'p, PyList>> {
        event_tuples(py, self.core().take_events())
    }

    /// End a peer's connection; see `NativeNetEndpoint.disconnect`.
    #[pyo3(signature = (peer, flush = false))]
    fn disconnect(&self, peer: u64, flush: bool) {
        self.core().disconnect(peer, flush);
    }

    /// Round trip, loss and throughput for a peer, or None if it is gone.
    fn stats<'p>(&self, py: Python<'p>, peer: u64) -> PyResult<Option<Bound<'p, PyDict>>> {
        self.core().stats(peer).map(|stats| stats_dict(py, stats)).transpose()
    }

    /// What the guards have rejected so far.
    fn counters<'p>(&self, py: Python<'p>) -> PyResult<Bound<'p, PyDict>> {
        counters_dict(py, self.core().counters())
    }

    /// Say goodbye to every peer.
    fn close(&self) {
        self.core().shutdown();
    }
}
