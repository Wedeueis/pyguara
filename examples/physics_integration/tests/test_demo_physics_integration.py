"""The physics tutorial's bodies, and that what is drawn is what collides."""

from __future__ import annotations

import math

import pytest

from examples.physics_integration.scenes import PhysicsScene
from pyguara.application.bootstrap import create_headless_application
from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.config.manager import ConfigManager
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.components.sprite import Sprite
from pyguara.physics.components import Collider
from pyguara.scene.manager import SceneManager


@pytest.fixture
def scene():
    app = create_headless_application()
    app.container.get(ConfigManager).config.physics.gravity_y = 900.0
    manager = app.container.get(SceneManager)
    scene = PhysicsScene(app.container.get(EventDispatcher))
    manager.register(scene)
    manager.switch_to(scene.name)
    yield scene
    app.shutdown()


def test_every_picture_is_as_large_as_its_collider(scene):
    for entity in scene.entity_manager.get_entities_with(Sprite, Collider):
        sprite, collider = entity.get_component(Sprite), entity.get_component(Collider)
        size = collider.dimensions
        across = size if len(size) == 2 else [2 * size[0]] * 2
        assert [sprite.texture.width, sprite.texture.height] == across


def test_the_crates_come_to_rest_on_the_floor_and_the_ball_rolls(scene):
    ball = next(
        entity
        for entity in scene.entity_manager.get_entities_with(Transform, Collider)
        if len(entity.get_component(Collider).dimensions) == 1
    )
    for _ in range(120):
        scene.system_manager.update(1 / 60)

    where = ball.get_component(Transform)
    assert abs(where.rotation) > math.pi / 4
    assert where.position.x > 300
    assert scene.physics_engine.point_query(Vector2(520, 525))
