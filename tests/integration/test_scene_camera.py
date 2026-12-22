"""A scene's camera works without the scene calling anything every frame."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from pyguara.application.bootstrap import create_headless_application
from pyguara.common.components import Transform
from pyguara.common.types import Rect, Vector2
from pyguara.graphics.components.camera import Camera2D
from pyguara.scene.base import Scene
from pyguara.scene.manager import SceneManager


@pytest.fixture
def scene() -> Iterator[Scene]:
    app = create_headless_application()
    made = Scene("room")
    scenes = app.container.get(SceneManager)
    scenes.register(made)
    scenes.switch_to("room")
    yield made
    app.shutdown()


def _camera(scene: Scene) -> Camera2D:
    assert scene.camera is not None
    return scene.camera


def test_it_follows_a_transform_that_moves(scene: Scene) -> None:
    place = Transform(position=Vector2(10, 20))
    _camera(scene).follow(place)
    for x in (100, 200):
        place.position = Vector2(x, 50)
        scene.scene_manager.update(1 / 60)
        assert _camera(scene).position == Vector2(x, 50)


def test_it_is_where_the_transform_is_drawn(scene: Scene) -> None:
    """Between two ticks, the camera and the sprite are at the same place."""
    place = Transform(position=Vector2(0, 0), interpolate=True)
    _camera(scene).follow(place)
    scene.entity_manager.create_entity("player").add_component(place)
    scene.scene_manager.fixed_update(1 / 60)
    place.position = Vector2(8, 0)
    scene.scene_manager.update(1 / 120, alpha=0.25)
    assert _camera(scene).position.x == pytest.approx(2)
    assert scene.render_alpha == 0.25


def test_bounds_and_shake_need_no_call(scene: Scene) -> None:
    camera = _camera(scene)
    width, height = camera.viewport_size
    camera.set_bounds(Rect(0, 0, width * 2, height * 2))
    camera.position = Vector2(-500, height)
    camera.shake(magnitude=10, duration=1)
    scene.scene_manager.update(1 / 60)
    assert camera.position == Vector2(width / 2, height)
    assert camera.view_position != camera.position


def test_it_takes_the_new_size_when_the_picture_changes(scene: Scene) -> None:
    camera = _camera(scene)
    scene.scene_manager.set_screen_size(1000, 500)
    assert camera.viewport_size == (1000, 500)

    camera.set_viewport_size(500, 500)
    scene.scene_manager.set_screen_size(1200, 600)
    assert camera.viewport_size == (500, 500)


def test_a_slow_frame_does_not_overshoot(scene: Scene) -> None:
    from pyguara.graphics.components.camera import CameraFollowConstraints

    camera = _camera(scene)
    camera.position = Vector2(0, 0)
    camera.follow(
        Vector2(100, 0),
        CameraFollowConstraints(
            deadzone=Rect(0, 0, 0, 0), max_speed=1e6, smooth_time=0.1
        ),
    )
    scene.scene_manager.update(0.25)
    assert camera.position.x == pytest.approx(100)
