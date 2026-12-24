"""A map in a scene: its pixels on both renderers, and what it does to bodies."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.entity import Entity
from pyguara.events.resources import ResourceReloaded
from pyguara.graphics.components.sprite import Sprite
from pyguara.persistence.manager import PersistenceManager
from pyguara.persistence.storage import FileStorageBackend
from pyguara.physics.components import Collider, ExtraColliders, RigidBody
from pyguara.physics.protocols import IPhysicsEngine
from pyguara.physics.types import (
    BodyType,
    PhysicsMaterial,
    ShapeType,
)
from pyguara.prefabs.registry import ComponentRegistry
from pyguara.resources.manager import ResourceManager
from pyguara.resources.types import Resource
from pyguara.scene.base import Scene
from pyguara.scene.manager import SceneManager
from pyguara.scene.serializer import SceneSerializer
from pyguara.tilemap import (
    EMPTY_GID,
    TileCollision,
    TileLayer,
    Tilemap,
    TilemapView,
    Tileset,
)
from pyguara.tilemap.layer import FLIP_DIAGONAL
from pyguara.tilemap.tileset import TilesetImage
from tests.integration.test_default_path import HEIGHT, WIDTH, _World, world

__all__ = ["world"]

DT = 1 / 60
RED, GREEN, BLUE, WHITE = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)

# Tile 1 red, 2 green, 3 half blue (left) half white, 4 a slope, 5 animated
# between red and green, 6 one-way.
TILESET = """
 <tileset firstgid="1" name="t" tilewidth="8" tileheight="8" spacing="1" margin="1"
          tilecount="6" columns="6">
  <image source="tiles.png" width="55" height="10"/>
  <tile id="0"><properties><property name="solid" type="bool" value="true"/>
  </properties></tile>
  <tile id="3"><objectgroup><object id="1" x="0" y="8">
   <polygon points="0,0 8,-8 8,0"/></object></objectgroup></tile>
  <tile id="4"><animation><frame tileid="0" duration="100"/>
   <frame tileid="1" duration="100"/></animation></tile>
  <tile id="5"><properties><property name="one_way" type="bool" value="true"/>
  </properties></tile>
 </tileset>"""


def _layer(rows: list[list[int]], attributes: str = "", name: str = "ground") -> str:
    data = ",".join(str(gid) for row in rows for gid in row)
    return (
        f'<layer id="1" name="{name}" width="{len(rows[0])}" height="{len(rows)}" '
        f'{attributes}><data encoding="csv">{data}</data></layer>'
    )


def _write(folder: Path, *layers: str) -> str:
    sheet = np.zeros((10, 55, 4), np.uint8)
    for index, color in enumerate((RED, GREEN, BLUE, WHITE, RED, GREEN)):
        left = 1 + index * 9
        sheet[1:9, left : left + 8] = (*color, 255)
    sheet[1:9, 23:27] = (*WHITE, 255)
    Image.fromarray(sheet).save(folder / "tiles.png")
    path = folder / "level.tmx"
    path.write_text(
        '<map version="1.10" orientation="orthogonal" width="4" height="4" '
        f'tilewidth="8" tileheight="8" infinite="0">{TILESET}{"".join(layers)}</map>'
    )
    return str(path)


def _show(scene: Scene, path: str, at: Vector2 = Vector2(0, 0), **fields: object):
    assert scene.container is not None
    tilemap = scene.container.get(ResourceManager).load(path, Tilemap)
    level = scene.entity_manager.create_entity("level")
    level.add_component(Transform(position=at))
    level.add_component(TilemapView(tilemap, **fields))  # type: ignore[arg-type]
    return level, tilemap


def _pixel(shot: np.ndarray, x: int, y: int) -> tuple[int, ...]:
    return tuple(int(channel) for channel in shot[y, x])


# -- Drawing --------------------------------------------------------------------


def test_each_tile_is_drawn_from_its_place_on_the_sheet(
    world: _World, tmp_path: Path
) -> None:
    _show(world.scene, _write(tmp_path, _layer([[1, 2], [0, 3]])), Vector2(40, 24))
    shot = world.shoot()

    assert (shot[24:32, 40:48] == RED).all()
    assert (shot[24:32, 48:56] == GREEN).all()
    assert (shot[32:40, 48:52] == BLUE).all() and (shot[32:40, 52:56] == WHITE).all()
    assert np.count_nonzero(shot.any(axis=2)) == 3 * 64


@pytest.mark.parametrize(
    ("flags", "blue"),
    [
        (0, (1, 4)),
        (0x80000000, (6, 4)),
        (0x40000000, (1, 4)),
        (0x20000000, (4, 1)),
        (0x20000000 | 0x40000000, (4, 6)),
    ],
    ids=["as drawn", "mirrored", "upside down", "turned", "turned back"],
)
def test_a_mirrored_tile_is_drawn_mirrored(
    world: _World, tmp_path: Path, flags: int, blue: tuple[int, int]
) -> None:
    _show(world.scene, _write(tmp_path, _layer([[3 | flags]])))
    shot = world.shoot()

    assert _pixel(shot, *blue) == BLUE
    assert _pixel(shot, 7 - blue[0], 7 - blue[1]) == WHITE


@pytest.mark.parametrize("zoom", [1.0, 1.37, 0.61, 2.5])
def test_a_floor_has_no_seams_at_any_zoom(
    world: _World, tmp_path: Path, zoom: float
) -> None:
    """Wide enough to be several chunks, so their edges are in view too."""
    _show(world.scene, _write(tmp_path, _layer([[1] * 80] * 60)), Vector2(-200, -150))
    assert world.scene.camera is not None
    world.scene.camera.zoom = zoom
    world.scene.camera.position = Vector2(83.3, 57.7)

    assert (world.shoot() == RED).all()


def test_a_map_is_behind_a_sprite_and_its_foreground_in_front(
    world: _World, tmp_path: Path
) -> None:
    front = _layer(
        [[0, 2], [0, 2]],
        name="front",
    ).replace(
        "<data",
        '<properties><property name="render_layer" type="int" value="50"/>'
        "</properties><data",
    )
    _show(world.scene, _write(tmp_path, _layer([[1, 1], [1, 1]]), front))
    hero = world.scene.entity_manager.create_entity()
    hero.add_component(Transform(position=Vector2(8, 8)))
    hero.add_component(Sprite(texture=world.sprite(8, 8)))
    shot = world.shoot()

    assert _pixel(shot, 1, 1) == RED
    assert _pixel(shot, 6, 8) == WHITE
    assert _pixel(shot, 10, 8) == GREEN


def test_changing_a_tile_redraws_it(world: _World, tmp_path: Path) -> None:
    _, tilemap = _show(world.scene, _write(tmp_path, _layer([[1, 1]])))
    assert _pixel(world.shoot(), 12, 4) == RED

    tilemap.layers["ground"].set_tile((1, 0), 2)
    assert _pixel(world.shoot(), 12, 4) == GREEN
    tilemap.layers["ground"].set_tile((1, 0), EMPTY_GID)
    assert _pixel(world.shoot(), 12, 4) == (0, 0, 0)


def test_an_animated_tile_runs_and_stops_with_its_scene(
    world: _World, tmp_path: Path
) -> None:
    _show(world.scene, _write(tmp_path, _layer([[5, 1]])))
    assert _pixel(world.shoot(), 4, 4) == RED

    for _ in range(8):
        world.scene.system_manager.update(DT)
    assert _pixel(world.shoot(), 4, 4) == GREEN
    world.scene.on_pause()
    for _ in range(6):
        world.scene.system_manager.update(DT)
    assert _pixel(world.shoot(), 4, 4) == GREEN


def test_a_layers_opacity_offset_and_parallax_are_honoured(
    world: _World, tmp_path: Path
) -> None:
    attributes = 'opacity="0.5" offsetx="16" offsety="8" parallaxx="0.5" parallaxy="1"'
    _show(world.scene, _write(tmp_path, _layer([[1]], attributes)))
    assert world.scene.camera is not None
    world.scene.camera.position = Vector2(WIDTH / 2 + 20, HEIGHT / 2)
    shot = world.shoot()

    ys, xs = np.nonzero(shot.any(axis=2))
    # The world moved 20 left of the screen; at half speed this moved less,
    # by half of where the camera is.
    assert (xs.min(), ys.min()) == (16 - 20 + (WIDTH / 2 + 20) / 2, 8)
    assert _pixel(shot, int(xs.min()), 8)[0] == pytest.approx(128, abs=1)


def test_only_the_chunks_in_view_are_kept(world: _World, tmp_path: Path) -> None:
    _show(world.scene, _write(tmp_path, _layer([[1] * 400] * 100)))
    assert world.scene.camera is not None
    for x in range(0, 3000, 100):
        world.scene.camera.position = Vector2(x, 60)
        world.shoot()
    assert world.scene._tilemaps is not None
    ((_, kept),) = world.scene._tilemaps._chunks.items()

    assert len(kept) < 45


def test_a_map_turns_with_the_camera(world: _World, tmp_path: Path) -> None:
    """Where the camera says a cell is, is where its tile is drawn."""
    rows = [[(x + y) % 3 + 1 for x in range(40)] for y in range(40)]
    _show(world.scene, _write(tmp_path, _layer(rows)), Vector2(-60, -100))
    camera = world.scene.camera
    assert camera is not None
    camera.position = Vector2(100, 60)
    camera.zoom = 2.0
    camera.rotation = 0.7
    shot = world.shoot()

    colors = {1: RED, 2: GREEN}
    seen = 0
    for y, row in enumerate(rows):
        for x, gid in enumerate(row):
            middle = Vector2(-60 + x * 8 + 4, -100 + y * 8 + 4)
            at = camera.world_to_screen(middle)
            if gid in colors and 0 <= at.x < WIDTH and 0 <= at.y < HEIGHT:
                seen += 1
                assert _pixel(shot, int(at.x), int(at.y)) == colors[gid]
    assert seen > 40


def _sheets(folder: Path, cell: tuple[int, int], *tiles: tuple[int, int]) -> Tilemap:
    """A map of one row, whose tile `n` is the `n`th size given, all red."""
    tilesets = []
    for index, (width, height) in enumerate(tiles):
        path = folder / f"{index}.png"
        color = (RED, GREEN, BLUE)[index]
        Image.new("RGBA", (width, height), (*color, 255)).save(path)
        tilesets.append(
            Tileset(
                f"{index}",
                index + 1,
                1,
                image=TilesetImage(path.as_posix(), width, height, 1),
            )
        )
    return Tilemap(cell, tilesets)


def _show_map(scene: Scene, tilemap: Tilemap) -> Entity:
    level = scene.entity_manager.create_entity("level")
    level.add_component(Transform(position=Vector2(8, 32)))
    level.add_component(TilemapView(tilemap))
    return level


def test_a_wide_tile_shows_through_the_next_tiles_holes(
    world: _World, tmp_path: Path
) -> None:
    """A tile twice its cell's width reaches under its neighbour."""
    tilemap = _sheets(tmp_path, (8, 8), (16, 8), (8, 8))
    # The neighbour is solid in its lower half only.
    half = Image.new("RGBA", (8, 8))
    half.paste((*GREEN, 255), (0, 4, 8, 8))
    half.save(tmp_path / "1.png")
    tilemap.add_layer("ground", TileLayer(3, 1, [[1, 2, 0]]))
    _show_map(world.scene, tilemap)
    shot = world.shoot()

    assert _pixel(shot, 10, 36) == RED
    assert _pixel(shot, 20, 33) == RED
    assert _pixel(shot, 20, 38) == GREEN


def test_a_tile_can_be_turned_on_its_side_while_playing(
    world: _World, tmp_path: Path
) -> None:
    """Then it is as wide as it was tall, past its cell and its chunk."""
    tilemap = _sheets(tmp_path, (8, 16), (8, 16))
    layer = TileLayer(40, 1, [[1] + [0] * 39])
    tilemap.add_layer("ground", layer)
    _show_map(world.scene, tilemap)
    assert np.count_nonzero(world.shoot().any(axis=2)) == 8 * 16

    layer.set_tile((15, 0), 1, FLIP_DIAGONAL)
    shot = world.shoot()

    ys, xs = np.nonzero(shot[:, 100:].any(axis=2))
    assert (xs.min() + 100, xs.max() + 100) == (8 + 15 * 8, 8 + 15 * 8 + 15)
    assert (ys.min(), ys.max()) == (32 + 8, 32 + 15)
    assert (shot[32:48, 8:16] == RED).all()


# -- Collision --------------------------------------------------------------------


def _ball(scene: Scene, x: float, y: float) -> Transform:
    ball = scene.entity_manager.create_entity()
    transform = ball.add_component(Transform(position=Vector2(x, y)))
    ball.add_component(RigidBody(body_type=BodyType.DYNAMIC))
    ball.add_component(Collider(shape_type=ShapeType.CIRCLE, dimensions=[3]))
    return transform


def _run(scene: Scene, ticks: int) -> None:
    for _ in range(ticks):
        scene.system_manager.update(DT)


def test_a_ball_lands_on_the_floor_and_falls_when_it_is_dug_away(
    world: _World, tmp_path: Path
) -> None:
    level, tilemap = _show(world.scene, _write(tmp_path, _layer([[0] * 4, [1] * 4])))
    level.add_component(TileCollision())
    world.scene.use_physics(Vector2(0, 400))
    ball = _ball(world.scene, 12, -10)
    _run(world.scene, 60)
    assert ball.position.y == pytest.approx(5, abs=0.5)

    tilemap.layers["ground"].set_tile((1, 1), EMPTY_GID)
    _run(world.scene, 30)
    assert ball.position.y > 20


def test_a_ball_rolls_down_a_slope(world: _World, tmp_path: Path) -> None:
    level, _ = _show(world.scene, _write(tmp_path, _layer([[0, 0, 4], [1, 1, 1]])))
    level.add_component(TileCollision())
    world.scene.use_physics(Vector2(0, 400))
    ball = _ball(world.scene, 21, -6)
    _run(world.scene, 40)

    assert ball.position.x < 16


def test_a_one_way_tile_is_passed_from_below(world: _World, tmp_path: Path) -> None:
    level, _ = _show(world.scene, _write(tmp_path, _layer([[6, 6, 6]])))
    level.add_component(TileCollision())
    world.scene.use_physics(Vector2(0, 0))
    ball = _ball(world.scene, 12, 30)
    _run(world.scene, 1)
    for entity in world.scene.entity_manager.get_entities_with(RigidBody):
        handle = entity.get_component(RigidBody).handle
        if entity.id != "level" and handle is not None:
            handle.velocity = Vector2(0, -200)
    _run(world.scene, 20)

    assert ball.position.y < -10


def test_the_drawn_slope_is_the_solid_one(world: _World, tmp_path: Path) -> None:
    """Mirrored, the shape drawn on the tile is mirrored with it."""
    level, _ = _show(world.scene, _write(tmp_path, _layer([[4, 4 | 0x80000000]])))
    level.add_component(TileCollision())
    world.scene.use_physics(Vector2(0, 0))
    _run(world.scene, 1)
    engine = world.scene.physics_engine

    assert engine.point_query(Vector2(7, 5)) == ["level"]
    assert engine.point_query(Vector2(9, 5)) == ["level"]
    assert engine.point_query(Vector2(2, 3)) == []
    assert engine.point_query(Vector2(14, 3)) == []


def test_the_ground_is_where_its_layer_is_drawn(world: _World, tmp_path: Path) -> None:
    attributes = 'offsetx="100" offsety="16"'
    level, tilemap = _show(world.scene, _write(tmp_path, _layer([[1, 4]], attributes)))
    level.add_component(TileCollision())
    world.scene.use_physics(Vector2(0, 0))
    _run(world.scene, 1)
    engine = world.scene.physics_engine

    assert engine.point_query(Vector2(4, 4)) == []
    assert engine.point_query(Vector2(104, 20)) == ["level"]
    assert engine.point_query(Vector2(115, 23)) == ["level"]

    tilemap.layers["ground"].offset = Vector2(0, 0)
    _run(world.scene, 1)
    assert engine.point_query(Vector2(4, 4)) == ["level"]


def test_the_ground_follows_its_material_and_layer(
    world: _World, tmp_path: Path
) -> None:
    level, _ = _show(world.scene, _write(tmp_path, _layer([[1]])))
    ground = level.add_component(TileCollision())
    world.scene.use_physics(Vector2(0, 0))
    _run(world.scene, 1)

    ground.material = PhysicsMaterial(friction=0.0)
    ground.collision_layer.category = 4
    _run(world.scene, 1)

    [made] = level.get_component(ExtraColliders).colliders
    assert made.material.friction == 0.0
    engine = world.scene.physics_engine
    assert engine.point_query(Vector2(4, 4), mask=1) == []
    assert engine.point_query(Vector2(4, 4), mask=4) == ["level"]


# -- The scene's own world -----------------------------------------------------


def test_two_scenes_bodies_never_meet(world: _World) -> None:
    app_scene = world.scene
    assert app_scene.container is not None
    other = Scene("other")
    manager = app_scene.container.get(SceneManager)
    manager.register(other)
    app_scene.use_physics(Vector2(0, 0))
    other.use_physics(Vector2(0, 0))
    _ball(app_scene, 50, 50)
    _run(app_scene, 1)
    _run(other, 1)

    assert len(app_scene.physics_engine.point_query(Vector2(50, 50))) == 1
    assert other.physics_engine.point_query(Vector2(50, 50)) == []
    assert app_scene.physics_engine is not app_scene.container.get(IPhysicsEngine)


def test_a_scene_left_and_entered_again_starts_with_an_empty_world(
    world: _World,
) -> None:
    assert world.scene.container is not None
    manager = world.scene.container.get(SceneManager)
    manager.register(Scene("menu"))
    world.scene.use_physics(Vector2(0, 0))
    first = world.scene.physics_engine
    manager.switch_to("menu")
    manager.switch_to(world.scene.name)

    assert world.scene.physics_engine is not first


# -- Loading ------------------------------------------------------------------


def test_a_map_edited_on_disk_is_shown_and_collided_with_live(
    world: _World, tmp_path: Path
) -> None:
    path = _write(tmp_path, _layer([[1, 0]]))
    level, _ = _show(world.scene, path)
    level.add_component(TileCollision())
    world.scene.use_physics(Vector2(0, 0))
    _run(world.scene, 1)
    assert _pixel(world.shoot(), 12, 4) == (0, 0, 0)

    _write(tmp_path, _layer([[0, 1]]))
    assert world.scene.container is not None
    world.scene.container.get(ResourceManager).reload(path)
    world.scene.event_dispatcher.dispatch(ResourceReloaded(path))
    _run(world.scene, 1)

    assert _pixel(world.shoot(), 12, 4) == RED
    assert world.scene.physics_engine.point_query(Vector2(12, 4)) == ["level"]
    assert world.scene.physics_engine.point_query(Vector2(4, 4)) == []


def test_a_saved_scene_brings_its_map_back(world: _World, tmp_path: Path) -> None:
    scene = world.scene
    assert scene.container is not None
    level, _ = _show(scene, _write(tmp_path, _layer([[1]])), z_index=-7.0)
    level.add_component(TileCollision(layers=("ground",)))
    resources = scene.container.get(ResourceManager)
    serializer = SceneSerializer(
        PersistenceManager(FileStorageBackend(str(tmp_path / "saves"))),
        component_registry=scene.container.get(ComponentRegistry),
        texture_resolver=lambda path: resources.load(path, Resource),
    )
    assert serializer.save_scene(scene, "slot")
    scene.entity_manager.clear()
    assert serializer.load_scene(scene, "slot")

    loaded = scene.entity_manager.get_entity("level")
    assert loaded is not None
    view = loaded.get_component(TilemapView)
    assert view.tilemap.layers["ground"].get_tile((0, 0)) == 1
    assert view.z_index == -7.0
    assert tuple(loaded.get_component(TileCollision).layers or ()) == ("ground",)


def test_a_map_drawn_from_a_missing_image_says_which(
    world: _World, tmp_path: Path
) -> None:
    path = _write(tmp_path, _layer([[1]]))
    (tmp_path / "tiles.png").unlink()
    _show(world.scene, path)

    with pytest.raises(Exception, match=r"tiles\.png"):
        world.shoot()


def test_a_turned_map_is_refused(world: _World, tmp_path: Path) -> None:
    level, _ = _show(world.scene, _write(tmp_path, _layer([[1]])))
    level.get_component(Transform).rotation = math.pi / 4

    with pytest.raises(ValueError, match="turned or scaled"):
        world.shoot()
