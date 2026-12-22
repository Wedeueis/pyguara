"""What an entity looks like when the engine draws it, nothing mocked.

Each test puts ordinary components on entities, lets a real scene simulate
and draw them, and checks the pixels or the simulation. Two correct parts
that disagree -- a sprite and its collider, a light and what carries it --
only fail here.
"""

from __future__ import annotations

import math
import os
from collections.abc import Callable, Iterator
from typing import Any

import numpy as np
import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame

from pyguara.application.bootstrap import create_headless_application
from pyguara.common.components import Transform, set_parent
from pyguara.common.types import Color, Rect, Vector2
from pyguara.graphics.backends.pygame.pygame_renderer import PygameBackend
from pyguara.graphics.backends.wgpu.textures import ImageTexture
from pyguara.graphics.components.sprite import Sprite
from pyguara.graphics.lighting.components import LightSource
from pyguara.graphics.lighting.light_system import LightingSystem
from pyguara.graphics.pipeline.render_system import RenderSystem
from pyguara.graphics.protocols import TextureFactory
from pyguara.physics.components import Collider, RigidBody
from pyguara.physics.physics_system import PhysicsSystem
from pyguara.physics.protocols import IPhysicsEngine
from pyguara.physics.types import BodyType, ShapeType
from pyguara.resources.manager import ResourceManager
from pyguara.scene.base import Scene
from pyguara.scene.manager import SceneManager

WIDTH, HEIGHT = 160, 120
DT = 1 / 60

Shot = Callable[[Scene], np.ndarray]


def _image(width: int, height: int, *, half: bool = False) -> bytes:
    """White pixels; with `half`, the right half is red."""
    pixels = np.full((height, width, 4), 255, dtype=np.uint8)
    if half:
        pixels[:, width // 2 :] = (255, 0, 0, 255)
    return pixels.tobytes()


class _World:
    """A running scene drawn by one backend, and how to photograph it."""

    def __init__(self, scene: Scene, photograph: Callable[[], np.ndarray], kind: str):
        self.scene = scene
        self.kind = kind
        self._photograph = photograph

    def sprite(self, width: int = 10, height: int = 10, half: bool = False) -> Any:
        pixels = _image(width, height, half=half)
        if self.kind == "wgpu":
            return ImageTexture(f"{width}x{height}", pixels, width, height)
        surface = pygame.image.frombytes(pixels, (width, height), "RGBA")
        from pyguara.graphics.backends.pygame.types import PygameTexture

        return PygameTexture(f"{width}x{height}", surface)

    def shoot(self) -> np.ndarray:
        """The frame's red, green and blue, as `[y, x, channel]`."""
        return self._photograph()


@pytest.fixture(params=["pygame", "wgpu"])
def world(request: pytest.FixtureRequest) -> Iterator[_World]:
    kind = request.param
    app = create_headless_application()
    scene = Scene("default-path")
    manager = app.container.get(SceneManager)
    manager.register(scene)
    manager.switch_to(scene.name)

    if kind == "pygame":
        pygame.display.init()
        if pygame.display.get_surface() is None:
            pygame.display.set_mode((8, 8))
        from pyguara.graphics.backends.pygame.loaders import PygameImageLoader
        from pyguara.graphics.backends.pygame.types import PygameTextureFactory

        app.container.register_instance(TextureFactory, PygameTextureFactory())  # type: ignore[type-abstract]
        app.container.get(ResourceManager).register_loader(PygameImageLoader())
        surface = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
        backend: Any = PygameBackend(surface)

        def photograph() -> np.ndarray:
            surface.fill((0, 0, 0))
            scene.render(backend, None)  # type: ignore[arg-type]
            data = pygame.image.tobytes(surface, "RGB")
            return np.frombuffer(data, np.uint8).reshape(HEIGHT, WIDTH, 3)

    else:
        make = request.getfixturevalue("wgpu_frame")
        from pyguara.graphics.backends.wgpu import WgpuRenderer
        from pyguara.graphics.backends.wgpu.textures import ImageTextureFactory

        app.container.register_instance(TextureFactory, ImageTextureFactory())  # type: ignore[type-abstract]

        frame = make(WIDTH, HEIGHT)
        backend = WgpuRenderer(frame)

        def photograph() -> np.ndarray:
            frame.gpu.clear(0, 0, 0, 255)
            scene.render(backend, None)  # type: ignore[arg-type]
            frame.gpu.end_frame()
            frame.after_frame()
            data = bytes(frame.gpu.read_pixels())
            return np.frombuffer(data, np.uint8).reshape(HEIGHT, WIDTH, 4)[..., :3]

    scene.render_system = RenderSystem(backend)
    assert scene.camera is not None
    scene.camera.set_viewport_size(WIDTH, HEIGHT)
    scene.camera.position = Vector2(WIDTH / 2, HEIGHT / 2)
    yield _World(scene, photograph, kind)
    app.shutdown()


def _box(shot: np.ndarray) -> tuple[int, int, int, int]:
    """The `(left, top, right, bottom)` of everything drawn, edges exclusive."""
    ys, xs = np.nonzero(shot.any(axis=2))
    assert len(xs), "nothing was drawn"
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _physics(scene: Scene, gravity: Vector2 = Vector2(0, 0)) -> tuple[Any, Any]:
    assert scene.container is not None
    engine = scene.container.get(IPhysicsEngine)
    return engine, PhysicsSystem(
        engine, scene.entity_manager, scene.event_dispatcher, gravity
    )


def _covers(engine: Any, entity_id: str, shot: np.ndarray, slack: int = 1) -> None:
    """Assert the drawn pixels are the points the collider holds, edges aside."""
    drawn = shot.any(axis=2)
    for y in range(0, HEIGHT, 3):
        for x in range(0, WIDTH, 3):
            solid = entity_id in engine.point_query(Vector2(x + 0.5, y + 0.5))
            around = drawn[
                max(0, y - slack) : y + slack + 1, max(0, x - slack) : x + slack + 1
            ]
            if solid:
                assert around.any(), f"solid but not drawn at {x}, {y}"
            else:
                assert not around.all(), f"drawn but not solid at {x}, {y}"


# -- A sprite and its body ----------------------------------------------------


@pytest.mark.parametrize("turn", [0.0, math.pi / 2, 0.6])
def test_a_wall_is_drawn_over_its_collider(world: _World, turn: float) -> None:
    engine, physics = _physics(world.scene)
    wall = world.scene.entity_manager.create_entity("wall")
    wall.add_component(Transform(position=Vector2(80, 60), rotation=turn))
    wall.add_component(Sprite(texture=world.sprite(60, 12)))
    wall.add_component(RigidBody(body_type=BodyType.STATIC))
    wall.add_component(Collider(shape_type=ShapeType.BOX, dimensions=[60, 12]))
    physics.update(DT)

    _covers(engine, "wall", world.shoot())


def test_a_tumbling_box_is_drawn_over_its_collider(world: _World) -> None:
    engine, physics = _physics(world.scene, gravity=Vector2(0, 300))
    manager = world.scene.entity_manager
    ledge = manager.create_entity("ledge")
    ledge.add_component(Transform(position=Vector2(60, 80)))
    ledge.add_component(RigidBody(body_type=BodyType.STATIC))
    ledge.add_component(Collider(shape_type=ShapeType.BOX, dimensions=[20, 6]))
    box = manager.create_entity("box")
    transform = box.add_component(Transform(position=Vector2(75, 40)))
    box.add_component(Sprite(texture=world.sprite(24, 24)))
    box.add_component(RigidBody(body_type=BodyType.DYNAMIC))
    box.add_component(Collider(shape_type=ShapeType.BOX, dimensions=[24, 24]))
    for _ in range(35):
        physics.update(DT)

    assert abs(transform.rotation) > 0.2, "it never turned: this proves nothing"
    _covers(engine, "box", world.shoot())


def test_a_capsule_is_as_tall_and_wide_as_its_sprite(world: _World) -> None:
    engine, physics = _physics(world.scene)
    hero = world.scene.entity_manager.create_entity("hero")
    hero.add_component(Transform(position=Vector2(80, 60)))
    hero.add_component(Sprite(texture=world.sprite(16, 40)))
    hero.add_component(RigidBody(body_type=BodyType.STATIC))
    hero.add_component(Collider(shape_type=ShapeType.CAPSULE, dimensions=[16, 40]))
    physics.update(DT)

    left, top, right, bottom = _box(world.shoot())
    for inside in ((80, top + 1), (80, bottom - 1), (left + 1, 60), (right - 1, 60)):
        assert engine.point_query(Vector2(*inside)) == ["hero"]
    for outside in ((80, top - 1), (80, bottom + 1), (left - 1, 60), (right + 1, 60)):
        assert engine.point_query(Vector2(*outside)) == []


# -- A sprite and its transform -----------------------------------------------


def test_a_sprite_is_centred_on_its_transform(world: _World) -> None:
    entity = world.scene.entity_manager.create_entity()
    entity.add_component(Transform(position=Vector2(50, 40)))
    entity.add_component(Sprite(texture=world.sprite(20, 10)))

    assert _box(world.shoot()) == (40, 35, 60, 45)


@pytest.mark.parametrize(
    ("anchor", "box"),
    [
        (Vector2(0, 0), (50, 40, 70, 50)),
        (Vector2(0.5, 1), (40, 30, 60, 40)),
        (Vector2(1, 0.5), (30, 35, 50, 45)),
    ],
    ids=["top left", "feet", "right edge"],
)
def test_the_anchor_is_the_point_on_the_transform(
    world: _World, anchor: Vector2, box: tuple[int, int, int, int]
) -> None:
    entity = world.scene.entity_manager.create_entity()
    entity.add_component(Transform(position=Vector2(50, 40)))
    entity.add_component(Sprite(texture=world.sprite(20, 10), anchor=anchor))

    assert _box(world.shoot()) == box


def test_a_sprite_turns_about_its_anchor(world: _World) -> None:
    """A flag on a pole: held at its left end, a quarter turn hangs it down."""
    entity = world.scene.entity_manager.create_entity()
    entity.add_component(Transform(position=Vector2(80, 40), rotation=math.pi / 2))
    entity.add_component(Sprite(texture=world.sprite(30, 6), anchor=Vector2(0, 0.5)))

    assert _box(world.shoot()) == (77, 40, 83, 70)


def test_a_child_is_drawn_where_its_parent_puts_it(world: _World) -> None:
    manager = world.scene.entity_manager
    ship = manager.create_entity()
    place = ship.add_component(
        Transform(position=Vector2(80, 60), rotation=math.pi / 2, scale=Vector2(2, 2))
    )
    gun = manager.create_entity()
    mount = gun.add_component(Transform(position=Vector2(20, 0)))
    set_parent(mount, place, keep_world_transform=False)
    gun.add_component(Sprite(texture=world.sprite(10, 4)))

    # Twenty to the ship's right, doubled and turned: forty below it.
    assert _box(world.shoot()) == (76, 90, 84, 110)


def test_a_transforms_scale_sizes_the_sprite_and_its_offset(world: _World) -> None:
    entity = world.scene.entity_manager.create_entity()
    entity.add_component(Transform(position=Vector2(60, 60), scale=Vector2(3, 2)))
    entity.add_component(Sprite(texture=world.sprite(10, 10), position=Vector2(10, 0)))

    assert _box(world.shoot()) == (75, 50, 105, 70)


@pytest.mark.parametrize("flip", [False, True])
def test_a_flip_mirrors_in_place(world: _World, flip: bool) -> None:
    entity = world.scene.entity_manager.create_entity()
    entity.add_component(Transform(position=Vector2(50, 40)))
    entity.add_component(Sprite(texture=world.sprite(20, 10, half=True), flip_x=flip))

    shot = world.shoot()
    assert _box(shot) == (40, 35, 60, 45)
    red_at, white_at = (45, 55) if flip else (55, 45)
    assert tuple(shot[40, red_at]) == (255, 0, 0)
    assert tuple(shot[40, white_at]) == (255, 255, 255)


def test_an_interpolated_turn_is_drawn_part_way(world: _World) -> None:
    entity = world.scene.entity_manager.create_entity()
    transform = entity.add_component(
        Transform(position=Vector2(80, 60), interpolate=True)
    )
    entity.add_component(Sprite(texture=world.sprite(40, 4)))
    # The short way round from just under a half turn to just over it.
    transform.previous_rotation = math.pi - math.pi / 2
    transform.rotation = -math.pi / 2
    world.scene.render_alpha = 0.0

    assert _box(world.shoot()) == (78, 40, 82, 80)


# -- The camera ----------------------------------------------------------------


@pytest.mark.parametrize("zoom", [2.0, 0.5])
def test_zoom_sizes_sprites_as_it_spaces_them(world: _World, zoom: float) -> None:
    assert world.scene.camera is not None
    world.scene.camera.zoom = zoom
    world.scene.camera.position = Vector2(100, 100)
    entity = world.scene.entity_manager.create_entity()
    entity.add_component(Transform(position=Vector2(100, 100)))
    entity.add_component(Sprite(texture=world.sprite(20, 40)))

    left, top, right, bottom = _box(world.shoot())
    assert (right - left, bottom - top) == (20 * zoom, 40 * zoom)
    assert (left + right, top + bottom) == (WIDTH, HEIGHT)


@pytest.mark.parametrize("zoom", [1.0, 1.3, 0.7, 1.77])
def test_touching_sprites_leave_no_seam_at_any_zoom(world: _World, zoom: float) -> None:
    assert world.scene.camera is not None
    world.scene.camera.zoom = zoom
    world.scene.camera.position = Vector2(80.4, 60.3)
    texture = world.sprite(16, 16)
    for x in range(-8, 20):
        for y in range(-8, 16):
            entity = world.scene.entity_manager.create_entity()
            entity.add_component(Transform(position=Vector2(x * 16, y * 16)))
            entity.add_component(Sprite(texture=texture))

    assert world.shoot().all(), "background shows between the tiles"


def test_a_turned_camera_turns_the_picture(world: _World) -> None:
    assert world.scene.camera is not None
    world.scene.camera.rotation = math.pi / 2
    entity = world.scene.entity_manager.create_entity()
    entity.add_component(Transform(position=Vector2(110, 60)))
    entity.add_component(Sprite(texture=world.sprite(20, 4)))

    # Thirty to the right of the camera; turned clockwise, it sees that above.
    assert _box(world.shoot()) == (78, 20, 82, 40)


# -- Blending and light ---------------------------------------------------------


def test_an_additive_sprite_adds(world: _World) -> None:
    manager = world.scene.entity_manager
    grey, faint = Color(100, 100, 100), Color(200, 100, 0, 128)
    for layer, color, additive in ((0, grey, False), (1, faint, True)):
        entity = manager.create_entity()
        entity.add_component(Transform(position=Vector2(80, 60)))
        entity.add_component(
            Sprite(
                texture=world.sprite(20, 20),
                layer=layer,
                color=color,
                additive=additive,
            )
        )

    drawn = [int(channel) for channel in world.shoot()[60, 80]]
    assert drawn == pytest.approx([200, 150, 100], abs=2)


def test_a_torch_lights_the_body_that_carries_it(world: _World) -> None:
    scene = world.scene
    hero = scene.entity_manager.create_entity()
    body = hero.add_component(Transform(position=Vector2(20, 60), interpolate=True))
    hero.add_component(Sprite(texture=world.sprite(8, 8)))
    torch = scene.entity_manager.create_entity()
    held = torch.add_component(Transform(position=Vector2(0, 0)))
    set_parent(held, body, keep_world_transform=False)
    torch.add_component(LightSource(radius=30))
    lights = LightingSystem(scene.entity_manager)

    body.previous_position, body.position = body.position, Vector2(120, 60)
    lights.update(DT)
    scene.render_alpha = 0.5
    left, top, right, bottom = _box(world.shoot())

    assert scene.camera is not None
    offset = scene.camera.screen_offset(Rect(0, 0, WIDTH, HEIGHT))
    (light,) = lights.collect_lights_screen_space(1.0, offset, scene.render_alpha)
    assert (light.position.x, light.position.y) == ((left + right) / 2, 60)
    assert (top + bottom) / 2 == 60
