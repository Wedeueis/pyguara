"""Keeping every client's world matching the host's.

The host owns the simulation. Each snapshot it reads the replicated
fields of every tracked entity and sends each client those it has not
acknowledged as they are now, so its world converges after any loss.
Clients draw what they receive, about 100 ms behind, interpolating
toward the newest. Spawns, despawns and game events registered on the
schema travel reliably and are applied on the same delayed timeline.

Replication's reliable messages share `Channel.EVENTS` with the
game's; their first byte is at or above `FIRST_RESERVED_KIND`.
"""

from __future__ import annotations

import heapq
import itertools
import struct
import zlib
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.component import BaseComponent
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.log import get_logger
from pyguara.native import require_extension
from pyguara.net.schema import ComponentSchema, EventLayout, ReplicationSchema
from pyguara.net.ticks import from_wire, to_wire
from pyguara.net.transport import Channel

if TYPE_CHECKING:
    from pyguara.pyguara_core_rs import NativeInterpolator

logger = get_logger(__name__)

FIRST_RESERVED_KIND = 0xE0

_SNAPSHOT = 0xE1
_SPAWN = 0xE2
_DESPAWN = 0xE3
_HELLO = 0xE4
_DIGEST = 0xE5
_EVENT = 0xE6
_ACK = 0xE9

# Kind, tick, the message's own number, which the client acknowledges, and how
# many spawns and despawns that client was sent before it.
_SNAPSHOT_HEADER = struct.Struct("<BIHH")
# Records follow in sections: for how many ticks up to the one before this
# snapshot their entities had stayed still, and how many records.
_SECTION_HEADER = struct.Struct("<BB")
# The newest message received, and a bit for it and each of the 63 before.
_ACK_MESSAGE = struct.Struct("<BHQ")
_SPAWN_HEADER = struct.Struct("<BIHBB")
_DESPAWN_MESSAGE = struct.Struct("<BIH")
_HELLO_MESSAGE = struct.Struct("<BI")
# Kind, tick, events sent, messages in the snapshot, and the hash.
_DIGEST_MESSAGE = struct.Struct("<BIIHI")
_EVENT_HEADER = struct.Struct("<BIB")
_NET_ID = struct.Struct("<H")
_ACK_BITS = 64
_NUMBERS = 1 << 16
_SPAWN_FLAG_CONTROLLED = 1

_MAX_ID = 65535
_MAX_PREFAB_NAME_BYTES = 64
# Keep a message to one datagram: a sliced unreliable message is lost whole if any
# slice is.
_MAX_MESSAGE_BYTES = 1100
_MAX_SECTION = 255
# Messages a peer may still acknowledge. An older one counts as lost.
_MAX_UNACKNOWLEDGED = 1024
_ID_QUARANTINE_TICKS = 30 * 60
_HISTORY = 16
_MAX_OUTBOX = 8192
# Twice as many as there are ids: a world full of spawns and despawns not yet drawn.
_MAX_TIMELINE = 2 * (_MAX_ID + 1)
_SNAP_RENDER_TICKS = 30.0
_CLOCK_CORRECTION_PER_SECOND = 2.0


@dataclass(slots=True)
class Replicated(BaseComponent):
    """Marks an entity for the host to replicate.

    Attributes:
        prefab: The name clients create it from, through their spawners. At most 64
            bytes: one that can't be sent is refused and counted in `unreplicated`.
        owner: The player slot that alone may see it, or None for everyone. Per-player
            drops use this. A change is seen at the next snapshot.
        controller: The player slot whose character this is. Only that client is told,
            and it predicts the entity rather than drawing it from snapshots. Set it
            before the entity's first snapshot: a later change isn't sent.
        everywhere: Send it however far away it is, where the host has an `Interest`.
    """

    prefab: str = ""
    owner: int | None = None
    controller: int | None = None
    everywhere: bool = False


@dataclass(frozen=True, slots=True)
class Interest:
    """How far each player hears of the world, by distance.

    An entity that comes within reach is spawned on that player's client, and one
    that goes out of it is despawned there. One with no `Transform`, one marked
    `Replicated.everywhere`, and the player's own character are always sent.

    Attributes:
        radius: How far away an entity is first sent, in world units.
        margin: How much further it is still sent, as a share of the radius, so
            that one moving along the edge does not come and go.
        centre: Where a player slot is listening from, or None for a slot that
            hears everything. Without this it is the character the slot controls,
            and stays where that last was once it is gone. A slot that has not had
            one yet hears everything.
    """

    radius: float
    margin: float = 0.25
    centre: Callable[[int], Vector2 | None] | None = None

    def __post_init__(self) -> None:
        """Check the distances.

        Raises:
            ValueError: If the radius is not above 0, or the margin is below it.
        """
        if not self.radius > 0:
            raise ValueError("An interest radius must be above 0")
        if not self.margin >= 0:
            raise ValueError("An interest margin must be 0 or more")


@dataclass(slots=True)
class _Tracked:
    net_id: int
    entity: Entity
    replicated: Replicated
    # Held rather than looked up, since this runs per entity per snapshot, and
    # rebuilt when a component of a replicated type is added or removed.
    parts: list[tuple[ComponentSchema, Any]]
    mask: int
    # Its id and mask, and then its state, as a record is sent.
    header: bytes
    wire: bytes = b""
    owner: int | None = None
    announced: bool = False
    # The snapshot its state was new in, and the snapshots it had been the same
    # through before that: from one up to, not including, the other.
    changed: int = 0
    still_from: int = 0
    still_to: int = 0
    # The tick of the last of those.
    still_tick: int = 0


@dataclass(slots=True)
class _Peer:
    peer: int
    slot: int
    outbox: deque[bytes]
    # What it has been told exists, by network id: the last snapshot it is known
    # to have the state of, or -1 while that is only the spawn's.
    known: dict[int, int] = field(default_factory=dict)
    # Messages not acknowledged yet, by number: their snapshot and their ids.
    unacknowledged: dict[int, tuple[int, list[int]]] = field(default_factory=dict)
    next_number: int = 0
    cursor: int = 0
    events_sent: int = 0
    # Spawns and despawns among those.
    changes_sent: int = 0
    # Spawns stamped with a tick no snapshot has reached yet, by network id. A
    # client would take a record from before the spawn for an old one.
    ahead: dict[int, int] = field(default_factory=dict)
    centre: Vector2 | None = None


class ReplicationHost:
    """The host's side: decides what each client hears.

    Attributes:
        dropped_snapshots: Unreliable messages the transport would not accept.
        skipped_records: Records left out of a snapshot by the byte budget. They go
            first in the next one, so nothing starves.
        malformed: Acknowledgements that could not be read, which are dropped.
        unreplicated: Entities marked `Replicated` that can't be: 65536 ids are live, or
            the prefab name can't be sent.
    """

    def __init__(
        self,
        entity_manager: EntityManager,
        schema: ReplicationSchema,
        send: Callable[[int, Channel, bytes], bool],
        snapshot_interval_ticks: int = 3,
        max_snapshot_bytes: int = 16_000,
        digest_every: int = 0,
        on_backlog: Callable[[int], object] | None = None,
        interest: Interest | None = None,
    ) -> None:
        """Start tracking.

        Args:
            entity_manager: The world to replicate.
            schema: What crosses the wire.
            send: Sends a message to a peer, returning False if it was not accepted.
            snapshot_interval_ticks: Fixed ticks per snapshot. 3 is 20 Hz at 60 Hz.
            max_snapshot_bytes: Budget per client per snapshot. At 20 Hz, the default
                is 2.6 Mbit/s for each.
            digest_every: Send a state hash every this many snapshots, so a client can
                check it agrees. 0 is off. For debugging and tests.
            on_backlog: Called with a peer whose reliable backlog has outgrown the
                limit. It can't keep up, and should be removed.
            interest: How far each player hears of the world. None is everything.
        """
        self._manager = entity_manager
        self._schema = schema
        self._record_header = struct.Struct("<H" + schema.mask_format)
        self._send = send
        self._interval = snapshot_interval_ticks
        self._budget = max_snapshot_bytes
        self._digest_every = digest_every
        self._on_backlog = on_backlog
        self._interest = interest
        self._peers: dict[int, _Peer] = {}
        self._tracked: dict[str, _Tracked] = {}
        self._by_id: dict[int, _Tracked] = {}
        self._new: list[_Tracked] = []
        # Told to clients, and gone since: despawns not stamped with a tick yet.
        self._gone: list[_Tracked] = []
        self._stamped = 0
        self._next_id = 0
        self._quarantine: deque[tuple[int, int]] = deque()
        self._free: deque[int] = deque()
        self._tick = 0
        self._last_snapshot_tick: int | None = None
        self._snapshots = 0
        self.dropped_snapshots = 0
        self.skipped_records = 0
        self.unreplicated = 0
        self.malformed = 0

        entity_manager.subscribe_entity_removed(self._on_entity_removed)
        entity_manager.subscribe_component_added(Replicated, self._on_replicated_added)
        entity_manager.subscribe_component_removed(
            Replicated, self._on_replicated_removed
        )
        for component in schema.components:
            entity_manager.subscribe_component_added(
                component.component_type, self._on_part_changed
            )
            entity_manager.subscribe_component_removed(
                component.component_type, self._on_part_changed
            )
        for entity in entity_manager.get_entities_with(Replicated):
            self._track(entity, entity.get_component(Replicated))

    def close(self) -> None:
        """Stop tracking the world and forget every peer.

        For a host that ends before its world does. Closing twice is harmless.
        """
        manager = self._manager
        manager.unsubscribe_entity_removed(self._on_entity_removed)
        manager.unsubscribe_component_added(Replicated, self._on_replicated_added)
        manager.unsubscribe_component_removed(Replicated, self._on_replicated_removed)
        for component in self._schema.components:
            manager.unsubscribe_component_added(
                component.component_type, self._on_part_changed
            )
            manager.unsubscribe_component_removed(
                component.component_type, self._on_part_changed
            )
        self._peers.clear()
        self._tracked.clear()
        self._by_id.clear()
        self._new.clear()
        self._gone.clear()

    @property
    def schema(self) -> ReplicationSchema:
        """What crosses the wire."""
        return self._schema

    @property
    def tracked_count(self) -> int:
        """How many entities are being replicated."""
        return len(self._tracked)

    def saturated(self) -> int:
        """Return how many values have not fit their field, across the schema."""
        return sum(
            component.saturated() for component in self._schema.components
        ) + sum(event.saturated() for event in self._schema.events)

    def net_id_of(self, entity_id: str) -> int | None:
        """Return an entity's network id, or None if it isn't replicated."""
        tracked = self._tracked.get(entity_id)
        return None if tracked is None else tracked.net_id

    def send_event(self, event: Any, tick: int, slot: int | None = None) -> None:
        """Send a game event to clients, reliably and in order with spawns.

        Anything spawned or removed before this call is announced first, so an event
        can name an entity created in the same tick.

        Args:
            event: An event whose type is registered with `register_event`.
            tick: The first tick whose state includes it. A client applies it when
                its delayed view reaches that tick. One before the last thing told
                to clients counts as that thing's, for they apply it in order.
            slot: The one player to tell, or None for everyone.

        Raises:
            ValueError: If its type isn't registered.
        """
        layout = self._schema.event_layout(type(event))
        if layout is None:
            raise ValueError(
                f"{type(event).__name__} isn't registered with register_event"
            )
        self._announce(tick)
        message = _EVENT_HEADER.pack(
            _EVENT, to_wire(self._stamped), layout.index
        ) + layout.encode(event, self.net_id_of)
        for peer in self._peers.values():
            if slot is None or peer.slot == slot:
                self._queue(peer, message, True)

    def add_peer(self, peer: int, slot: int) -> None:
        """Start replicating to a peer, telling it about everything it can see.

        Args:
            peer: The connection.
            slot: Its player slot, which decides what it may see.
        """
        # To those who know them. This peer never hears of what has gone already.
        self._announce_gone(self._tick)
        state = _Peer(peer, slot, deque())
        self._peers[peer] = state
        self._queue(
            state, _HELLO_MESSAGE.pack(_HELLO, self._schema.fingerprint()), False
        )
        self._find_centres(self._tracked.values())
        for tracked in self._tracked.values():
            if tracked.announced and self._wants(state, tracked):
                self._read(tracked)
                self._tell(state, tracked)

    def remove_peer(self, peer: int) -> None:
        """Stop replicating to a peer."""
        self._peers.pop(peer, None)

    def handle_message(self, peer: int, channel: int, data: bytes) -> bool:
        """Take a message from a player. Hostile bytes are dropped, never raised.

        Args:
            peer: Who sent it, from the authenticated connection.
            channel: The channel it came on.
            data: The message.

        Returns:
            True if it was replication's, False if it is for the game.
        """
        if channel != Channel.COMMANDS or not data or data[0] != _ACK:
            return False
        state = self._peers.get(peer)
        if state is None:
            return True
        if len(data) != _ACK_MESSAGE.size:
            self.malformed += 1
            return True
        _, newest, bits = _ACK_MESSAGE.unpack(data)
        known, unacknowledged = state.known, state.unacknowledged
        for back in range(bits.bit_length()):
            if not bits >> back & 1:
                continue
            sent = unacknowledged.pop((newest - back) % _NUMBERS, None)
            if sent is None:
                continue
            snapshot, net_ids = sent
            for net_id in net_ids:
                # Not one that has gone from that player's world since.
                if known.get(net_id, snapshot) < snapshot:
                    known[net_id] = snapshot
        return True

    def step(self, tick: int) -> None:
        """Send what is due. Call once a frame, after the simulation.

        Args:
            tick: The fixed tick the world is at.
        """
        self._tick = tick
        self._release_quarantine()
        self._announce(tick)
        due = (
            self._last_snapshot_tick is None
            or tick - self._last_snapshot_tick >= self._interval
        )
        due = due and bool(self._peers)
        if due:
            self._read_world()
        # Before the snapshot, which has records of what these spawn.
        self._drain_outboxes()
        if due:
            self._send_snapshots(tick)
            self._last_snapshot_tick = tick

    def _wants(self, peer: _Peer, tracked: _Tracked) -> bool:
        """Whether a player should hear of an entity it hasn't been told of."""
        if not self._may_see(peer, tracked):
            return False
        interest = self._interest
        if interest is None or peer.centre is None or _always(peer, tracked):
            return True
        place = _place_of(tracked)
        return place is None or not (
            peer.centre.get_distance_squared(place) > interest.radius**2
        )

    @staticmethod
    def _may_see(peer: _Peer, tracked: _Tracked) -> bool:
        return tracked.owner is None or tracked.owner == peer.slot

    def _find_centres(self, among: Iterable[_Tracked]) -> None:
        """Learn where every player is listening from."""
        interest = self._interest
        if interest is None:
            return
        if interest.centre is not None:
            for peer in self._peers.values():
                peer.centre = interest.centre(peer.slot)
            return
        slots = {peer.slot: peer for peer in self._peers.values()}
        for tracked in among:
            controller = tracked.replicated.controller
            if controller is not None and controller in slots:
                place = _place_of(tracked)
                if place is not None:
                    slots[controller].centre = place

    def _tell(self, peer: _Peer, tracked: _Tracked) -> None:
        """Spawn an entity in a player's world, as it was last read."""
        peer.known[tracked.net_id] = -1
        peer.ahead[tracked.net_id] = self._stamped
        peer.changes_sent += 1
        self._queue(peer, self._spawn_message(tracked, peer, self._stamped), True)

    def _untell(self, peer: _Peer, net_id: int) -> None:
        """Despawn an entity from a player's world."""
        del peer.known[net_id]
        peer.ahead.pop(net_id, None)
        peer.changes_sent += 1
        stamp = to_wire(self._stamped)
        self._queue(peer, _DESPAWN_MESSAGE.pack(_DESPAWN, stamp, net_id), True)

    def _refocus(self) -> None:
        """Tell each player of what came within its reach, and what left it."""
        interest = self._interest
        if interest is None:
            return
        everything = [t for t in self._tracked.values() if t.announced]
        self._find_centres(everything)
        if not everything:
            return
        nowhere = (np.nan, np.nan)
        places = [_place_of(tracked) for tracked in everything]
        # An entity with no place is no distance away, so it is near and never far.
        points = np.array(
            [nowhere if place is None else (place.x, place.y) for place in places]
        )
        net_ids = np.array([tracked.net_id for tracked in everything])
        reach = interest.radius**2
        limit = (interest.radius * (1.0 + interest.margin)) ** 2
        for peer in self._peers.values():
            told = peer.known.keys()
            if peer.centre is None:
                near, far = set(net_ids.tolist()), set[int]()
            else:
                offsets = points - (peer.centre.x, peer.centre.y)
                squared = (offsets * offsets).sum(axis=1)
                near = set(net_ids[~(squared > reach)].tolist())
                far = set(net_ids[squared > limit].tolist())
                near.update(t.net_id for t in everything if _always(peer, t))
            for net_id in sorted(told & (far - near)):
                self._untell(peer, net_id)
            for net_id in sorted(near - told):
                tracked = self._by_id[net_id]
                if self._may_see(peer, tracked):
                    self._tell(peer, tracked)

    def _parts_of(
        self, entity: Entity
    ) -> tuple[list[tuple[ComponentSchema, Any]], int]:
        parts: list[tuple[ComponentSchema, Any]] = []
        mask = 0
        for schema in self._schema.components:
            if entity.has_component(schema.component_type):
                parts.append((schema, entity.get_component(schema.component_type)))
                mask |= 1 << schema.index
        return parts, mask

    def _allocate_id(self) -> int | None:
        if self._free:
            return self._free.popleft()
        if self._next_id <= _MAX_ID:
            self._next_id += 1
            return self._next_id - 1
        return None

    def _release_quarantine(self) -> None:
        while self._quarantine and self._quarantine[0][0] <= self._tick:
            self._free.append(self._quarantine.popleft()[1])

    def _track(self, entity: Entity, replicated: Replicated) -> None:
        if entity.id in self._tracked:
            return
        if not 0 < len(replicated.prefab.encode()) <= _MAX_PREFAB_NAME_BYTES:
            self.unreplicated += 1
            logger.error("Entity %s has an unsendable prefab name", entity.id)
            return
        net_id = self._allocate_id()
        if net_id is None:
            self.unreplicated += 1
            logger.error("Out of network ids: entity %s won't replicate", entity.id)
            return
        parts, mask = self._parts_of(entity)
        header = self._record_header.pack(net_id, mask)
        tracked = _Tracked(net_id, entity, replicated, parts, mask, header)
        self._tracked[entity.id] = tracked
        self._by_id[net_id] = tracked
        self._new.append(tracked)

    def _on_replicated_added(self, entity: Entity, component: Any) -> None:
        self._track(entity, component)

    def _on_part_changed(self, entity: Entity, component: Any) -> None:
        tracked = self._tracked.get(entity.id)
        if tracked is not None:
            tracked.parts, tracked.mask = self._parts_of(entity)
            tracked.header = self._record_header.pack(tracked.net_id, tracked.mask)

    def _on_replicated_removed(self, entity: Entity, component: Any) -> None:
        self._forget(entity)

    def _on_entity_removed(self, entity: Entity) -> None:
        self._forget(entity)

    def _forget(self, entity: Entity) -> None:
        tracked = self._tracked.pop(entity.id, None)
        if tracked is None:
            return
        del self._by_id[tracked.net_id]
        self._quarantine.append((self._tick + _ID_QUARANTINE_TICKS, tracked.net_id))
        if not tracked.announced:
            # Spawned and removed between snapshots: no client ever heard of it.
            self._new.remove(tracked)
            return
        self._gone.append(tracked)

    def _read(self, tracked: _Tracked) -> None:
        """Take an entity's state for the next snapshot, noting if it changed."""
        wire = tracked.header + b"".join(
            [schema.encode(component) for schema, component in tracked.parts]
        )
        if wire == tracked.wire:
            return
        tracked.wire = wire
        snapshot = self._snapshots + 1
        if snapshot - tracked.changed > 1 and self._last_snapshot_tick is not None:
            tracked.still_from, tracked.still_to = tracked.changed, snapshot
            tracked.still_tick = self._last_snapshot_tick
        tracked.changed = snapshot

    def _spawn_message(self, tracked: _Tracked, peer: _Peer, tick: int) -> bytes:
        name = tracked.replicated.prefab.encode()
        flags = (
            _SPAWN_FLAG_CONTROLLED if tracked.replicated.controller == peer.slot else 0
        )
        return (
            _SPAWN_HEADER.pack(_SPAWN, to_wire(tick), tracked.net_id, len(name), flags)
            + name
            + tracked.wire[_NET_ID.size :]
        )

    def _announce(self, tick: int) -> None:
        """Tell clients what came and went, as of a tick, the first with it so.

        Stamps never go backwards: an event may be stamped a tick ahead of the
        step that follows it, and a client applies all of them in tick order.
        """
        self._announce_gone(tick)
        self._announce_new()

    def _announce_gone(self, tick: int) -> None:
        self._stamped = max(self._stamped, tick)
        for tracked in self._gone:
            for peer in self._peers.values():
                if tracked.net_id in peer.known:
                    self._untell(peer, tracked.net_id)
        self._gone.clear()

    def _announce_new(self) -> None:
        if self._new:
            self._find_centres(self._new)
        for tracked in self._new:
            tracked.announced = True
            tracked.owner = tracked.replicated.owner
            self._read(tracked)
            for peer in self._peers.values():
                if self._wants(peer, tracked):
                    self._tell(peer, tracked)
        self._new.clear()

    def _queue(self, peer: _Peer, message: bytes, counted: bool) -> None:
        if counted:
            peer.events_sent += 1
        peer.outbox.append(message)

    def _drain_outboxes(self) -> None:
        for peer in list(self._peers.values()):
            outbox = peer.outbox
            while outbox and self._send(peer.peer, Channel.EVENTS, outbox[0]):
                outbox.popleft()
            if len(outbox) > _MAX_OUTBOX and self._on_backlog is not None:
                self._on_backlog(peer.peer)

    def _read_world(self) -> None:
        """Take every entity's state, and settle who hears of which."""
        for tracked in self._tracked.values():
            self._read(tracked)
            if tracked.owner != tracked.replicated.owner:
                self._change_owner(tracked)
        self._refocus()

    def _send_snapshots(self, tick: int) -> None:
        self._snapshots += 1
        digest_due = (
            self._digest_every > 0 and self._snapshots % self._digest_every == 0
        )
        for peer in self._peers.values():
            messages, whole = self._send_one_snapshot(peer, tick)
            # With records left out, it does not have the state to compare.
            if digest_due and whole:
                self._send_digest(peer, messages, tick)

    def _change_owner(self, tracked: _Tracked) -> None:
        tracked.owner = tracked.replicated.owner
        for peer in self._peers.values():
            told = tracked.net_id in peer.known
            if told and not self._may_see(peer, tracked):
                self._untell(peer, tracked.net_id)
            elif not told and self._wants(peer, tracked):
                self._tell(peer, tracked)

    def _send_one_snapshot(self, peer: _Peer, tick: int) -> tuple[int, bool]:
        """Send what a player isn't known to have.

        Returns:
            How many messages it took, and whether everything went.
        """
        known, by_id = peer.known, self._by_id
        peer.ahead = {i: at for i, at in peer.ahead.items() if at > tick}
        ahead = peer.ahead
        net_ids = list(known)
        start = peer.cursor % len(net_ids) if net_ids else 0
        if start:
            net_ids = net_ids[start:] + net_ids[:start]
        peer.cursor = 0
        whole = not ahead
        empty = _SNAPSHOT_HEADER.size + _SECTION_HEADER.size
        messages = total = 0
        size = empty
        carried: list[int] = []
        # Records that had been still for as long go together, in a section.
        sections: list[bytes] = []
        section: list[bytes] = []
        section_still = 0
        for position, net_id in enumerate(net_ids):
            tracked = by_id[net_id]
            has = known[net_id]
            if tracked.changed <= has or net_id in ahead:
                continue
            wire = tracked.wire
            length = len(wire)
            # The first always goes, or one over the budget by itself would hold
            # back everything after it for good.
            if total and total + length > self._budget:
                self.skipped_records += sum(
                    by_id[left].changed > known[left] and left not in ahead
                    for left in net_ids[position:]
                )
                peer.cursor = (start + position) % len(net_ids)
                whole = False
                break
            total += length
            still = 0
            if tracked.still_from <= has < tracked.still_to:
                still = tick - tracked.still_tick
                if still > _MAX_SECTION:
                    still = 0
            if still != section_still or len(section) == _MAX_SECTION:
                sections.append(_section(section_still, section))
                section, section_still = [], still
                size += _SECTION_HEADER.size
            if size + length > _MAX_MESSAGE_BYTES and carried:
                sections.append(_section(section_still, section))
                self._send_message(peer, sections, carried, tick)
                messages += 1
                carried, sections, section = [], [], []
                size = empty
            section.append(wire)
            carried.append(net_id)
            size += length
        # One with nothing in it keeps the client's clock.
        if carried or not messages:
            sections.append(_section(section_still, section))
            self._send_message(peer, sections, carried, tick)
            messages += 1
        return messages, whole

    def _send_message(
        self, peer: _Peer, sections: list[bytes], net_ids: list[int], tick: int
    ) -> None:
        number = peer.next_number
        peer.next_number = (number + 1) % _NUMBERS
        header = _SNAPSHOT_HEADER.pack(
            _SNAPSHOT, to_wire(tick), number, peer.changes_sent % _NUMBERS
        )
        if not self._send_unreliable(peer, header + b"".join(sections)):
            return
        unacknowledged = peer.unacknowledged
        unacknowledged[number] = (self._snapshots, net_ids)
        if len(unacknowledged) > _MAX_UNACKNOWLEDGED:
            del unacknowledged[next(iter(unacknowledged))]

    def _send_unreliable(self, peer: _Peer, message: bytes) -> bool:
        accepted = self._send(peer.peer, Channel.SNAPSHOT, message)
        if not accepted:
            self.dropped_snapshots += 1
        return accepted

    def _send_digest(self, peer: _Peer, messages: int, tick: int) -> None:
        start = self._record_header.size
        crc = _state_crc(
            (net_id, self._by_id[net_id].wire[start:]) for net_id in peer.known
        )
        self._send_unreliable(
            peer,
            _DIGEST_MESSAGE.pack(
                _DIGEST, to_wire(tick), peer.events_sent, messages % _NUMBERS, crc
            ),
        )


def _section(still: int, records: list[bytes]) -> bytes:
    """Pack records whose entities had been still for as many ticks."""
    if not records:
        return b""
    return _SECTION_HEADER.pack(still, len(records)) + b"".join(records)


def _always(peer: _Peer, tracked: _Tracked) -> bool:
    """Whether a player hears of an entity from any distance."""
    replicated = tracked.replicated
    return replicated.everywhere or replicated.controller == peer.slot


def _place_of(tracked: _Tracked) -> Vector2 | None:
    entity = tracked.entity
    if not entity.has_component(Transform):
        return None
    return entity.get_component(Transform).world_position


def _state_crc(records: Any) -> int:
    crc = 0
    for net_id, record in sorted(records):
        crc = zlib.crc32(_NET_ID.pack(net_id) + record, crc)
    return crc


@dataclass(slots=True)
class _Remote:
    net_id: int
    prefab: str
    handle: int
    entity: Entity | None = None
    gone: bool = False
    controlled: bool = False


@dataclass(slots=True)
class _Arrived:
    layout: EventLayout
    values: tuple[Any, ...]


class ReplicationClient:
    """A client's side: applies what the host sent, on a delayed timeline.

    Spawners are named in advance, so a name from the network can only ever choose
    among them. It is never a path to load.

    Attributes:
        malformed: Messages that could not be read, which are dropped.
        stale_records: Records older than one already seen, which are dropped.
        unknown_records: Records for an entity with no spawn yet, which are dropped.
        digests_matched: State hashes that agreed with the host.
        digests_mismatched: State hashes that did not. Above 0 is a real desync.
        digests_skipped: Hashes that could not be compared, because of loss.
        failed: Why this client has stopped applying anything, or None: the host has
            another schema, or sent more than any world can hold.
    """

    def __init__(
        self,
        entity_manager: EntityManager,
        schema: ReplicationSchema,
        spawners: Mapping[str, Callable[[], Entity]],
        interpolation_ticks: float = 6.0,
        tick_rate: float = 60.0,
        predicted_components: tuple[type, ...] = (),
        on_controlled: Callable[[Entity | None], object] | None = None,
        on_event: Callable[[Any], object] | None = None,
    ) -> None:
        """Start empty.

        Args:
            entity_manager: Where remote entities are created.
            schema: What crosses the wire. Must match the host's.
            spawners: Name to a function creating that entity here.
            interpolation_ticks: How far behind the newest snapshot to draw. 6 is 100
                ms at 60 Hz, which rides out one lost 20 Hz snapshot.
            tick_rate: The host's fixed updates per second.
            predicted_components: What prediction writes on this player's own character,
                which snapshots must leave alone. Its other components still update, so
                health can keep arriving.
            on_controlled: Called with this player's own character when it appears, and
                with None when it goes.
            on_event: Called with each game event the host sends, when the delayed
                view reaches its tick, with entities named by their ids here. Usually
                a dispatcher's `dispatch`. Without it, events are read and dropped.
        """
        self._manager = entity_manager
        self._schema = schema
        self._mask = struct.Struct("<" + schema.mask_format)
        self._spawners = spawners
        self._predicted = predicted_components
        self._on_controlled = on_controlled
        self._on_event = on_event
        self._delay = interpolation_ticks
        self._rate = tick_rate
        self._remotes: dict[int, _Remote] = {}
        self._active: dict[int, _Remote] = {}
        # A heap by tick, then by arrival.
        self._timeline: list[tuple[int, int, _Remote | _Arrived, bool]] = []
        self._arrivals = itertools.count()
        self._newest_tick: int | None = None
        # The newest snapshot message kept, and a bit for each of those before.
        self._newest_number = 0
        self._received = 0
        self._unanswered = False
        # The messages of the newest snapshot that were kept whole.
        self._snapshot_tick: int | None = None
        self._snapshot_messages = 0
        self._render_tick: float | None = None
        self._events_received = 0
        self._changes_received = 0
        # The records are kept, matched to entities and blended natively.
        self._native: NativeInterpolator = require_extension(
            "ReplicationClient"
        ).NativeInterpolator(
            [component.native_spec() for component in schema.components],
            [component.native_writer() for component in schema.components],
            _HISTORY,
        )
        self._handles = itertools.count(1)
        self.malformed = 0
        self.stale_records = 0
        self.unknown_records = 0
        self.digests_matched = 0
        self.digests_mismatched = 0
        self.digests_skipped = 0
        self.failed: str | None = None

    @property
    def render_tick(self) -> float | None:
        """The host tick currently being drawn, or None before anything has arrived."""
        return self._render_tick

    def entities(self) -> dict[int, Entity]:
        """Return the remote entities currently in the world, by network id."""
        return {
            net_id: remote.entity
            for net_id, remote in self._active.items()
            if remote.entity is not None
        }

    def latest_records(self) -> dict[int, bytes]:
        """Return the newest state received per known entity, as sent. For tests."""
        return dict(self._native.records())

    def take_acks(self) -> bytes | None:
        """Return the message that tells the host what arrived, or None if nothing has.

        Send it on `Channel.COMMANDS`, once a frame: a `ClientDriver` does. The host
        repeats what it hasn't heard back about, so without it every snapshot
        carries the whole world.
        """
        if not self._unanswered:
            return None
        self._unanswered = False
        return _ACK_MESSAGE.pack(_ACK, self._newest_number, self._received)

    def handle_message(self, channel: int, data: bytes) -> bool:
        """Take a message from the host. Hostile bytes are dropped, never raised.

        Args:
            channel: The channel it came on.
            data: The message.

        Returns:
            True if it was replication's, False if it is for the game.
        """
        if not data or data[0] < FIRST_RESERVED_KIND:
            return False
        if self.failed is not None:
            return True
        try:
            self._dispatch(channel, data)
        except (struct.error, ValueError, IndexError, UnicodeDecodeError):
            self.malformed += 1
        return True

    def _dispatch(self, channel: int, data: bytes) -> None:
        kind = data[0]
        if channel == Channel.SNAPSHOT:
            if kind == _SNAPSHOT:
                self._on_snapshot(data)
            elif kind == _DIGEST:
                self._on_digest(data)
            else:
                self.malformed += 1
        elif channel == Channel.EVENTS:
            if kind == _SPAWN:
                self._on_spawn(data)
            elif kind == _DESPAWN:
                self._on_despawn(data)
            elif kind == _HELLO:
                self._on_hello(data)
            elif kind == _EVENT:
                self._on_event_message(data)
            else:
                self.malformed += 1
        else:
            self.malformed += 1

    def _on_hello(self, data: bytes) -> None:
        _, theirs = _HELLO_MESSAGE.unpack(data)
        ours = self._schema.fingerprint()
        if theirs != ours:
            self._fail(
                f"The host replicates a different schema: {theirs:08x}, "
                f"ours {ours:08x}."
            )

    def _fail(self, reason: str) -> None:
        self.failed = reason
        self._timeline.clear()
        logger.error(reason)

    def _schedule(self, tick: int, item: _Remote | _Arrived, is_spawn: bool) -> None:
        if len(self._timeline) >= _MAX_TIMELINE:
            self._fail("The host sent more than can be waiting to be shown.")
            return
        heapq.heappush(self._timeline, (tick, next(self._arrivals), item, is_spawn))

    def _see_tick(self, tick: int) -> None:
        if self._newest_tick is None or tick > self._newest_tick:
            self._newest_tick = tick
        if self._render_tick is None:
            self._render_tick = tick - self._delay

    def _on_snapshot(self, data: bytes) -> None:
        _, wire_tick, number, changes = _SNAPSHOT_HEADER.unpack_from(data, 0)
        tick = from_wire(wire_tick, self._newest_tick)
        # All of it is kept or, if any of it is bad, none.
        unknown, stale = self._native.snapshot(data[_SNAPSHOT_HEADER.size :], tick)
        self._see_tick(tick)
        self.unknown_records += unknown
        self.stale_records += stale
        if self._snapshot_tick is None or tick > self._snapshot_tick:
            self._snapshot_tick = tick
            self._snapshot_messages = 0
        missing = (changes - self._changes_received) % _NUMBERS
        if unknown or 0 < missing < _NUMBERS // 2:
            # A spawn or despawn is still on its way, and what is here for an entity
            # goes with it. Unacknowledged, it comes again.
            return
        self._acknowledge(number)
        if tick == self._snapshot_tick:
            self._snapshot_messages += 1

    def _acknowledge(self, number: int) -> None:
        self._unanswered = True
        if not self._received:
            self._newest_number, self._received = number, 1
            return
        ahead = (number - self._newest_number) % _NUMBERS
        if ahead < _NUMBERS // 2:
            shifted = self._received << min(ahead, _ACK_BITS)
            self._received = (shifted | 1) & ((1 << _ACK_BITS) - 1)
            self._newest_number = number
        elif _NUMBERS - ahead < _ACK_BITS:
            self._received |= 1 << (_NUMBERS - ahead)

    def _on_spawn(self, data: bytes) -> None:
        _, wire_tick, net_id, name_length, flags = _SPAWN_HEADER.unpack_from(data, 0)
        if net_id in self._remotes:
            raise ValueError("A spawn names an entity that is already here")
        tick = from_wire(wire_tick, self._newest_tick)
        if flags & ~_SPAWN_FLAG_CONTROLLED:
            raise ValueError("A spawn has unknown flags")
        offset = _SPAWN_HEADER.size
        name = data[offset : offset + name_length]
        if len(name) != name_length:
            raise ValueError("A spawn's name does not fit its message")
        prefab = name.decode("utf-8")
        offset += name_length
        (mask,) = self._mask.unpack_from(data, offset)
        offset += self._mask.size
        handle = next(self._handles)
        self._native.begin(handle, net_id, tick, data[offset:], mask)
        self._events_received += 1
        self._changes_received += 1
        self._see_tick(tick)
        remote = _Remote(
            net_id,
            prefab,
            handle,
            controlled=bool(flags & _SPAWN_FLAG_CONTROLLED),
        )
        self._remotes[net_id] = remote
        self._schedule(tick, remote, True)

    def _on_despawn(self, data: bytes) -> None:
        _, wire_tick, net_id = _DESPAWN_MESSAGE.unpack(data)
        tick = from_wire(wire_tick, self._newest_tick)
        self._events_received += 1
        self._changes_received += 1
        self._see_tick(tick)
        remote = self._remotes.pop(net_id, None)
        if remote is None:
            self.unknown_records += 1
            return
        self._native.end(net_id)
        self._schedule(tick, remote, False)

    def _on_event_message(self, data: bytes) -> None:
        _, wire_tick, index = _EVENT_HEADER.unpack_from(data, 0)
        tick = from_wire(wire_tick, self._newest_tick)
        if index >= len(self._schema.events):
            raise ValueError("No such event")
        layout = self._schema.events[index]
        values = layout.decode(data, _EVENT_HEADER.size)
        self._events_received += 1
        self._see_tick(tick)
        self._schedule(tick, _Arrived(layout, values), False)

    def _on_digest(self, data: bytes) -> None:
        _, wire_tick, events_sent, messages, crc = _DIGEST_MESSAGE.unpack(data)
        tick = from_wire(wire_tick, self._newest_tick)
        comparable = (
            events_sent == self._events_received
            and self._snapshot_tick == tick
            and self._snapshot_messages == messages
        )
        if not comparable:
            self.digests_skipped += 1
            return
        ours = _state_crc(self._native.records())
        if ours == crc:
            self.digests_matched += 1
        else:
            self.digests_mismatched += 1
            logger.error("State differs from the host's at tick %d", tick)

    def update(self, dt: float) -> None:
        """Advance the timeline and write interpolated state. Call once a frame.

        Args:
            dt: Seconds since the last call.
        """
        if self._render_tick is None or self._newest_tick is None:
            return
        self._advance_clock(dt)
        self._run_timeline()
        self._native.interpolate(self._render_tick)

    def _advance_clock(self, dt: float) -> None:
        assert self._render_tick is not None and self._newest_tick is not None
        previous = self._render_tick
        advanced = previous + dt * self._rate
        error = (self._newest_tick - self._delay) - advanced
        if abs(error) > _SNAP_RENDER_TICKS:
            self._render_tick = self._newest_tick - self._delay
            return
        correction = error * min(1.0, dt * _CLOCK_CORRECTION_PER_SECOND)
        # Never backwards: time reversing would replay motion.
        self._render_tick = max(previous, advanced + correction)

    def _run_timeline(self) -> None:
        render = self._render_tick
        assert render is not None
        timeline = self._timeline
        while timeline and timeline[0][0] <= render:
            _, _, item, is_spawn = heapq.heappop(timeline)
            if isinstance(item, _Arrived):
                self._apply_event(item)
            elif is_spawn:
                self._create(item)
            else:
                self._destroy(item)

    def _entity_of(self, net_id: int) -> str | None:
        remote = self._active.get(net_id)
        if remote is None or remote.entity is None:
            return None
        return remote.entity.id

    def _apply_event(self, arrived: _Arrived) -> None:
        if self._on_event is None:
            return
        try:
            event = arrived.layout.build(arrived.values, self._entity_of)
        except Exception:  # noqa: BLE001 - a host's values must not end the frame
            self.malformed += 1
            logger.error(
                "Could not build a %s from the host's values",
                arrived.layout.event_type.__name__,
                exc_info=True,
            )
            return
        self._on_event(event)

    def _create(self, remote: _Remote) -> None:
        if remote.gone:
            return
        spawner = self._spawners.get(remote.prefab)
        if spawner is None:
            self.malformed += 1
            logger.error("No spawner named %r", remote.prefab[:64])
            self._drop(remote)
            return
        try:
            entity = spawner()
        except Exception:  # noqa: BLE001 - a spawner failing must not end the frame
            self.malformed += 1
            logger.error("Spawner %r failed", remote.prefab, exc_info=True)
            self._drop(remote)
            return
        remote.entity = entity
        parts: list[tuple[int, Any]] = [
            (schema.index, entity.get_component(schema.component_type))
            for schema in self._schema.components
            if entity.has_component(schema.component_type)
        ]
        self._active[remote.net_id] = remote
        if remote.controlled and self._on_controlled is not None:
            # Where it starts comes from the spawn. After that, prediction decides.
            self._native.place(remote.handle, parts)
            parts = [part for part in parts if type(part[1]) not in self._predicted]
        self._native.activate(remote.handle, parts)
        if remote.controlled and self._on_controlled is not None:
            self._on_controlled(entity)

    def _drop(self, remote: _Remote) -> None:
        """Forget a remote that will never have an entity."""
        self._remotes.pop(remote.net_id, None)
        self._native.forget(remote.handle)

    def _destroy(self, remote: _Remote) -> None:
        remote.gone = True
        self._native.forget(remote.handle)
        if self._active.get(remote.net_id) is remote:
            del self._active[remote.net_id]
        if remote.entity is not None:
            if remote.controlled and self._on_controlled is not None:
                self._on_controlled(None)
            self._manager.remove_entity(remote.entity.id)
            remote.entity = None
