"""The Tiled map module 6 ships, and the contract between it and the game.

`examples/tilemap_authoring/assets/cerrado_cave.tmx` is meant to be opened in
Tiled and edited. These tests are what makes that safe: they pin the three
custom properties the scene reads, so a re-save that drops them fails here
rather than showing up as a level with no walls.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from examples.tilemap_authoring.scenes import (
    MAP_PATH,
    MARKER_LAYER,
    TERRAIN_LAYER,
)
from pyguara.config.manager import ConfigManager
from pyguara.events.dispatcher import EventDispatcher
from pyguara.tilemap import EMPTY_GID, load_tmx


@pytest.fixture(scope="module")
def tilemap():
    return load_tmx(MAP_PATH)


def _tiles(tilemap, name=TERRAIN_LAYER):
    """Every non-empty (cell, gid) in a layer."""
    layer = tilemap.layers[name]
    return [
        ((x, y), layer.get_tile((x, y)))
        for y in range(layer.height)
        for x in range(layer.width)
        if layer.get_tile((x, y)) != EMPTY_GID
    ]


def test_the_checked_in_map_loads():
    assert MAP_PATH.exists()
    assert load_tmx(MAP_PATH).tile_size == 32


def test_it_has_the_layer_the_scene_reads_by_name(tilemap):
    """Named, not indexed: a map with a second decorative layer should not
    shift what the game reads."""
    assert TERRAIN_LAYER in tilemap.layers


def test_the_map_fills_the_window_the_module_opens(tilemap):
    layer = tilemap.layers[TERRAIN_LAYER]

    assert layer.width * tilemap.tile_size == 800
    assert layer.height * tilemap.tile_size == 576


def test_every_tile_carries_a_kind(tilemap):
    """`kind` is what the scene maps to a colour, and what a game with a
    tileset image would map to a source rect."""
    for cell, gid in _tiles(tilemap):
        assert tilemap.properties_for(gid).get("kind"), (
            f"tile at {cell} (gid {gid}) has no 'kind' property"
        )


def test_every_tile_has_a_picture(tilemap):
    """The map names its tileset's image, and every tile used is on it."""
    for _, gid in _tiles(tilemap):
        image, rect = tilemap.tileset_for(gid).picture(gid)
        assert Path(image).is_file()
        assert (rect.width, rect.height) == (32, 32)


def test_the_map_has_walls_and_room_between_them(tilemap):
    """A map where everything is solid, or nothing is, would pass every
    other test here and be unplayable."""
    layer = tilemap.layers[TERRAIN_LAYER]
    solid = [
        gid for _, gid in _tiles(tilemap) if tilemap.properties_for(gid).get("solid")
    ]

    assert 0 < len(solid) < layer.width * layer.height / 2


def test_the_spawn_marker_is_present_and_not_solid(tilemap):
    """A solid spawn tile would wall the player into the geometry."""
    markers = [
        cell
        for cell, gid in _tiles(tilemap, MARKER_LAYER)
        if tilemap.properties_for(gid).get("spawn")
    ]

    assert len(markers) == 1
    gid = tilemap.layers[MARKER_LAYER].get_tile(markers[0])
    assert not tilemap.properties_for(gid).get("solid")
    assert not tilemap.layers[MARKER_LAYER].visible


def test_hazard_tiles_carry_a_damage_value(tilemap):
    hazards = [
        gid for _, gid in _tiles(tilemap) if tilemap.properties_for(gid).get("damage")
    ]

    assert hazards
    assert all(
        isinstance(tilemap.properties_for(gid)["damage"], int) for gid in hazards
    )


def test_collision_merging_is_doing_real_work(tilemap):
    """The lesson of the module: a per-tile collider is the obvious first
    implementation and how a tile game ends up with a physics step it
    cannot afford."""
    solid_tiles = sum(
        1 for _, gid in _tiles(tilemap) if tilemap.properties_for(gid).get("solid")
    )
    rects = tilemap.collision_rects(TERRAIN_LAYER)

    assert solid_tiles > 100
    assert len(rects) < solid_tiles / 10


def test_the_merged_rects_cover_exactly_the_solid_area(tilemap):
    """Merging that lost a tile would be a hole in the floor."""
    size = tilemap.tile_size
    solid_tiles = sum(
        1 for _, gid in _tiles(tilemap) if tilemap.properties_for(gid).get("solid")
    )

    covered = sum(
        rect.width * rect.height for rect in tilemap.collision_rects(TERRAIN_LAYER)
    )

    assert covered == solid_tiles * size * size


def test_the_player_lands_on_the_terrain():
    """End to end: the map's geometry really does reach the physics world."""
    from examples.tilemap_authoring.scenes import TilemapScene
    from pyguara.application.bootstrap import create_headless_application
    from pyguara.common.types import Vector2
    from pyguara.scene.manager import SceneManager

    app = create_headless_application()
    try:
        app.container.get(ConfigManager).config.physics.gravity_y = 900.0
        manager = app.container.get(SceneManager)
        scene = TilemapScene(app.container.get(EventDispatcher))
        manager.register(scene)
        manager.switch_to(scene.name)
        for _ in range(120):
            scene.system_manager.update(1 / 60)

        # The grass under the marker is at row 13; the body is 24 tall.
        assert scene._player.transform.position.y == pytest.approx(
            13 * 32 - 12, abs=0.5
        )
        assert scene.physics_engine.point_query(Vector2(16, 16)) == ["level"]
    finally:
        app.shutdown()


def test_the_player_spawns_at_the_marker():
    from examples.tilemap_authoring.scenes import TilemapScene
    from pyguara.application.bootstrap import create_headless_application

    app = create_headless_application()
    try:
        scene = TilemapScene(app.container.get(EventDispatcher))
        scene.resolve_dependencies(app.container)
        scene.on_enter()

        assert scene.tilemap is not None
        assert scene._player is not None
        marker = next(iter(scene._cells_with(scene.tilemap, "spawn", MARKER_LAYER)))
        size = scene.tilemap.tile_size
        position = scene._player.transform.position

        assert position.x == pytest.approx(marker[0] * size + size / 2)
        assert position.y == pytest.approx(marker[1] * size + size / 2)
        scene.on_exit()
    finally:
        app.shutdown()
