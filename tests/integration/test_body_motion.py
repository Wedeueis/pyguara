"""A body's velocity, drag and speed, through the component alone."""

from __future__ import annotations

import math
from collections.abc import Iterator

import pytest

from pyguara.application.bootstrap import create_headless_application
from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.entity import Entity
from pyguara.physics.components import Collider, RigidBody
from pyguara.physics.types import BodyType
from pyguara.scene.base import Scene
from pyguara.scene.manager import SceneManager

DT = 1 / 60


@pytest.fixture
def scene() -> Iterator[Scene]:
    app = create_headless_application()
    made = Scene("room")
    scenes = app.container.get(SceneManager)
    scenes.register(made)
    scenes.switch_to("room")
    made.use_physics(Vector2(0, 0))
    yield made
    app.shutdown()


def _body(scene: Scene, body: RigidBody, x: float = 0, size: float = 10) -> Entity:
    entity = scene.entity_manager.create_entity()
    entity.add_component(Transform(position=Vector2(x, 0)))
    entity.add_component(body)
    entity.add_component(Collider(dimensions=[size, size]))
    return entity


def _run(scene: Scene, ticks: int) -> None:
    for _ in range(ticks):
        scene.scene_manager.fixed_update(DT)


def test_a_velocity_set_before_the_first_tick_is_kept(scene: Scene) -> None:
    body = RigidBody()
    body.velocity = Vector2(60, 0)
    body.angular_velocity = 1.0
    entity = _body(scene, body)
    assert body.velocity == Vector2(60, 0)
    _run(scene, 60)

    place = entity.get_component(Transform)
    assert place.position.x == pytest.approx(60, abs=0.5)
    assert place.rotation == pytest.approx(1.0, abs=0.02)
    body.velocity = Vector2(0, 0)
    assert body.velocity == Vector2(0, 0)


def test_damping_slows_it_as_documented(scene: Scene) -> None:
    body = RigidBody(linear_damping=1.0, angular_damping=1.0)
    body.velocity = Vector2(100, 0)
    body.angular_velocity = 2.0
    _body(scene, body)
    _run(scene, 60)
    assert body.velocity.x == pytest.approx(100 / math.e, rel=0.02)
    assert body.angular_velocity == pytest.approx(2 / math.e, rel=0.02)


def test_damping_can_change_while_it_moves(scene: Scene) -> None:
    body = RigidBody()
    entity = _body(scene, body)
    _run(scene, 1)
    body.linear_damping = 5.0
    scene.entity_manager.notify_component_changed(entity.id, RigidBody)
    body.velocity = Vector2(100, 0)
    _run(scene, 60)
    assert body.velocity.x < 2


@pytest.mark.parametrize(
    ("wall_type", "continuous", "stopped"),
    [
        (BodyType.STATIC, False, True),
        (BodyType.DYNAMIC, True, True),
        (BodyType.DYNAMIC, False, False),
    ],
)
def test_what_a_bullet_passes_through(
    scene: Scene, wall_type: BodyType, continuous: bool, stopped: bool
) -> None:
    wall = scene.entity_manager.create_entity()
    wall.add_component(Transform(position=Vector2(200, 0)))
    wall.add_component(RigidBody(body_type=wall_type, mass=1000))
    wall.add_component(Collider(dimensions=[2, 100]))
    shot = RigidBody(continuous=continuous)
    shot.velocity = Vector2(24000, 0)
    entity = _body(scene, shot, x=50, size=4)
    _run(scene, 5)

    ahead = entity.get_component(Transform).position.x
    assert (ahead < wall.get_component(Transform).position.x) is stopped
