"""What multiplayer must get right when the network or a peer does not.

The harnesses are those of the suites for each layer: a simulated network with
its own clock, so nothing here waits.
"""

from __future__ import annotations

import enum
import secrets
import socket
import struct
import threading
from collections.abc import Iterator
from typing import Any

import pytest

from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.manager import EntityManager
from pyguara.net import (
    Channel,
    ClientSession,
    CommandSchema,
    EnumField,
    LinkConditions,
    PredictionClient,
    PredictionHost,
    Quantised,
    QuantisedVector,
    Replicated,
    ReplicationClient,
    ReplicationHost,
    ReplicationSchema,
    SimulatedNetwork,
    UdpTransport,
    UInt16,
)
from pyguara.net import transport as transport_module
from pyguara.net.session import SessionFailed
from pyguara.net.simulated_steam import SimulatedSteamCloud
from pyguara.net.ticks import from_wire, to_wire
from pyguara.net.transport import (
    HOST_PEER,
    MessageDelivered,
    PeerConnected,
    PeerDisconnected,
    TransportFailed,
)
from tests import test_net_events as events
from tests import test_net_hostile as hostile
from tests import test_net_native_interpolation as interpolation
from tests import test_net_prediction as prediction
from tests import test_net_replication as replication
from tests import test_net_session as session
from tests import test_net_steam_core as steam
from tests import test_net_steam_transport as steam_transport

DT = 1 / 60
WRAP = 1 << 32


# --- Ticks -----------------------------------------------------------------


@pytest.mark.parametrize("near", [0, 5, WRAP - 1, WRAP, WRAP + 3, 7 * WRAP + 9])
@pytest.mark.parametrize("offset", [-120, -1, 0, 1, 120])
def test_a_tick_survives_the_wire_wherever_the_game_is(near: int, offset: int) -> None:
    tick = near + offset
    if tick >= 0:
        assert 0 <= to_wire(tick) < WRAP
        assert from_wire(to_wire(tick), near) == tick


def test_a_tick_is_never_before_the_first() -> None:
    assert from_wire(WRAP - 1, 0) == WRAP - 1
    assert from_wire(WRAP - 1, None) == WRAP - 1


def test_a_world_replicates_across_the_end_of_32_bits() -> None:
    game = interpolation._Game(3)
    game.tick = WRAP - 30
    for _ in range(4):
        game.add()
    for frame in range(120):
        game.move()
        if frame == 60:
            game.host_world.remove_entity(game.alive.pop().id)
        game.frame()

    assert game.client.malformed == 0
    assert game.client._newest_tick is not None
    assert game.client._newest_tick >= WRAP
    assert len(game.client.entities()) == 3


def test_commands_are_taken_across_the_end_of_32_bits() -> None:
    host = prediction.FakeHost()
    move = prediction.Move(1.0, 0.0)
    host.prediction.step(WRAP - 2)
    # Newest first, back from two ticks past the end.
    host.prediction.handle_message(
        77, Channel.COMMANDS, host.commands(1, move, move, move)
    )
    for tick in (WRAP - 1, WRAP, WRAP + 1):
        assert host.prediction.take(1, tick) == move
    assert host.prediction.late_commands == 0


# --- Prediction ------------------------------------------------------------


@pytest.mark.parametrize("known", [True, False], ids=["remembered", "replayed"])
def test_going_back_ticks_takes_the_character_back_too(known: bool) -> None:
    """Rewinding the clock alone leaves it where the forgotten ticks took it."""
    game = prediction.Game(conditions=LinkConditions(latency=0.05))
    game.join()
    right = prediction.Move(0.25, 0.0)
    game.run(1.0, lambda _: right)
    player = game.players[0]
    client = player.prediction
    assert client.tick is not None
    ahead = client.tick
    was = dict(client._states)
    for _ in range(40):
        client.step(right)
    far = player.state()[0]
    if not known:
        client._states.clear()
    epoch = client._epoch

    owner = client._last_state_tick + 1
    client.handle_message(
        Channel.SNAPSHOT,
        struct.pack("<BIBbB", 0xE7, owner, epoch, 60, 4)
        + struct.pack("<4d", *was[owner]),
    )

    assert client.tick < ahead
    assert client.tick_adjustments > 0
    assert player.state()[0] < far - 10
    # Where it was on that tick, not merely further back.
    assert player.state() == pytest.approx(was[client.tick])


def test_a_replay_fills_a_gap_in_the_commands_as_the_host_does() -> None:
    """Told of a gap, the host repeats briefly and then stands still."""
    game = prediction.Game(conditions=LinkConditions())
    game.join()
    game.run(0.5)
    player = game.players[0]
    client = player.prediction
    body = prediction.record(player)
    done: list[Any] = []
    real = client._advance
    client._advance = (  # type: ignore[method-assign]
        lambda body, command, tick: (done.append(command), real(body, command, tick))[1]
    )
    right = prediction.Move(1.0, 0.0)
    start = client._last_state_tick + 1
    client._tick = start + 20
    client._commands = {start - 2: _sent(right), start + 15: _sent(right)}

    client._replay(body, start)

    host = prediction.FakeHost()
    host.prediction._max_repeat = 6
    host.prediction._players[1].stand_in.max_repeat = 6
    host.prediction.step(start - 3)
    host.prediction.handle_message(
        77, Channel.COMMANDS, host.commands(start - 2, right)
    )
    host.prediction.handle_message(
        77, Channel.COMMANDS, host.commands(start + 15, right)
    )
    host.prediction.take(1, start - 2)
    host.prediction.take(1, start - 1)
    assert done == [host.prediction.take(1, tick) for tick in range(start, start + 20)]


def _sent(command: Any) -> Any:
    from pyguara.net.prediction import _Sent

    return _Sent(command, prediction.command_schema().encode(command))


def _command_link(theirs: CommandSchema[Any]) -> tuple[Any, Any, list[Any]]:
    """A prediction host, and a client of a build that packs commands its own way."""
    to_client: list[tuple[int, bytes]] = []
    sent: list[Any] = []
    host = PredictionHost(
        prediction.command_schema(),
        prediction.NEUTRAL,
        lambda _, channel, data: to_client.append((channel, data)) or True,
    )
    client = PredictionClient(
        theirs,
        prediction.NEUTRAL,
        lambda *message: sent.append(message) or True,
        DT,
    )
    host.add_peer(1, 1)
    host.step(1)
    for channel, data in to_client:
        assert client.handle_message(channel, data)
    return host, client, sent


def test_a_client_that_packs_commands_another_way_says_so_and_sends_none() -> None:
    other = CommandSchema(
        prediction.Move, x=Quantised(step=1 / 32), y=Quantised(step=1 / 32)
    )
    _, client, sent = _command_link(other)

    assert client.failed is not None
    assert "packs commands" in client.failed
    client.step(prediction.Move(1.0, 0.0))
    assert sent == []


def test_a_client_of_the_same_build_agrees_on_commands() -> None:
    _, client, _ = _command_link(prediction.command_schema())
    assert client.failed is None


def test_the_command_layout_is_told_until_it_is_accepted() -> None:
    accepts = [False, False, True]
    tried: list[bytes] = []

    def send(peer: int, channel: Channel, data: bytes) -> bool:
        tried.append(data)
        return accepts[len(tried) - 1]

    host = PredictionHost(prediction.command_schema(), prediction.NEUTRAL, send)
    host.add_peer(1, 1)
    for tick in range(1, 6):
        host.step(tick)
    assert len(tried) == 3


# --- Schemas ---------------------------------------------------------------


class Mood(enum.Enum):
    CALM = 1
    ANGRY = 2


class Swapped(enum.Enum):
    ANGRY = 1
    CALM = 2


Swapped.__name__ = "Mood"


def _fingerprint(**fields: Any) -> int:
    schema = ReplicationSchema()
    schema.register(events.Hit if "kind" in fields else replication.Vitals, **fields)
    return schema.fingerprint()


@pytest.mark.parametrize(
    ("one", "other"),
    [
        (Quantised(step=0.5), Quantised(step=0.25)),
        (UInt16(), EnumField(Mood)),
        (EnumField(Mood), EnumField(Swapped)),
    ],
    ids=["step", "kind-of-field", "order-of-an-enum"],
)
def test_a_field_that_means_something_else_changes_the_fingerprint(
    one: Any, other: Any
) -> None:
    assert _fingerprint(current=one) != _fingerprint(current=other)


def test_what_only_changes_the_drawing_does_not_change_the_fingerprint() -> None:
    def schema(snap: float) -> int:
        made = ReplicationSchema()
        made.register(
            Transform, position=QuantisedVector(step=0.25, snap_distance=snap)
        )
        return made.fingerprint()

    assert schema(8.0) == schema(64.0)


# --- Replication -----------------------------------------------------------


class Wire:
    """A replication host and client joined by a list, for exact orders."""

    def __init__(self, **options: Any) -> None:
        self.world = EntityManager()
        self.sent: list[tuple[int, bytes]] = []
        self.host = ReplicationHost(
            self.world,
            replication.make_schema(),
            lambda _, channel, data: self.sent.append((channel, data)) or True,
            **options,
        )
        self.host.add_peer(1, 1)
        self.client_world = EntityManager()
        self.client = ReplicationClient(
            self.client_world, replication.make_schema(), {"enemy": self._spawn}
        )

    def _spawn(self) -> Any:
        entity = self.client_world.create_entity()
        entity.add_component(Transform())
        entity.add_component(replication.Vitals())
        return entity

    def add(self) -> Any:
        entity = self.world.create_entity()
        entity.add_component(Transform())
        entity.add_component(replication.Vitals())
        entity.add_component(Replicated("enemy"))
        return entity

    def deliver(self) -> None:
        messages, self.sent = self.sent, []
        for channel, data in messages:
            self.client.handle_message(channel, data)


def test_things_happen_in_tick_order_however_they_arrived() -> None:
    """One late stamp ahead of an early one held back everything behind it."""
    wire = Wire()
    wire.add()
    wire.host.step(100)
    wire.add()
    wire.host.step(10)
    spawns = [m for m in wire.sent if m[1][0] == wire.sent[0][1][0]]
    wire.deliver()
    ticks = [entry[0] for entry in wire.client._timeline]

    assert ticks == sorted(ticks)
    assert len(spawns) >= 1


def test_a_removal_agrees_with_an_event_of_the_same_tick() -> None:
    """Both belong to the tick being simulated, so neither is seen before it."""
    world = EntityManager()
    sent: list[bytes] = []

    def send(_: int, channel: Channel, data: bytes) -> bool:
        if channel == Channel.EVENTS:
            sent.append(data)
        return True

    host = ReplicationHost(world, events.make_schema(), send, digest_every=0)
    host.add_peer(1, 1)
    entity = world.create_entity()
    entity.add_component(Transform())
    entity.add_component(Replicated("enemy"))
    host.step(10)
    sent.clear()

    world.remove_entity(entity.id)
    host.send_event(events.Restarted(), 11)
    host.step(11)

    assert [struct.unpack_from("<I", data, 1)[0] for data in sent] == [11, 11]


def test_a_client_told_of_more_than_a_world_can_hold_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("pyguara.net.replication._MAX_TIMELINE", 10)
    wire = Wire()
    for _ in range(12):
        wire.add()
    wire.host.step(1)
    wire.deliver()

    assert wire.client.failed is not None
    assert wire.client._timeline == []


def test_a_record_over_the_whole_budget_does_not_hold_back_the_rest() -> None:
    wire = Wire(max_snapshot_bytes=1)
    entities = [wire.add() for _ in range(3)]
    wire.host.step(1)
    for entity in entities:
        entity.get_component(Transform).position = Vector2(8, 8)
    for tick in range(2, 30):
        wire.host.step(tick)
    wire.deliver()

    newest = wire.client.latest_records().values()
    assert len(newest) == 3
    assert len(set(newest)) == 1


def test_a_component_taken_away_stays_as_it_was_until_the_sample_without_it() -> None:
    """Between a sample with it and one without, the older is the truth."""
    game = interpolation._Game(5)
    game.add()
    for _ in range(12):
        game.move()
        game.frame()
    entity = game.alive[0]
    last = {
        kind: interpolation._hexed(entity.get_component(kind))
        for kind in (interpolation.Smooth, interpolation.Stepped)
    }
    game.frame()
    game.frame()
    game.frame()
    for kind in last:
        entity.remove_component(kind)
    for _ in range(30):
        game.frame()
        assert game.compare() == []

    (mirrored,) = game.client_world.get_entities_with(interpolation.Smooth)
    for kind, expected in last.items():
        shown = mirrored.get_component(kind)
        assert shown.position.x == pytest.approx(float.fromhex(expected[0]), abs=0.13)
        assert shown.position.y == pytest.approx(float.fromhex(expected[1]), abs=0.13)


def test_a_snapshot_with_one_bad_record_changes_nothing() -> None:
    wire = Wire()
    wire.add()
    wire.host.step(1)
    wire.deliver()
    wire.host.step(4)
    (message,) = [data for channel, data in wire.sent if channel == Channel.SNAPSHOT]
    newest = wire.client._newest_tick
    kept = wire.client.latest_records()
    wire.client.take_acks()

    wire.client.handle_message(Channel.SNAPSHOT, message + b"\xff\xff")

    assert wire.client.malformed == 1
    assert wire.client.latest_records() == kept
    assert wire.client.take_acks() is None
    assert wire.client._newest_tick == newest


def test_a_second_spawn_of_a_live_entity_is_refused() -> None:
    wire = Wire()
    wire.add()
    wire.host.step(1)
    spawns = [m for m in wire.sent if m[0] == Channel.EVENTS]
    wire.deliver()
    before = dict(wire.client._remotes)

    for channel, data in spawns[1:]:
        wire.client.handle_message(channel, data)

    assert wire.client.malformed == 1
    assert wire.client._remotes == before


def test_a_closed_host_lets_go_of_its_world() -> None:
    wire = Wire()
    entity = wire.add()
    wire.host.step(1)
    wire.sent.clear()

    wire.host.close()
    wire.host.close()
    wire.add()
    wire.world.remove_entity(entity.id)
    wire.host.step(2)

    assert wire.sent == []
    assert wire.host.net_id_of(entity.id) is None


# --- Sessions and transports -----------------------------------------------


class Closable(session.ScriptedTransport):
    def __init__(self) -> None:
        super().__init__()
        self.closed = 0

    def close(self) -> None:
        self.closed += 1


def test_a_host_that_sends_too_many_bytes_before_a_welcome_is_left() -> None:
    transport = Closable()
    client = ClientSession(transport)  # type: ignore[arg-type]
    big = bytes(4 * 1024 * 1024)
    transport.incoming = [MessageDelivered(0, Channel.LEVEL, big) for _ in range(20)]

    heard = client.poll()

    assert [type(event) for event in heard] == [SessionFailed]
    assert transport.closed == 1
    transport.incoming = [MessageDelivered(0, Channel.CONTROL, b"\x01\x02")]
    assert client.poll() == []
    assert not client.joined


@pytest.fixture
def slow_lookup(monkeypatch: pytest.MonkeyPatch) -> Iterator[threading.Event]:
    """Name lookups that wait to be let go, as a dead name server's do."""
    answer = threading.Event()
    real = socket.getaddrinfo
    asked_on: list[threading.Thread] = []

    def look_up(host: str, *args: Any, flags: int = 0, **options: Any) -> Any:
        if flags & socket.AI_NUMERICHOST:
            return real(host, *args, flags=flags, **options)
        asked_on.append(threading.current_thread())
        assert answer.wait(10)
        if host == "nowhere.invalid":
            raise socket.gaierror("no such name")
        return real("127.0.0.1", *args, flags=flags, **options)

    monkeypatch.setattr(transport_module.socket, "getaddrinfo", look_up)
    yield answer
    answer.set()
    assert threading.main_thread() not in asked_on


def test_a_host_name_is_looked_up_without_holding_the_game(
    slow_lookup: threading.Event,
) -> None:
    key = secrets.token_bytes(32)
    host = UdpTransport.host(key, 0, bind_ip="127.0.0.1")
    port = int(host.local_address.rsplit(":", 1)[1])
    client = UdpTransport.client(key, 7, "game.example", port)
    try:
        assert client.poll() == []
        assert not client.send(HOST_PEER, Channel.EVENTS, b"x")
        assert client.stats(HOST_PEER) is None
        slow_lookup.set()
        client._thread.join(10)  # type: ignore[attr-defined]
        heard: list[object] = []
        pause = threading.Event()
        for _ in range(500):
            heard.extend(client.poll())
            if any(isinstance(event, PeerConnected) for event in heard):
                break
            pause.wait(0.01)
        assert [type(event) for event in heard] == [PeerConnected]
    finally:
        client.close()
        host.close()


def test_a_name_that_does_not_exist_ends_the_session_not_the_game(
    slow_lookup: threading.Event,
) -> None:
    slow_lookup.set()
    client = UdpTransport.client(bytes(32), 7, "nowhere.invalid", 7000)
    client._thread.join(10)  # type: ignore[attr-defined]

    (failed,) = client.poll()

    assert isinstance(failed, TransportFailed)
    assert client.poll() == []


# --- The native core, over UDP's format ------------------------------------


def _connected(events: list[Any]) -> list[int]:
    return [e.peer for e in events if isinstance(e, PeerConnected)]


def _gone(events: list[Any]) -> list[int]:
    return [e.peer for e in events if isinstance(e, PeerDisconnected)]


def test_a_flood_in_a_players_name_cannot_make_the_host_check_it_all() -> None:
    """Only what a connected client seals is spared the shared budget."""
    game = hostile.Game()
    response = b"\x13" + bytes(400)
    for _ in range(5000):
        game.network.inject(game.player_address, game.host_address, response)

    assert game.host.counters()["unauth_over_budget"] > 0
    game.assert_player_is_fine()


def test_a_request_to_join_in_a_players_name_does_not_keep_them_alive() -> None:
    """It carries no proof of who sent it, so it is no sign the player is there."""
    game = hostile.Game()
    requests: list[bytes] = []
    game.network.tap = lambda _, __, data: (
        requests.append(data) if data[0] & 0x0F == 0 else None
    )
    game.network.add_client(game.key, game.host_address)
    game.network.advance(DT)
    game.network.tap = None
    assert requests
    address = game.player_address
    game.network.remove(game.player)

    gone: list[int] = []
    for _ in range(60 * 20):
        game.network.inject(address, game.host_address, requests[0])
        game.network.advance(DT)
        gone += _gone(game.host.poll())

    assert game.player_id in gone


def test_one_peer_cannot_fill_the_inbox_of_the_others() -> None:
    """Python has stalled, and one player goes on sending as fast as they can."""
    game = hostile.Game()
    greedy, greedy_id = game.add_player()
    chunk = bytes(30_000)
    for _ in range(60 * 5):
        greedy.send(HOST_PEER, Channel.LEVEL, chunk)
        game.network.advance(DT)

    assert game.player.send(HOST_PEER, Channel.EVENTS, b"heard")
    for _ in range(30):
        game.network.advance(DT)
    heard = [e for e in game.host.poll() if isinstance(e, MessageDelivered)]
    held = sum(len(e.data) for e in heard if e.peer == greedy_id)

    share = 32 * 1024 * 1024 // 64
    assert share <= held + len(chunk)  # Or nothing was put to the test.
    assert held <= share + len(chunk)
    assert [e.data for e in heard if e.peer == game.player_id] == [b"heard"]


def test_raw_bytes_can_only_be_sent_over_a_simulated_network() -> None:
    key = secrets.token_bytes(32)
    client = UdpTransport.client(key, 7, "127.0.0.1", 9)
    try:
        with pytest.raises(RuntimeError, match="socket thread"):
            client.endpoint._inject_payload(b"x")  # type: ignore[attr-defined]
    finally:
        client.close()


def test_last_words_are_heard_before_a_goodbye() -> None:
    game = hostile.Game()
    network = game.network
    held: list[tuple[str, str, bytes]] = []
    network.drop = lambda s, d, data: held.append((s, d, data)) or True
    assert game.player.send(HOST_PEER, Channel.EVENTS, b"thanks")
    network.advance(DT)
    game.player.close()
    network.advance(DT)
    network.drop = None
    for source, destination, data in held:
        if source == game.player_address:
            network.inject(source, destination, data)
    network.advance(DT)

    heard = game.host.poll()

    assert [e.data for e in heard if isinstance(e, MessageDelivered)] == [b"thanks"]
    assert _gone(heard) == [game.player_id]


def test_a_player_who_left_and_came_back_between_ticks_is_connected() -> None:
    """Their old connection's end must not take the new one with it."""
    game = hostile.Game()
    network, address = game.network, game.player_address
    host = game.host.endpoint
    network.tap = lambda source, destination, data: (
        host.receive(source, data) if destination == game.host_address else None
    )
    network.drop = lambda *_: True
    network.remove(game.host)
    game.player.close()
    network.advance(DT)
    network.remove(game.player)

    # The whole handshake, with no tick of the host's between its packets.
    again = network.add_client(game.key, game.host_address, address=address)
    for _ in range(60):
        network.advance(DT)
        for _, data in host.drain_transmit():
            again.endpoint.receive(game.host_address, data)
    network.tap = network.drop = None
    network._endpoints[game.host_address] = game.host
    heard = game.host.poll()
    for _ in range(30):
        network.advance(DT)
        heard += game.host.poll()

    (peer,) = _connected(heard)
    assert _gone(heard) == [game.player_id]
    # A stranger spends the shared budget, which a player's packets do not need.
    assert again.send(HOST_PEER, Channel.EVENTS, b"back")
    got: list[Any] = []
    for _ in range(30):
        for _ in range(500):
            network.inject(hostile.ATTACKER, game.host_address, bytes(1078))
        network.advance(DT)
        got += game.host.poll()
    assert [e.data for e in got if isinstance(e, MessageDelivered)] == [b"back"]
    assert [e.peer for e in got] == [peer]


# --- The native core, over Steam's -----------------------------------------


def test_a_steam_player_can_leave_and_join_within_one_tick() -> None:
    network = SimulatedNetwork(seed=1)
    host, first, _ = steam.steam_pair(network)
    guest, room = str(steam.GUEST_ID), str(steam.HOST_ID)
    network.remove(first)
    again = network.add_steam_client(steam.GUEST_ID, steam.HOST_ID)
    network.inject(guest, room, bytes([steam.BYE]))
    again.endpoint.tick(DT)
    for _, data in again.endpoint.drain_transmit():
        network.inject(guest, room, data)
    heard: list[Any] = []
    for _ in range(10):
        network.advance(DT)
        heard += host.poll()

    assert [type(e) for e in heard] == [PeerDisconnected, PeerConnected]
    assert again.send(HOST_PEER, Channel.EVENTS, b"back")
    for _ in range(10):
        network.advance(DT)
    assert [e.data for e in host.poll() if isinstance(e, MessageDelivered)] == [b"back"]


def test_a_steam_player_whose_game_crashed_can_join_again() -> None:
    """The old connection would have dropped the new one's messages as repeats."""
    network = SimulatedNetwork(seed=1)
    host, first, _ = steam.steam_pair(network)
    for number in range(20):
        assert first.send(HOST_PEER, Channel.EVENTS, bytes([number]))
        network.advance(DT)
    host.poll()
    address = network.address_of(first)
    network.remove(first)
    for _ in range(90):
        network.advance(DT)
    again = network.add_steam_client(int(address), steam.HOST_ID)
    heard: list[Any] = []
    for _ in range(60):
        network.advance(DT)
        heard += host.poll()

    ends = [type(e) for e in heard if not isinstance(e, MessageDelivered)]
    assert ends == [PeerDisconnected, PeerConnected]
    assert again.send(HOST_PEER, Channel.EVENTS, b"back")
    for _ in range(10):
        network.advance(DT)
    assert [e.data for e in host.poll() if isinstance(e, MessageDelivered)] == [b"back"]


def test_a_late_hello_does_not_end_a_connection() -> None:
    network = SimulatedNetwork(seed=1)
    hellos: list[bytes] = []
    network.tap = lambda _, __, data: (
        hellos.append(data) if data[:1] == bytes([steam.HELLO]) else None
    )
    host, _, _ = steam.steam_pair(network)
    heard: list[Any] = []
    for _ in range(300):
        network.inject(str(steam.GUEST_ID), str(steam.HOST_ID), hellos[0])
        network.advance(DT)
        heard += host.poll()
    assert _gone(heard) == []


def test_someone_removed_from_the_lobby_loses_their_steam_session() -> None:
    """Told first, and then closed, or Steam would keep carrying what they send."""
    cloud, clock, host, guest = steam_transport.hosted_game()
    assert isinstance(cloud, SimulatedSteamCloud)
    api = cloud.players[steam_transport.HOST]
    assert steam_transport.GUEST in api._accepted

    assert host.session is not None
    transport: Any = host.session._transport
    transport.revoke(steam_transport.GUEST)
    steam_transport.run(clock, host, guest, seconds=0.5)

    assert steam_transport.GUEST not in api._accepted
    assert guest.session is not None
    assert not guest.session.joined


def test_a_wall_of_positions_is_still_read_in_full() -> None:
    """Reading everything before keeping any changes nothing for a good message."""
    game = replication.Game(3)
    game.join()
    for index in range(100):
        game.spawn(index * 3.0, 5.0)
    game.run(1.0)
    replication.assert_converged(game, game.players[0])
    assert game.players[0].replication.malformed == 0
