"""What a host leaves out of a snapshot, and that no client is the worse for it."""

from __future__ import annotations

import random
import struct
from typing import Any

import pytest

from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.net import (
    Channel,
    Interest,
    LinkConditions,
    Replicated,
    ReplicationClient,
    ReplicationHost,
)
from tests.test_net_replication import (
    DT,
    Game,
    Vitals,
    assert_converged,
    churn,
    make_schema,
    state_of,
)

HEADER_BYTES = 9


class Link:
    """A host and its clients, joined by lists, one frame at a time."""

    def __init__(self, players: int = 1, **options: Any) -> None:
        self.world = EntityManager()
        self.sent: dict[int, list[tuple[int, bytes]]] = {}
        self.host = ReplicationHost(self.world, make_schema(), self._send, **options)
        self.clients: dict[int, ReplicationClient] = {}
        self.tick = 0
        self.lose = False
        self.lose_acks = False
        self.hold_events = False
        self.held: dict[int, list[bytes]] = {}
        self.snapshot_bytes = 0
        for slot in range(1, players + 1):
            self.join(slot)

    def _send(self, peer: int, channel: Channel, data: bytes) -> bool:
        self.sent[peer].append((channel, data))
        return True

    def join(self, slot: int) -> ReplicationClient:
        world = EntityManager()

        def spawn() -> Entity:
            entity = world.create_entity()
            entity.add_component(Transform())
            entity.add_component(Vitals())
            return entity

        self.sent[slot] = []
        client = ReplicationClient(world, make_schema(), {"enemy": spawn})
        self.clients[slot] = client
        self.host.add_peer(slot, slot)
        return client

    def add(self, x: float = 0.0, y: float = 0.0, **options: Any) -> Entity:
        entity = self.world.create_entity()
        entity.add_component(Transform(position=Vector2(x, y)))
        entity.add_component(Vitals())
        entity.add_component(Replicated("enemy", **options))
        return entity

    def frame(self) -> None:
        self.tick += 1
        self.host.step(self.tick)
        self.snapshot_bytes = 0
        for slot, client in self.clients.items():
            messages, self.sent[slot] = self.sent[slot], []
            for channel, data in messages:
                if channel == Channel.SNAPSHOT:
                    self.snapshot_bytes += len(data)
                    if self.lose:
                        continue
                elif self.hold_events:
                    self.held.setdefault(slot, []).append(data)
                    continue
                client.handle_message(channel, data)
            client.update(DT)
            acknowledged = client.take_acks()
            if acknowledged is not None and not self.lose_acks:
                assert self.host.handle_message(slot, Channel.COMMANDS, acknowledged)

    def let_events_through(self) -> None:
        self.hold_events = False
        for slot, messages in self.held.items():
            for data in messages:
                self.clients[slot].handle_message(Channel.EVENTS, data)
        self.held.clear()

    def run(self, frames: int) -> list[int]:
        """Return the snapshot bytes of each frame that had any."""
        sizes = []
        for _ in range(frames):
            self.frame()
            if self.snapshot_bytes:
                sizes.append(self.snapshot_bytes)
        return sizes

    def shown(self, slot: int = 1) -> dict[int, Entity]:
        return self.clients[slot].entities()


def test_a_world_at_rest_costs_a_header_a_snapshot() -> None:
    link = Link()
    entities = [link.add(i) for i in range(200)]
    link.run(12)

    assert set(link.run(30)) == {HEADER_BYTES}

    entities[7].get_component(Vitals).current = 5
    sizes = link.run(9)
    # A section of one record: an id, a mask, and both components.
    assert sizes[0] == HEADER_BYTES + 2 + 4 + 6 + 2
    assert sizes[1:] == [HEADER_BYTES] * 2
    assert [e.get_component(Vitals).current for e in link.shown().values()].count(5)


def test_what_is_not_acknowledged_is_sent_until_it_is() -> None:
    link = Link()
    entity = link.add()
    link.run(12)
    link.lose = True
    entity.get_component(Vitals).current = 5
    assert min(link.run(30)) > HEADER_BYTES

    link.lose, link.lose_acks = False, True
    assert min(link.run(30)) > HEADER_BYTES
    (shown,) = link.shown().values()
    assert shown.get_component(Vitals).current == 5

    link.lose_acks = False
    assert link.run(30)[-5:] == [HEADER_BYTES] * 5


def test_a_client_that_never_answers_is_sent_everything() -> None:
    link = Link()
    link.lose_acks = True
    for i in range(10):
        link.add(i)
    sizes = link.run(30)
    assert len(set(sizes)) == 1
    assert sizes[0] > 10 * 12


def _steps_as_it_starts(link: Link, lost: int = 0) -> list[float]:
    """Rest an entity for a while, move it steadily, and measure each frame."""
    entity = link.add()
    transform = entity.get_component(Transform)
    link.run(90)
    (seen,) = link.shown().values()
    steps = []
    for frame in range(40):
        transform.position += Vector2(2, 0)
        link.lose = frame < lost
        before = seen.get_component(Transform).position.x
        link.frame()
        steps.append(seen.get_component(Transform).position.x - before)
    return steps


@pytest.mark.parametrize("lost", [0, 3])
def test_something_that_starts_to_move_starts_from_where_it_was(lost: int) -> None:
    """Not part of the way there already, as if it had been moving all along."""
    steps = _steps_as_it_starts(Link(), lost)
    assert sum(steps) > 50
    assert max(steps) < 2 * 1.6
    assert min(steps) >= 0


def test_a_motion_is_the_same_as_when_everything_is_sent() -> None:
    whole, delta = Link(), Link()
    whole.lose_acks = True
    seen = []
    for link in (whole, delta):
        rng = random.Random(3)
        entities = [link.add(i * 9.0) for i in range(20)]
        trail = []
        for _ in range(400):
            for entity in entities:
                if rng.random() < 0.05:
                    entity.get_component(Transform).position += Vector2(
                        rng.uniform(-9, 9), rng.uniform(-9, 9)
                    )
            link.frame()
            trail.append(
                [
                    (net_id, tuple(e.get_component(Transform).position))
                    for net_id, e in sorted(link.shown().items())
                ]
            )
        seen.append(trail)
    assert seen[0] == seen[1]


@pytest.mark.parametrize("seed", range(6))
def test_most_of_a_world_at_rest_still_converges_on_a_bad_network(seed: int) -> None:
    conditions = LinkConditions(latency=0.1, jitter=0.05, loss=0.15, reorder=0.2)
    game = Game(seed, conditions=conditions, players=2)
    game.join(15.0)
    rng = random.Random(seed)
    still = [game.spawn(i * 3.0, 900.0) for i in range(60)]
    alive = [game.spawn(i * 3.0) for i in range(10)]

    def some() -> None:
        churn(game, rng, alive)
        if rng.random() < 0.1:
            rng.choice(still).get_component(Vitals).current = rng.randrange(1000)

    game.run(6.0, some)
    game.heal_network()

    for player in game.players:
        assert_converged(game, player)
        assert player.replication.digests_matched > 0


def test_a_change_during_the_tick_of_a_spawn_is_not_lost() -> None:
    """An event sent mid-tick announces the spawn before the tick is over."""
    link = Link()
    link.run(6)
    entity = link.add(1.0)
    link.host._announce(link.tick + 1)
    entity.get_component(Vitals).current = 9
    link.run(30)

    (shown,) = link.shown().values()
    assert shown.get_component(Vitals).current == 9


def test_a_spawn_stamped_ahead_of_its_snapshot_is_brought_up_to_date() -> None:
    link = Link()
    link.run(6)
    entity = link.add(1.0)
    # The next step, which sends a snapshot, is a tick behind the spawn's.
    link.host._announce(link.tick + 2)
    entity.get_component(Vitals).current = 9
    link.run(30)

    (shown,) = link.shown().values()
    assert shown.get_component(Vitals).current == 9
    assert link.clients[1].stale_records == 0


def test_spawns_stamped_ahead_do_not_hold_back_the_rest() -> None:
    """What was sent beside them is acknowledged, and not sent again."""
    link = Link()
    crowd = [link.add(i) for i in range(50)]
    link.run(12)
    sizes = []
    for x in range(12):
        link.add(x)
        link.host._announce(link.tick + 2)
        if x == 0:
            for entity in crowd:
                entity.get_component(Vitals).current = 9
        sizes += link.run(1)

    assert sizes[0] > 50 * 10
    assert max(sizes[1:]) < 100


@pytest.mark.parametrize("gone", ["reach", "owner"])
def test_one_that_went_and_came_back_is_brought_up_to_date(gone: str) -> None:
    """A snapshot of it can overtake the despawn and spawn it depends on."""
    link = Link(interest=Interest(radius=100.0))
    hero = link.add(controller=1)
    enemy = link.add(50.0, owner=1)
    link.run(30)

    def send_away(away: bool) -> None:
        if gone == "reach":
            hero.get_component(Transform).position = Vector2(-900.0 if away else 0, 0)
        else:
            enemy.get_component(Replicated).owner = 2 if away else 1
        link.run(6)

    link.hold_events = True
    send_away(True)
    send_away(False)
    enemy.get_component(Vitals).current = 9
    link.run(12)
    link.let_events_through()
    link.run(30)

    shown = {state_of(e) for e in link.shown().values()}
    assert shown == {state_of(hero), state_of(enemy)}
    assert link.run(9) == [HEADER_BYTES] * 3


@pytest.mark.parametrize(
    "data",
    [
        b"\xe9",
        b"\xe9" + b"\x00" * 9,
        b"\xe9" + b"\x00" * 11,
        struct.pack("<BHQ", 0xE9, 65_535, 2**64 - 1),
        struct.pack("<BHQ", 0xE9, 0, 0),
    ],
)
def test_no_acknowledgement_can_harm_the_host(data: bytes) -> None:
    link = Link()
    link.add()
    link.run(1)
    assert link.host.handle_message(1, Channel.COMMANDS, data)
    assert link.host.handle_message(99, Channel.COMMANDS, data)
    assert link.host.malformed == (len(data) != 11)
    link.run(30)
    assert len(link.shown()) == 1


def test_what_is_the_games_is_left_to_the_game() -> None:
    link = Link()
    assert not link.host.handle_message(1, Channel.COMMANDS, b"")
    assert not link.host.handle_message(1, Channel.COMMANDS, b"\x01")
    assert not link.host.handle_message(1, Channel.EVENTS, b"\xe9" + b"\x00" * 10)


def test_a_host_does_not_wait_for_ever_for_an_answer() -> None:
    link = Link()
    link.lose = True
    link.add()
    link.run(3 * 1100)
    assert len(link.host._peers[1].unacknowledged) == 1024


def test_a_new_owner_sees_it_and_the_old_one_no_longer_does() -> None:
    link = Link(players=2)
    drop = link.add(owner=1)
    link.run(30)
    assert (len(link.shown(1)), len(link.shown(2))) == (1, 0)

    drop.get_component(Replicated).owner = 2
    link.run(30)
    assert (len(link.shown(1)), len(link.shown(2))) == (0, 1)


SECTION = struct.pack("<BB", 0, 1)
RECORD = struct.pack("<HHH", 0, 0b10, 7)


@pytest.mark.parametrize(
    "sections",
    [
        b"\x00",
        SECTION,
        SECTION + RECORD[:3],
        SECTION + RECORD[:-1],
        SECTION + RECORD + b"\x00",
        SECTION + struct.pack("<HHH", 0, 0b100, 7),
        struct.pack("<BB", 0, 2) + RECORD,
        struct.pack("<BB", 255, 255) + RECORD * 254,
    ],
)
def test_a_snapshot_that_cannot_be_read_is_dropped_whole(sections: bytes) -> None:
    link = Link()
    link.add()
    link.run(12)
    client = link.clients[1]
    before = client.latest_records()

    client.handle_message(
        Channel.SNAPSHOT, struct.pack("<BIHH", 0xE1, 1000, 9, 0) + sections
    )

    assert client.malformed == 1
    assert client.latest_records() == before
    assert client.take_acks() is None


def test_random_snapshots_never_raise() -> None:
    link = Link()
    for i in range(5):
        link.add(i)
    link.run(12)
    rng = random.Random(0)
    for _ in range(3000):
        body = bytes(rng.choice([0, 1, 2, 3, rng.randrange(256)]) for _ in range(30))
        head = struct.pack(
            "<BIHH",
            0xE1,
            rng.randrange(2**32),
            rng.randrange(65536),
            rng.randrange(65536),
        )
        link.clients[1].handle_message(
            Channel.SNAPSHOT, head + body[: rng.randrange(31)]
        )
        link.clients[1].update(DT)
    assert link.clients[1].malformed > 1000


# --- Interest --------------------------------------------------------------


def test_only_what_is_near_is_sent_and_it_goes_when_it_is_far() -> None:
    link = Link(interest=Interest(radius=100.0, margin=0.5))
    hero = link.add(controller=1)
    near, far = link.add(90.0), link.add(400.0)
    link.run(30)

    def seen() -> list[float]:
        return sorted(state_of(entity)[0] for entity in link.shown().values())

    assert seen() == [0.0, 90.0]
    hero.get_component(Transform).position = Vector2(-50, 0)
    link.run(30)
    assert seen() == [-50.0, 90.0], "within the margin it stays"
    hero.get_component(Transform).position = Vector2(380, 0)
    link.run(30)
    assert seen() == [380.0, 400.0]

    near.get_component(Vitals).current = 3
    link.run(6)
    assert link.run(9) == [HEADER_BYTES] * 3
    hero.get_component(Transform).position = Vector2(0, 0)
    link.run(30)
    assert seen() == [0.0, 90.0]
    assert 3 in [e.get_component(Vitals).current for e in link.shown().values()]
    link.world.remove_entity(far.id)
    link.run(30)
    assert link.clients[1].unknown_records == 0


def test_some_things_are_heard_of_anywhere() -> None:
    link = Link(interest=Interest(radius=10.0))
    link.add(controller=1)
    link.add(5000.0, everywhere=True)
    placeless = link.world.create_entity()
    placeless.add_component(Vitals(current=4))
    placeless.add_component(Replicated("enemy"))
    link.add(5000.0)
    link.add(1.0, owner=2)
    link.run(30)
    assert len(link.shown()) == 3


def test_a_player_with_no_character_hears_everything_until_it_has_had_one() -> None:
    link = Link(interest=Interest(radius=10.0))
    link.add(5000.0)
    link.run(30)
    assert len(link.shown()) == 1

    hero = link.add(controller=1)
    link.run(30)
    assert [state_of(e)[0] for e in link.shown().values()] == [0.0]

    link.world.remove_entity(hero.id)
    link.add(3.0)
    link.run(30)
    assert [state_of(e)[0] for e in link.shown().values()] == [3.0]


def test_a_game_can_say_where_a_player_listens_from() -> None:
    centres = {1: Vector2(0, 0), 2: Vector2(1000, 0), 3: None}
    link = Link(players=3, interest=Interest(radius=50.0, centre=centres.get))
    link.add(10.0)
    link.add(990.0)
    link.run(30)
    assert [
        sorted(state_of(e)[0] for e in link.shown(slot).values()) for slot in (1, 2, 3)
    ] == [[10.0], [990.0], [10.0, 990.0]]


@pytest.mark.parametrize("seed", range(4))
def test_coming_and_going_converges_on_a_bad_network(seed: int) -> None:
    conditions = LinkConditions(latency=0.08, jitter=0.04, loss=0.1, reorder=0.2)
    game = Game(seed, conditions=conditions, interest=Interest(radius=150.0))
    game.join(15.0)
    (slot,) = [game.session.slot_of(peer) for peer in game.session.players]
    hero = game.world.create_entity()
    hero.add_component(Transform())
    hero.add_component(Vitals())
    hero.add_component(Replicated("enemy", controller=slot))
    rng = random.Random(seed)
    alive = [game.spawn(i * 20.0) for i in range(40)]

    def walk() -> None:
        churn(game, rng, alive)
        hero.get_component(Transform).position += Vector2(1.5, 0)

    game.run(6.0, walk)
    game.heal_network()

    client = game.players[0].replication
    assert client.digests_mismatched == 0
    assert client.digests_matched > 0
    place = hero.get_component(Transform).position
    near = [
        e
        for e in alive
        if e.get_component(Transform).position.get_distance_squared(place) < 150**2
    ]
    shown = [state_of(entity) for entity in client.entities().values()]
    assert len(near) < len(shown) < len(alive)
    assert {state_of(entity) for entity in near} <= set(shown)


@pytest.mark.parametrize(
    ("radius", "margin"), [(0.0, 0.0), (-1.0, 0.0), (float("nan"), 0.0), (1.0, -0.1)]
)
def test_a_reach_that_is_none_is_refused(radius: float, margin: float) -> None:
    with pytest.raises(ValueError, match="interest"):
        Interest(radius, margin)
