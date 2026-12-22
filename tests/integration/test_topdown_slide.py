"""Top-down characters against walls that are not square to them."""

from __future__ import annotations

import math

import pytest

from pyguara.common.components import Transform
from pyguara.common.spatial import SpatialHash
from pyguara.common.types import Vector2
from pyguara.ecs.manager import EntityManager
from pyguara.kits.topdown_movement.body import TopDownBody
from pyguara.kits.topdown_movement.system import TopDownSystem
from pyguara.physics.backends.rapier_impl import RapierEngine
from pyguara.physics.components import Collider
from pyguara.physics.types import BodyType, CollisionLayer, PhysicsMaterial, ShapeType

DT = 1 / 60


class _LoopOnly(RapierEngine):
    """The engine without its batched step."""

    sweep_box = None  # type: ignore[assignment]
    step_bodies = None  # type: ignore[assignment]


def _wall(engine: RapierEngine, degrees: float) -> None:
    """A long wall through the origin, solid on its lower right."""
    along = Vector2(math.cos(math.radians(degrees)), math.sin(math.radians(degrees)))
    into = Vector2(-along.y, along.x)
    corners = [
        along * -900,
        along * 900,
        along * 900 + into * 60,
        along * -900 + into * 60,
    ]
    body = engine.create_body("wall", BodyType.STATIC, Vector2(0, 0))
    engine.add_shape(
        body,
        ShapeType.POLYGON,
        [],
        Vector2(0, 0),
        PhysicsMaterial(),
        CollisionLayer(),
        False,
        points=corners,
    )


def _walk(
    degrees: float, velocity: Vector2, engine_type: type[RapierEngine], ticks: int = 120
) -> list[Vector2]:
    """Walk a 16 px character from beside the wall; its place every tick."""
    engine = engine_type()
    engine.initialize(Vector2(0, 0))
    _wall(engine, degrees)
    entities = EntityManager()
    walker = entities.create_entity("walker")
    into = Vector2(-math.sin(math.radians(degrees)), math.cos(math.radians(degrees)))
    start = into * -16
    place = Transform(position=Vector2(round(start.x), round(start.y)))
    walker.add_component(place)
    walker.add_component(Collider(dimensions=[16, 16]))
    walker.add_component(TopDownBody(velocity=velocity))
    system = TopDownSystem(entities, engine, SpatialHash(64.0))
    places = []
    for _ in range(ticks):
        system.update(DT)
        places.append(place.position)
    return places


@pytest.mark.parametrize("engine_type", [RapierEngine, _LoopOnly])
@pytest.mark.parametrize("speed", [40.0, 180.0])
@pytest.mark.parametrize("degrees", [-30.0, -45.0, -60.0])
def test_it_slides_at_the_speed_along_the_wall(
    engine_type: type[RapierEngine], speed: float, degrees: float
) -> None:
    places = _walk(degrees, Vector2(speed, 0), engine_type)
    # Measured once it touches the wall.
    travel = places[-1] - places[len(places) // 3]
    seconds = (len(places) - 1 - len(places) // 3) * DT
    assert travel.length / seconds == pytest.approx(
        speed * math.cos(math.radians(degrees)), rel=0.3
    )
    assert math.degrees(math.atan2(travel.y, travel.x)) == pytest.approx(degrees, abs=8)


@pytest.mark.parametrize("degrees", [-45.0, -90.0])
def test_a_wall_faced_square_on_stops_it(degrees: float) -> None:
    into = Vector2(-math.sin(math.radians(degrees)), math.cos(math.radians(degrees)))
    places = _walk(degrees, into * 180, RapierEngine)
    assert (places[-1] - places[40]).length <= 2


def test_batched_and_single_steps_agree() -> None:
    for degrees in (-20.0, -45.0, -70.0, -90.0):
        for velocity in (Vector2(97, 13), Vector2(33, 71), Vector2(150, 150)):
            assert _walk(degrees, velocity, RapierEngine) == _walk(
                degrees, velocity, _LoopOnly
            )
