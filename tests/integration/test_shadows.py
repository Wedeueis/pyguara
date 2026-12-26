"""What stands in the light's way, read off the picture."""

from __future__ import annotations

import math

import numpy as np
import pytest

from pyguara.common.components import Transform
from pyguara.common.types import Color, Vector2
from pyguara.ecs.entity import Entity
from pyguara.graphics.lighting.components import (
    AmbientLight,
    LightOccluder,
    LightSource,
)
from pyguara.native import require_extension
from pyguara.physics.components import Collider, ExtraColliders
from pyguara.scene.base import Scene
from tests.integration.test_scene_lighting import _Lit

NIGHT = AmbientLight(color=Color(0, 0, 0), intensity=0.0)


@pytest.fixture
def lit(wgpu_frame):  # type: ignore[no-untyped-def]
    setup = _Lit(wgpu_frame)
    yield setup
    setup.app.shutdown()


def _lamp(scene: Scene, x: float, y: float, **options: object) -> Entity:
    lamp = scene.entity_manager.create_entity("lamp")
    lamp.add_component(Transform(position=Vector2(x, y)))
    light = LightSource(radius=100, falloff=8.0, shadow_softness=0.0)
    for name, value in options.items():
        setattr(light, name, value)
    lamp.add_component(light)
    return lamp


def _box(
    scene: Scene, x: float, y: float, size: float = 20, reach: float = 0
) -> Entity:
    box = scene.entity_manager.create_entity("box")
    box.add_component(Transform(position=Vector2(x, y)))
    half = size / 2
    corners = [(-half, -half), (half, -half), (half, half), (-half, half)]
    points = [Vector2(*corner) for corner in corners]
    box.add_component(LightOccluder(points=points, reach=reach))
    return box


def test_it_is_dark_behind_a_box_and_light_beside_it(lit: _Lit) -> None:
    scene = lit.enter("cave")
    _lamp(scene, 30, 60)
    _box(scene, 70, 60)
    scene.use_lighting(NIGHT)
    shot = lit.shoot(scene)

    assert shot[60, 55] > 200
    assert shot[60, 70] == 0
    assert shot[60, 100] == 0
    assert shot[20, 70] > 200


def test_light_reaches_a_little_into_a_wall(lit: _Lit) -> None:
    scene = lit.enter("cave")
    _lamp(scene, 30, 60)
    _box(scene, 70, 60, reach=8)
    scene.use_lighting(NIGHT)
    shot = lit.shoot(scene)

    assert shot[60, 65] > 200
    assert shot[60, 72] == 0


def test_light_reaching_far_in_never_comes_out_behind(lit: _Lit) -> None:
    scene = lit.enter("cave")
    _lamp(scene, 30, 60)
    _box(scene, 70, 60, size=10, reach=50)
    scene.use_lighting(NIGHT)
    shot = lit.shoot(scene)

    assert shot[60, 72] > 200
    assert shot[60, 85] == 0


def test_a_lamp_inside_its_own_shape_shines(lit: _Lit) -> None:
    scene = lit.enter("cave")
    _lamp(scene, 60, 60)
    _box(scene, 60, 60)
    _box_two = scene.entity_manager.create_entity("two")
    _box_two.add_component(Transform(position=Vector2(100, 60)))
    _box_two.add_component(
        LightOccluder(points=[Vector2(0, -20), Vector2(0, 20)], closed=False)
    )
    scene.use_lighting(NIGHT)
    shot = lit.shoot(scene)

    assert shot[60, 80] > 200
    assert shot[60, 110] == 0


def test_a_box_follows_its_entity_turned_and_scaled(lit: _Lit) -> None:
    scene = lit.enter("cave")
    _lamp(scene, 30, 60)
    box = _box(scene, 70, 30)
    lighting = scene.use_lighting(NIGHT)
    assert lit.shoot(scene)[60, 100] > 100

    transform = box.get_component(Transform)
    transform.position = Vector2(70, 60)
    transform.rotation = math.pi / 4
    lighting.update(0.0)
    turned = lit.shoot(scene)
    assert turned[60, 100] == 0
    assert turned[60, 57] == 0
    assert turned[51, 61] > 200

    transform.scale = Vector2(0.2, 0.2)
    assert lit.shoot(scene)[60, 62] > 200


def test_a_turned_and_zoomed_camera_moves_the_shadow_too(lit: _Lit) -> None:
    scene = lit.enter("cave")
    _lamp(scene, 80, 60)
    _box(scene, 100, 60, size=10)
    scene.use_lighting(NIGHT)
    scene.camera.rotation = math.pi / 2
    scene.camera.zoom = 1.5
    centre = lit.shoot(scene).shape
    shot = lit.shoot(scene)
    middle_x, middle_y = centre[1] // 2, centre[0] // 2

    at = scene.camera.world_to_screen(Vector2(112, 60))
    assert shot[int(at.y), int(at.x)] == 0
    at = scene.camera.world_to_screen(Vector2(60, 60))
    assert shot[int(at.y), int(at.x)] > 200
    assert shot[middle_y, middle_x] > 200


def test_a_wide_light_has_a_soft_edge(lit: _Lit) -> None:
    scene = lit.enter("cave")
    light = _lamp(scene, 30, 60).get_component(LightSource)
    _box(scene, 60, 60, size=10)
    lighting = scene.use_lighting(NIGHT)

    def edge(softness: float) -> int:
        light.shadow_softness = softness
        lighting.update(0.0)
        column = lit.shoot(scene)[:, 105].astype(int)
        assert column.min() == 0 and column.max() > 200
        return int(((column > 10) & (column < 130)).sum())

    assert edge(20.0) > edge(0.0) + 4


def test_a_very_wide_light_looks_all_the_way_round_from_close_by(
    lit: _Lit,
) -> None:
    """The light is all around, and the small box hides next to none of it."""
    scene = lit.enter("cave")
    _lamp(scene, 60, 60, shadow_softness=400.0)
    _box(scene, 66, 60, size=2)
    scene.use_lighting(NIGHT)

    assert lit.shoot(scene)[60, 48:64].min() > 200


def test_a_light_told_to_ignore_shadows_does(lit: _Lit) -> None:
    scene = lit.enter("cave")
    _lamp(scene, 30, 60, shadows=False)
    _box(scene, 70, 60)
    scene.use_lighting(NIGHT)

    assert lit.shoot(scene)[60, 80] > 200


def test_the_colliders_are_the_shape_when_none_is_given(lit: _Lit) -> None:
    scene = lit.enter("cave")
    _lamp(scene, 30, 60)
    wall = scene.entity_manager.create_entity("wall")
    wall.add_component(Transform(position=Vector2(70, 60)))
    wall.add_component(Collider(dimensions=[10.0, 10.0]))
    wall.add_component(
        ExtraColliders([Collider(dimensions=[10.0, 10.0], offset=Vector2(0, 40))])
    )
    wall.add_component(LightOccluder(reach=0))
    lighting = scene.use_lighting(NIGHT)
    shot = lit.shoot(scene)
    assert shot[60, 100] == 0
    assert shot[100, 72] == 0

    wall.get_component(Collider).is_sensor = True
    scene.entity_manager.notify_component_changed("wall", Collider)
    lighting.update(0.0)
    assert lit.shoot(scene)[60, 100] > 100


def test_the_distances_by_angle() -> None:
    """A wall ten away: the distance at an angle is 10 over its cosine."""
    reach = require_extension("Shadows").light_reach

    def pack(*rows: tuple[float, ...]) -> bytes:
        return np.array(rows, dtype="<f4").tobytes()

    wall = pack((10, -100), (10, 100))
    outline = pack((0, 2, 0, 0))
    pixels, rows = reach(wall, outline, pack((0, 0, 40), (500, 0, 40)), 360)
    assert rows == [0, -1]
    texels = np.frombuffer(pixels, np.uint8).reshape(360, 4).astype(float)
    found = (texels[:, 0] * 256 + texels[:, 1]) / 65535 * 40
    angles = np.radians(np.arange(360) + 0.5)
    expected = np.where(np.cos(angles) > 0.25, 10 / np.cos(angles), 40)
    assert found == pytest.approx(expected, abs=0.01)


@pytest.mark.parametrize(
    ("points", "outlines", "lights"),
    [
        (b"123", b"", b""),
        (np.zeros(4, "<f4").tobytes(), np.array([0, 3, 1, 0], "<f4").tobytes(), b""),
        (np.array([np.nan, 0], "<f4").tobytes(), b"", b""),
    ],
    ids=["half a point", "past the end", "not a number"],
)
def test_input_that_makes_no_sense_is_refused(
    points: bytes, outlines: bytes, lights: bytes
) -> None:
    with pytest.raises(ValueError):
        require_extension("Shadows").light_reach(points, outlines, lights, 64)


def test_no_light_comes_out_behind_a_wall_at_any_angle() -> None:
    """Rays that graze a face go far along it, but never past its end."""
    columns, reach = 2048, 8.0
    walls = {
        "long and thin": [(200, 300), (500, 300), (500, 316), (200, 316)],
        "hollowed out": [(200, 300), (300, 340), (400, 300), (400, 380), (200, 380)],
    }
    angles = (np.arange(columns) + 0.5) * math.tau / columns
    for name, corners in walls.items():
        a = np.array(corners, "<f4")
        edge = np.roll(a, -1, axis=0) - a
        for light in [(100, 299), (205, 299.5), (350, 290), (510, 299), (90, 200)]:
            pixels, _ = require_extension("test").light_reach(
                a.tobytes(),
                np.array([[0, len(a), 1, reach]], "<f4").tobytes(),
                np.array([[*light, 600]], "<f4").tobytes(),
                columns,
            )
            row = np.frombuffer(pixels, np.uint8).reshape(columns, 4).astype(float)
            seen = (row[:, 0] * 256 + row[:, 1]) / 65535 * 600
            # Where each ray crosses each edge.
            dx, dy = np.cos(angles)[:, None], np.sin(angles)[:, None]
            to = a - np.array(light)
            across = dx * edge[:, 1] - dy * edge[:, 0]
            far = (to[:, 0] * edge[:, 1] - to[:, 1] * edge[:, 0]) / across
            along = (to[:, 0] * dy - to[:, 1] * dx) / across
            far[(far <= 0) | (along < 0) | (along > 1)] = np.inf
            far.sort(axis=1)
            out = np.isfinite(far[:, 1])
            assert out.any()
            assert (seen[out] <= far[out, 1] + 0.05).all(), (name, light)


def _scattered(outlines: int, lights: int) -> tuple[bytes, bytes, np.ndarray]:
    random = np.random.default_rng(3)
    corners = np.array([(0, 0), (30, 0), (30, 30), (0, 30)], "<f4")
    points = np.concatenate([corners + at for at in random.random((outlines, 2)) * 900])
    rows = [(4 * index, 4, 1, 5) for index in range(outlines)]
    places = np.column_stack((random.random((lights, 2)) * 900, np.full(lights, 150)))
    return (
        points.astype("<f4").tobytes(),
        np.array(rows, "<f4").tobytes(),
        places.astype("<f4"),
    )


def test_many_lights_at_once_reach_as_far_as_each_alone() -> None:
    light_reach = require_extension("tests").light_reach
    points, outlines, lights = _scattered(100, 40)

    pixels, rows = light_reach(points, outlines, lights.tobytes(), 256)

    alone = [light_reach(points, outlines, light.tobytes(), 256) for light in lights]
    assert b"".join(found for found, _ in alone) == pixels
    blocked = [row for _, (row,) in alone]
    assert [min(row, 0) for row in rows] == blocked
    assert [row for row in rows if row >= 0] == list(range(blocked.count(0)))


@pytest.mark.parametrize("turned", [0.0, 0.7])
def test_leaving_out_what_no_light_reaches_changes_no_shadow(turned: float) -> None:
    from pyguara.ecs.manager import EntityManager
    from pyguara.graphics.components.camera import Camera2D
    from pyguara.graphics.lighting.light_system import LightingSystem
    from pyguara.graphics.pipeline.viewport import Viewport

    entities = EntityManager()
    lighting = LightingSystem(entities)
    random = np.random.default_rng(5)
    for index, (x, y) in enumerate(random.random((200, 2)) * 2000):
        entity = entities.create_entity()
        entity.add_component(
            Transform(
                position=Vector2(x, y),
                rotation=index * 0.3,
                scale=Vector2(1 + index % 3, 1),
            )
        )
        square = [Vector2(-9, -9), Vector2(9, -9), Vector2(9, 9), Vector2(-9, 9)]
        entity.add_component(LightOccluder(points=square, reach=2))
    lighting.update(0.0)
    camera, viewport = Camera2D(640, 480), Viewport(0, 0, 640, 480)
    camera.position, camera.zoom = Vector2(1000, 1000), 1.5
    camera.rotation = turned
    light = np.array([300, 200, 180], "<f4")

    every = lighting.occluders_on_screen(camera, viewport)
    near = lighting.occluders_on_screen(camera, viewport, 1.0, (120, 20, 480, 380))
    nothing = lighting.occluders_on_screen(
        camera, viewport, 1.0, (9000, 9000, 9001, 9001)
    )

    assert every is not None and near is not None and nothing is None
    assert 0 < len(near.outlines) < len(every.outlines) / 4
    light_reach = require_extension("tests").light_reach
    reaches = [
        light_reach(
            found.points.tobytes(), found.outlines.tobytes(), light.tobytes(), 512
        )
        for found in (every, near)
    ]
    assert reaches[0][1] == [0]
    assert reaches[0] == reaches[1]


def test_a_light_off_the_screen_is_not_drawn() -> None:
    from pyguara.graphics.lighting.components import LightType
    from pyguara.graphics.lighting.light_system import LightData
    from pyguara.graphics.pipeline.passes.light_pass import _shows
    from pyguara.graphics.pipeline.viewport import Viewport

    screen = Viewport(0, 0, 100, 100)

    def light(x: float, y: float, kind: LightType = LightType.POINT) -> LightData:
        return LightData(
            position=Vector2(x, y),
            radius=20,
            color=(1, 1, 1),
            intensity=1,
            falloff=1,
            light_type=float(kind.value),
        )

    assert _shows(light(50, 50), screen)
    assert _shows(light(-19, 50), screen)
    assert not _shows(light(-20, 50), screen)
    assert not _shows(light(115, 115), screen), "only its box is on the screen"
    assert _shows(light(-900, 0, LightType.DIRECTIONAL), screen)
