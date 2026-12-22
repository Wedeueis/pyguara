"""`Scene.render` skips sprites wholly outside the camera's view.

A sprite is drawn with its anchor at its position, by default its centre,
and turns about it. Anything that could reach the view must still be
submitted, whatever its turn and scale.
"""

from __future__ import annotations

from typing import Any

import pytest

from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.components.camera import Camera2D
from pyguara.graphics.components.sprite import Sprite
from pyguara.resources.types import Texture
from pyguara.scene.base import Scene

WIDTH, HEIGHT = 200, 100


class _Texture(Texture):
    def __init__(self, width: int = 20, height: int = 10) -> None:
        super().__init__("square")
        self._width, self._height = width, height

    @property
    def width(self) -> int:
        return self._width

    @property
    def height(self) -> int:
        return self._height

    @property
    def native_handle(self) -> object:
        return None


class _RenderSystem:
    def __init__(self) -> None:
        self.submitted: list[Vector2] = []

    def submit(
        self,
        item: Any,
        position: Vector2 | None = None,
        rotation: float = 0.0,
        scale: Vector2 | None = None,
    ) -> None:
        assert position is not None
        self.submitted.append(position)

    def flush(self, camera: Camera2D) -> None:
        pass


class _Scene(Scene):
    def on_enter(self) -> None:
        pass

    def on_exit(self) -> None:
        pass

    def update(self, dt: float) -> None:
        pass


def _scene(zoom: float = 1.0) -> tuple[_Scene, _RenderSystem]:
    scene = _Scene("culling", EventDispatcher())
    camera = Camera2D(WIDTH, HEIGHT)
    camera.position = Vector2(WIDTH / 2, HEIGHT / 2)
    camera.zoom = zoom
    scene.camera = camera
    system = _RenderSystem()
    scene.render_system = system  # type: ignore[assignment]
    return scene, system


def _sprite(scene: Scene, x: float, y: float, **fields: Any) -> None:
    entity = scene.entity_manager.create_entity()
    entity.add_component(Transform(position=Vector2(x, y)))
    texture = fields.pop("texture", _Texture())
    entity.add_component(Sprite(texture=texture, **fields))


def _drawn(scene: Scene, system: _RenderSystem) -> set[tuple[float, float]]:
    scene.render(None, None)  # type: ignore[arg-type]
    return {(p.x, p.y) for p in system.submitted}


def test_a_sprite_on_screen_is_drawn_and_one_far_off_is_not() -> None:
    scene, system = _scene()
    _sprite(scene, 50, 50)
    _sprite(scene, 900, 50)
    _sprite(scene, 50, -900)

    assert _drawn(scene, system) == {(50, 50)}


@pytest.mark.parametrize(
    ("x", "y"),
    [(-9, 50), (-9, -4), (209, 104), (100, -4)],
    ids=["left edge", "top-left corner", "bottom-right corner", "top edge"],
)
def test_a_sprite_partly_on_screen_is_drawn(x: float, y: float) -> None:
    scene, system = _scene()
    _sprite(scene, x, y)

    assert _drawn(scene, system) == {(x, y)}


@pytest.mark.parametrize(("x", "y"), [(-20, 50), (100, -20), (220, 50), (100, 120)])
def test_a_sprite_just_past_an_edge_is_skipped(x: float, y: float) -> None:
    scene, system = _scene()
    _sprite(scene, x, y)

    assert _drawn(scene, system) == set()


def test_a_turned_sprite_whose_box_reaches_the_view_is_drawn() -> None:
    """Upright, a 10x20 image at x = -8 ends short of the view; turned a
    quarter it reaches 10 px to each side.
    """
    scene, system = _scene()
    _sprite(scene, -8, 50, texture=_Texture(10, 20), rotation=90.0)

    assert _drawn(scene, system) == {(-8, 50)}


def test_the_reach_is_measured_from_the_anchor() -> None:
    """Hung from its left edge, a 20 px image reaches 20 px to the right."""
    scene, system = _scene()
    _sprite(scene, -18, 50, anchor=Vector2(0, 0.5))
    _sprite(scene, -30, 50, anchor=Vector2(0, 0.5))

    assert _drawn(scene, system) == {(-18, 50)}


def test_a_transforms_scale_counts_towards_the_reach() -> None:
    scene, system = _scene()
    _sprite(scene, -25, 50)
    (entity,) = scene.entity_manager.get_entities_with(Transform)
    assert _drawn(scene, system) == set()

    entity.get_component(Transform).scale = Vector2(3, 3)
    assert _drawn(scene, system) == {(-25, 50)}


def test_a_scaled_sprite_is_bounded_by_its_drawn_size() -> None:
    scene, system = _scene()
    _sprite(scene, -25, 50, scale=Vector2(3, 3))  # 60 wide, reaching x = 5
    _sprite(scene, -25, 20, scale=Vector2(-3, 3))  # flipped: the same box

    assert _drawn(scene, system) == {(-25, 50), (-25, 20)}


def test_a_zoomed_out_camera_sees_further() -> None:
    scene, system = _scene(zoom=0.5)  # sees x from -100 to 300
    _sprite(scene, 280, 50)
    _sprite(scene, 330, 50)

    assert _drawn(scene, system) == {(280, 50)}


def test_with_culling_off_every_sprite_is_drawn() -> None:
    scene, system = _scene()
    scene.cull_sprites = False
    _sprite(scene, 900, 50)
    _sprite(scene, 50, 50)

    assert _drawn(scene, system) == {(900, 50), (50, 50)}
