"""The rules of the night, on a table and a few entities, with no window."""

from __future__ import annotations

import math

import numpy as np
import pytest

from examples.boitata.bootstrap import SEED
from examples.boitata.components import Caught, Ember, Kind, Toad
from examples.boitata.scenes import NightScene
from examples.boitata.systems import (
    CROAK_RADIUS,
    GLOW_FRAMES,
    LIFE,
    TONGUE_REACH,
    TORCH_TIME,
    WORLD,
    EmberSystem,
    SerpentSystem,
    ToadSystem,
    TorchSet,
)
from pyguara.application.bootstrap import create_headless_application
from pyguara.columnar import Table, TableView
from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.manager import EntityManager
from pyguara.random.service import RandomService
from pyguara.resources.types import Texture

DT = 1 / 60
CENTRE = WORLD / 2


class _Texture(Texture):
    @property
    def width(self) -> int:
        return 14

    @property
    def height(self) -> int:
        return 14

    @property
    def native_handle(self) -> object:
        return None


class _Night:
    def __init__(self, stones: list[tuple[float, float]] | None = None) -> None:
        self.manager = EntityManager()
        self.table = Table(Ember)
        self.toad = self.manager.create_entity("toad")
        self.toad.add_component(Transform(position=CENTRE))
        self.toad.add_component(Toad())
        frames = [_Texture(str(n)) for n in range(len(Kind) * GLOW_FRAMES)]
        self.torches = TorchSet(TableView(self.table, frames), self.toad, self.manager)
        self.rules = EmberSystem(
            self.table,
            self.toad,
            np.array(stones or [(0.0, 0.0)]),
            self.torches,
        )

    @property
    def state(self) -> Toad:
        return self.toad.get_component(Toad)

    def add(self, x: float, y: float = 0.0, **row: object) -> int:
        """An ember at an offset from the toad."""
        at = CENTRE + Vector2(x, y)
        return int(self.table.spawn(1, position=at, **row)[0])  # type: ignore[arg-type]

    def run(self, ticks: int) -> None:
        for _ in range(ticks):
            self.torches.update(DT)
            self.rules.update(DT)
            self.manager.flush_pending_removals()


def test_a_croak_turns_what_is_near_into_fireflies_that_are_eaten() -> None:
    night = _Night()
    near = night.add(CROAK_RADIUS - 5)
    far = night.add(CROAK_RADIUS + 60)
    night.state.croak = 0.0
    night.run(1)
    kinds = {row_id: night.table.get(row_id).kind for row_id in (near, far)}
    assert kinds == {near: Kind.FIREFLY, far: Kind.DRIFTING}
    night.run(60)
    assert not night.table.alive(near)[0]
    assert (night.state.eaten, night.state.burns) == (1, 0)


def test_an_ember_that_meets_the_toad_burns_it() -> None:
    night = _Night()
    night.add(40.0, velocity=(-90.0, 0.0))
    night.run(30)
    assert len(night.table) == 0
    assert (night.state.eaten, night.state.burns) == (0, 1)


def test_only_a_hunting_ember_turns_to_the_toad() -> None:
    night = _Night()
    night.state.croak = 60.0
    ids = {
        kind: night.add(300.0, kind=kind, velocity=(0.0, 60.0))
        for kind in (Kind.DRIFTING, Kind.HUNTING)
    }
    night.run(20)
    speed = {kind: night.table.get(row_id).velocity.x for kind, row_id in ids.items()}
    assert speed[Kind.DRIFTING] == 0.0
    assert speed[Kind.HUNTING] < -30.0


def test_an_ember_bounces_off_a_stone() -> None:
    night = _Night(stones=[(CENTRE.x + 300.0, CENTRE.y)])
    night.state.croak = 60.0
    row_id = night.add(250.0, velocity=(120.0, 0.0))
    night.run(30)
    ember = night.table.get(row_id)
    assert ember.velocity.x == pytest.approx(-120.0)
    assert ember.position.x < CENTRE.x + 300.0 - 22.0


def test_an_ember_dims_and_goes_out() -> None:
    night = _Night()
    night.state.croak = 60.0
    row_id = night.add(600.0, life=LIFE)
    shown = []
    for _ in range(math.ceil(LIFE / DT) + 2):
        if night.table.alive(row_id)[0]:
            shown.append(int(night.table["frame"][0]))
        night.run(1)
    assert sorted(set(shown)) == [0, 1, 2] and shown == sorted(shown)
    assert len(night.table) == 0


def test_the_tongue_takes_the_nearest_and_gives_it_back() -> None:
    night = _Night()
    night.state.croak = 60.0
    nearest = night.add(60.0)
    night.add(0.0, 90.0)
    night.add(TONGUE_REACH + 50.0)
    night.state.wants_tongue = True
    night.run(1)
    assert not night.table.alive(nearest)[0] and len(night.table) == 2
    (torch,) = night.manager.get_entities_with(Caught, Ember, Transform)
    assert torch.get_component(Ember).kind is Kind.DRIFTING
    night.run(math.ceil(TORCH_TIME / DT) + 2)
    assert not list(night.manager.get_entities_with(Caught))
    assert night.table["velocity"][-1].any(), "it was thrown"


def test_the_serpent_keeps_the_air_full() -> None:
    table = Table(Ember)
    manager = EntityManager()
    body = [manager.create_entity() for _ in range(5)]
    for segment in body:
        segment.add_component(Transform())
    serpent = SerpentSystem(body, table, np.random.default_rng(1), target=500)
    for _ in range(600):
        serpent.update(DT)
    assert len(table) == 500
    assert body[0].get_component(Transform).position != Vector2(0, 0)


def test_the_toad_stays_in_the_world() -> None:
    night = _Night()
    walk = ToadSystem(night.toad, autopilot=False)
    night.state.move = Vector2(1.0, -1.0)
    for _ in range(2000):
        walk.update(DT)
    assert night.toad.get_component(Transform).position == Vector2(WORLD.x - 40, 40)


def test_the_same_night_comes_twice() -> None:
    nights = []
    for _ in range(2):
        app = create_headless_application()
        app.container.register_instance(RandomService, RandomService(root_seed=SEED))
        scene = NightScene(embers=800)
        app.begin(scene)
        for _ in range(120):
            scene.system_manager.update(DT)
            scene.entity_manager.flush_pending_removals()
        nights.append(scene.embers.to_dict())
        app.shutdown()
    assert len(nights[0]["ids"]) > 700
    assert nights[0] == nights[1]
