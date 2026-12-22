"""A platformer character on slopes, steps and edges, in a real world."""

from __future__ import annotations

import math

import pytest

from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.events.dispatcher import EventDispatcher
from pyguara.kits.platformer_movement.controller import (
    PlatformerController,
    PlatformerInput,
)
from pyguara.kits.platformer_movement.system import PlatformerSystem
from pyguara.physics.backends.rapier_impl import RapierEngine
from pyguara.physics.components import CharacterBody, Collider, RigidBody
from pyguara.physics.physics_system import PhysicsSystem
from pyguara.physics.types import BodyType, ShapeType

DT = 1 / 60


class _World:
    """Ground polygons, and a 16x32 character walking over them."""

    def __init__(self, *solids: list[tuple[float, float]], step_height: int = 2):
        self.entities = EntityManager()
        engine = RapierEngine()
        self.physics = PhysicsSystem(engine, self.entities, EventDispatcher())
        for index, outline in enumerate(solids):
            solid = self.entities.create_entity(f"solid{index}")
            solid.add_component(Transform(position=Vector2(0, 0)))
            solid.add_component(RigidBody(body_type=BodyType.STATIC))
            points = [Vector2(x, y) for x, y in outline]
            solid.add_component(Collider(shape_type=ShapeType.POLYGON, points=points))
        self.physics.update(DT)
        self.system = PlatformerSystem(self.entities, engine)
        self.step_height = step_height

    def character(self, x: float, feet: float) -> Entity:
        hero = self.entities.create_entity("hero")
        hero.add_component(Transform(position=Vector2(x, feet - 16)))
        hero.add_component(CharacterBody())
        hero.add_component(Collider(dimensions=[16, 32]))
        hero.add_component(
            PlatformerController(acceleration=1.0, step_height=self.step_height)
        )
        return hero

    def walk(self, hero: Entity, ticks: int, move: float) -> list[tuple[float, bool]]:
        """Walk, and return the feet's height and whether they are on the ground."""
        controller = hero.get_component(PlatformerController)
        transform = hero.get_component(Transform)
        path = []
        for _ in range(ticks):
            controller.pending_input = PlatformerInput(move=move)
            self.system.update(DT)
            path.append((transform.position.y + 16, controller.is_grounded))
        return path


def _floor(y: float = 200.0) -> list[tuple[float, float]]:
    return [(-400, y), (400, y), (400, y + 40), (-400, y + 40)]


def _ramp(degrees: float, length: float = 100.0) -> list[tuple[float, float]]:
    """A ramp rising to the right from (0, 200)."""
    return [
        (0, 200),
        (length, 200 - length * math.tan(math.radians(degrees))),
        (length, 200),
    ]


@pytest.mark.parametrize("degrees", [15, 30, 45, 60])
def test_it_walks_up_a_slope_and_down_again_on_the_ground(degrees: float) -> None:
    world = _World(_floor(), _ramp(degrees, 200))
    hero = world.character(-40, 200)
    up = world.walk(hero, 50, 1.0)
    x = hero.get_component(Transform).position.x

    assert x == pytest.approx(-40 + 50 * 200 * DT, abs=2)
    surface = 200 - (x + 8) * math.tan(math.radians(degrees))
    assert up[-1][0] == pytest.approx(surface, abs=2.5)

    down = world.walk(hero, 50, -1.0)
    assert all(grounded for _, grounded in up[2:] + down)
    assert down[-1][0] == pytest.approx(200, abs=1)


def test_a_slope_that_is_too_steep_is_a_wall() -> None:
    world = _World(_floor(), _ramp(75))
    hero = world.character(-40, 200)
    world.walk(hero, 60, 1.0)

    assert hero.get_component(Transform).position.x == pytest.approx(-8, abs=2)


def test_it_steps_onto_a_kerb_and_not_onto_a_block() -> None:
    kerb = [(0, 198), (400, 198), (400, 200), (0, 200)]
    world = _World(_floor(), kerb)
    hero = world.character(-40, 200)
    assert world.walk(hero, 60, 1.0)[-1][0] == 198

    block = [(0, 196), (400, 196), (400, 200), (0, 200)]
    world = _World(_floor(), block)
    hero = world.character(-40, 200)
    world.walk(hero, 60, 1.0)
    assert hero.get_component(Transform).position.x == -8


def test_with_no_step_height_a_slope_stops_it() -> None:
    world = _World(_floor(), _ramp(30), step_height=0)
    hero = world.character(-40, 200)
    world.walk(hero, 60, 1.0)

    assert hero.get_component(Transform).position.x < 0


def test_walking_off_a_ledge_falls_from_rest() -> None:
    ledge = [(-400, 200), (0, 200), (0, 240), (-400, 240)]
    world = _World(ledge)
    hero = world.character(-60, 200)
    world.walk(hero, 60, 0.0)
    path = world.walk(hero, 40, 1.0)
    airborne = [feet for feet, grounded in path if not grounded]

    # A quarter of a second of gravity from rest is 28 pixels, not 125.
    assert airborne[15] - 200 < 45


def test_a_jump_leaves_the_slope() -> None:
    world = _World(_floor(), _ramp(30, 200))
    hero = world.character(60, 160)
    world.walk(hero, 30, 0.0)
    controller = hero.get_component(PlatformerController)
    before = hero.get_component(Transform).position.y
    controller.pending_input = PlatformerInput(move=-1.0, jump=True)
    world.system.update(DT)
    path = world.walk(hero, 8, -1.0)

    assert path[-1][0] - 16 < before - 25
