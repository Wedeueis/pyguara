"""`Phase` names the points where a scene really runs things."""

from __future__ import annotations

import pytest

from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.di.container import DIContainer
from pyguara.events.dispatcher import EventDispatcher
from pyguara.physics.backends.rapier_impl import RapierEngine
from pyguara.physics.components import Collider, RigidBody
from pyguara.physics.protocols import IPhysicsEngine
from pyguara.physics.types import BodyType
from pyguara.scene.base import Scene
from pyguara.systems.phases import Phase
from tests.test_physics_hardening import DT


class _Room(Scene):
    def on_enter(self) -> None: ...

    def on_exit(self) -> None: ...

    def update(self, dt: float) -> None: ...

    def render(self, world_renderer: object, ui_renderer: object) -> None: ...


class _Spy:
    """Notes a body's height when it runs."""

    def __init__(self, transform: Transform) -> None:
        self.transform = transform
        self.seen: list[float] = []

    def update(self, dt: float) -> None:
        self.seen.append(self.transform.position.y)


@pytest.fixture
def room() -> _Room:
    scene = _Room("room", EventDispatcher())
    scene.container = DIContainer()
    scene.container.register_instance(IPhysicsEngine, RapierEngine())  # type: ignore[type-abstract]
    return scene


def test_logic_runs_before_physics_and_post_after_it(room: _Room) -> None:
    """In the tick itself: a phase put on the wrong side is a tick late."""
    room.use_physics(gravity=Vector2(0, 900))
    falling = room.entity_manager.create_entity()
    transform = falling.add_component(Transform(position=Vector2(0, 0)))
    falling.add_component(RigidBody(body_type=BodyType.DYNAMIC))
    falling.add_component(Collider(dimensions=[10, 10]))
    logic, post = _Spy(transform), _Spy(transform)
    room.system_manager.register(post, priority=Phase.POST)
    room.system_manager.register(logic, priority=Phase.LOGIC)
    room.system_manager.initialize()
    room.system_manager.update(DT)
    assert logic.seen == [0]
    assert post.seen[0] > 0
