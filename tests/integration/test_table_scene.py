"""A table in a scene: what is drawn, on both renderers, and one row alone."""

from __future__ import annotations

import enum
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from pyguara.columnar import Table, TableView, adopt, atlas_frames, promote
from pyguara.columnar.view import _batches
from pyguara.common.components import Transform
from pyguara.common.types import Color, Rect, Vector2
from pyguara.ecs.component import BaseComponent
from pyguara.graphics.components.sprite import Sprite
from pyguara.graphics.types import RowBatch
from pyguara.persistence.manager import PersistenceManager
from pyguara.persistence.storage import FileStorageBackend
from pyguara.resources.atlas import Atlas, AtlasRegion
from pyguara.scene.base import Scene
from pyguara.scene.manager import SceneManager
from pyguara.scene.serializer import SceneSerializer
from tests.integration.test_default_path import HEIGHT, WIDTH, _World, world

__all__ = ["world"]

DT = 1 / 60
RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)


@dataclass
class Plain(BaseComponent):
    position: Vector2


@dataclass
class Leaf(BaseComponent):
    """A row with every field a view draws by."""

    position: Vector2
    previous_position: Vector2 = field(default_factory=Vector2.zero)
    rotation: float = 0.0
    scale: Vector2 = field(default_factory=lambda: Vector2(1.0, 1.0))
    frame: int = 0
    color: Color = field(default_factory=lambda: Color(255, 255, 255))
    flip_x: bool = False
    flip_y: bool = False
    visible: bool = True
    weight: float = 1.0


def _show(scene: Scene, table: Table[Any], *frames: Any, **how: Any) -> TableView:
    view = TableView(table, frames, **how)
    scene.entity_manager.create_entity().add_component(view)
    return view


def _scatter(seed: int = 3, rows: int = 60) -> Table[Leaf]:
    rng = np.random.default_rng(seed)
    table = Table(Leaf)
    table.spawn(
        rows,
        position=rng.uniform((-20, -20), (WIDTH + 20, HEIGHT + 20), (rows, 2)),
        rotation=rng.choice([0.0, math.pi / 2, 0.7, -2.0], rows),
        scale=rng.choice([0.5, 1.0, 1.75], (rows, 2)),
        frame=rng.integers(0, 2, rows),
        color=rng.integers(0, 256, (rows, 4)),
        flip_x=rng.random(rows) < 0.5,
        flip_y=rng.random(rows) < 0.5,
        visible=rng.random(rows) < 0.8,
    )
    return table


def _as_sprites(scene: Scene, table: Table[Leaf], textures: Any, **how: Any) -> None:
    """Put the same picture in the scene as entities, a texture at a time."""
    rows = [table.get(int(row_id)) for row_id in table.ids]
    for leaf in rows if how.get("y_sort") else sorted(rows, key=lambda r: r.frame):
        entity = scene.entity_manager.create_entity()
        entity.add_component(Transform(position=leaf.position, rotation=leaf.rotation))
        entity.add_component(
            Sprite(
                texture=textures[leaf.frame],
                scale=leaf.scale,
                color=leaf.color,
                flip_x=leaf.flip_x,
                flip_y=leaf.flip_y,
                visible=leaf.visible,
                **how,
            )
        )


@pytest.mark.parametrize("how", [{}, {"y_sort": True}, {"additive": True}])
@pytest.mark.parametrize(("zoom", "turn"), [(1.0, 0.0), (1.6, 0.0), (0.8, 0.5)])
def test_it_draws_what_the_same_sprites_draw(
    world: _World, zoom: float, turn: float, how: dict[str, Any]
) -> None:
    scene = world.scene
    scene.camera.zoom, scene.camera.rotation = zoom, turn
    scene.render_alpha = 1.0
    textures = (world.sprite(14, 10, half=True), world.sprite(9, 9))
    table = _scatter()
    _as_sprites(scene, table, textures, **how)
    expected = world.shoot()
    assert len(np.unique(expected.reshape(-1, 3), axis=0)) > 20, "nearly empty"

    scene.entity_manager.clear()
    _show(scene, table, *textures, **how)
    assert np.array_equal(world.shoot(), expected)


def test_rows_taken_whole_are_the_ones_given_as_lists(wgpu_frame: Any) -> None:
    """`table_rows` and `sprites` make the same instances of the same rows."""
    from pyguara.graphics.backends.wgpu import WgpuRenderer
    from pyguara.graphics.backends.wgpu.textures import ImageTexture
    from pyguara.graphics.components.camera import Camera2D
    from pyguara.graphics.pipeline.render_system import RenderSystem

    pages = [ImageTexture(name, b"\xff" * 16 * 16 * 4, 16, 16) for name in "ab"]
    part = AtlasRegion("part", Rect(2, 3, 5, 7), (12, 12), offset=(1, 4))
    taken: list[bytes] = []
    for as_lists in (False, True):
        frame = wgpu_frame(WIDTH, HEIGHT)
        renderer = WgpuRenderer(frame)
        system = RenderSystem(renderer)
        system._takes_rows = not as_lists
        camera = Camera2D(WIDTH, HEIGHT)
        camera.position, camera.zoom = Vector2(70, 50), 1.3
        camera.rotation = 0.2
        scene = Scene("rows")
        scene.camera, scene.render_system = camera, system
        _show(scene, _scatter(rows=400), (pages[0], part), pages[1])
        scene.render(renderer, None)  # type: ignore[arg-type]
        taken.append(bytes(frame.gpu.pending_instance_bytes()))
    assert taken[0] == taken[1] and len(taken[0]) > 1000


def test_a_view_takes_its_place_among_sprites(world: _World) -> None:
    table = Table(Leaf)
    table.spawn(1, position=(20, 20), color=(*GREEN, 255))
    _show(world.scene, table, world.sprite(10, 10), layer=1, z_index=5)
    for layer, z_index, at, color in ((1, 4, 16, RED), (1, 6, 24, BLUE)):
        entity = world.scene.entity_manager.create_entity()
        entity.add_component(Transform(position=Vector2(at, 20)))
        entity.add_component(
            Sprite(
                texture=world.sprite(10, 10),
                layer=layer,
                z_index=z_index,
                color=Color(*color),
            )
        )
    shot = world.shoot()
    assert tuple(shot[20, 13]) == RED
    assert tuple(shot[20, 17]) == GREEN, "over the sprite below it"
    assert tuple(shot[20, 22]) == BLUE, "under the sprite above it"


def test_a_trimmed_region_is_where_the_whole_image_had_it(world: _World) -> None:
    page = world.sprite(20, 10, half=True)
    # The red half, cut from the left third of an image 30 wide.
    red = AtlasRegion("red", Rect(10, 0, 10, 10), (30, 10), offset=(0, 0))
    atlas = Atlas(page, {"red": red})
    table = Table(Leaf)
    table.spawn(1, position=(50, 50))
    table.spawn(1, position=(100, 50), flip_x=True)
    table.spawn(1, position=(50, 90), rotation=math.pi / 2)
    _show(world.scene, table, *atlas_frames(atlas, "red"))
    shot = world.shoot()
    ys, xs = np.nonzero((shot == RED).all(axis=2))
    assert set(zip(xs[ys == 50].tolist(), ys[ys == 50].tolist(), strict=True)) == {
        (x, 50) for x in (*range(35, 45), *range(105, 115))
    }
    assert ys[ys > 60].min() == 75 and ys[ys > 60].max() == 84


@pytest.mark.parametrize("turn", [0.0, 0.5])
def test_a_region_on_its_side_is_drawn_as_a_sprite_draws_it(
    world: _World, turn: float
) -> None:
    page = world.sprite(20, 14, half=True)
    regions = {
        "side": AtlasRegion("side", Rect(4, 1, 13, 9), (16, 20), (3, 5), rotated=True),
        "up": AtlasRegion("up", Rect(2, 0, 17, 9), (17, 9)),
    }
    atlas = Atlas(page, regions)
    scene, table = world.scene, _scatter()
    scene.camera.rotation = turn
    scene.render_alpha = 1.0
    # In the table's order: all its rows are on one page.
    _as_sprites(scene, table, [atlas.image("side"), atlas.image("up")], y_sort=True)
    expected = world.shoot()
    scene.entity_manager.clear()
    _show(scene, table, *atlas_frames(atlas, "side", "up"), y_sort=True)
    assert np.array_equal(world.shoot(), expected)


def test_atlas_frames_lists_a_spritesheet_in_order(world: _World) -> None:
    page = world.sprite(20, 10)
    regions = {n: AtlasRegion(n, Rect(0, 0, 5, 5), (5, 5)) for n in ("b", "a", "one")}
    atlas = Atlas(page, regions, sequences={"walk": ["b", "a"]})
    named = [frame[1].name for frame in atlas_frames(atlas, "one", "walk")]  # type: ignore[index]
    assert named == ["one", "b", "a"]
    with pytest.raises(KeyError, match="run"):
        atlas_frames(atlas, "run")


def test_rows_out_of_view_are_not_drawn() -> None:
    from pyguara.graphics.components.camera import Camera2D
    from pyguara.graphics.pipeline.render_system import RenderSystem

    class _Records:
        width, height = WIDTH, HEIGHT

        def __init__(self) -> None:
            self.rows = 0

        def render_rows(self, batch: RowBatch) -> None:
            self.rows += len(batch.as_render_batch(1.0).destinations)

        def __getattr__(self, name: str) -> Any:
            return lambda *_: None

    class _Image:
        width = height = 10

    drawn = {}
    for cull in (True, False):
        backend = _Records()
        scene = Scene("cull")
        scene.camera = Camera2D(WIDTH, HEIGHT)
        scene.camera.position = Vector2(WIDTH / 2, HEIGHT / 2)
        scene.render_system = RenderSystem(backend)  # type: ignore[arg-type]
        table = Table(Plain)
        table.spawn(4, position=[(50, 50), (-6, 50), (-60, 50), (50, 900)])
        _show(scene, table, _Image(), cull=cull)
        scene.render(backend, None)  # type: ignore[arg-type]
        drawn[cull] = backend.rows
    assert drawn == {True: 2, False: 4}


def test_a_row_is_drawn_between_two_steps(world: _World) -> None:
    table = Table(Leaf)
    table.spawn(1, position=(20, 50))
    _show(world.scene, table, world.sprite(4, 4))
    assert world.scene.container is not None
    manager = world.scene.container.get(SceneManager)

    def fly(dt: float) -> None:
        table["position"][:, 0] += 40.0

    world.scene.fixed_update = fly  # type: ignore[method-assign]
    manager.fixed_update(DT)
    table.spawn(1, position=(100, 50))
    middles = {}
    for alpha in (0.0, 0.5, 1.0):
        world.scene.render_alpha = alpha
        xs = np.nonzero(world.shoot()[50].any(axis=1))[0]
        middles[alpha] = xs[xs < 90].mean() + 0.5, xs[xs >= 90].mean() + 0.5
    assert middles == {0.0: (20, 100), 0.5: (40, 100), 1.0: (60, 100)}


def test_what_cannot_be_drawn_says_why(world: _World) -> None:
    @dataclass
    class Tinted:
        position: Vector2
        color: int = 0

    @dataclass
    class Nowhere:
        life: float = 0.0

    image = world.sprite()
    with pytest.raises(ValueError, match="at least one frame"):
        TableView(Table(Plain), [])
    with pytest.raises(TypeError, match=r"Tinted\.color .* must be a Color"):
        TableView(Table(Tinted), [image])
    with pytest.raises(ValueError, match="Nowhere has no `position`"):
        TableView(Table(Nowhere), [image])

    table = Table(Leaf)
    table.spawn(2, position=(5, 5))
    _show(world.scene, table, image)
    table["frame"][1] = 1
    with pytest.raises(ValueError, match="row 1 shows frame 1, and the view has 1"):
        world.shoot()
    table["frame"][1] = 0
    table["position"][1, 0] = np.nan
    with pytest.raises(ValueError, match="row 1 cannot be drawn"):
        world.shoot()
    table["visible"][1] = False
    world.shoot()


def test_a_view_on_an_entity_that_moves_is_refused(world: _World) -> None:
    table = Table(Plain)
    table.spawn(1, position=(5, 5))
    entity = world.scene.entity_manager.create_entity()
    entity.add_component(TableView(table, [world.sprite()]))
    entity.add_component(Transform())
    with pytest.raises(ValueError, match="remove the entity's Transform"):
        world.shoot()


def test_a_promoted_row_looks_the_same_and_comes_back(world: _World) -> None:
    scene, textures = world.scene, (world.sprite(14, 10, half=True), world.sprite(9, 9))
    table = Table(Leaf)
    table.spawn(1, position=(10, 10), weight=1.0)
    (chosen,) = table.spawn(
        1,
        position=(80, 60),
        rotation=math.pi / 2,
        scale=(1.5, 2.0),
        color=(200, 100, 50, 255),
        flip_x=True,
        weight=7.0,
    ).tolist()
    view = _show(scene, table, *textures, layer=3, scale=Vector2(2.0, 1.0))
    as_a_row = world.shoot()

    entity = promote(view, chosen, scene.entity_manager)
    assert len(table) == 1 and not table.alive(chosen)[0]
    assert np.array_equal(world.shoot(), as_a_row)
    assert entity.get_component(Leaf).weight == 7.0
    assert entity.get_component(Transform).interpolate

    entity.get_component(Transform).position = Vector2(90, 60)
    entity.get_component(Leaf).weight = 8.0
    row_id = adopt(view, scene.entity_manager, entity.id)
    scene.entity_manager.flush_pending_removals()
    assert scene.entity_manager.get_entity(entity.id) is None
    back = table.get(row_id)
    assert (back.position, back.previous_position) == (Vector2(90, 60),) * 2
    assert (back.weight, back.flip_x) == (8.0, True)
    assert back.rotation == pytest.approx(math.pi / 2)
    # Below the row that stayed: the same picture, ten pixels on.
    assert np.array_equal(world.shoot()[30:, 10:], as_a_row[30:, :-10])


def test_a_row_that_cannot_be_promoted_stays(world: _World) -> None:
    @dataclass
    class Bare:
        position: Vector2

    manager = world.scene.entity_manager
    page, bare = world.sprite(20, 10), Table(Bare)
    (row_id,) = bare.spawn(1, position=(0, 0)).tolist()
    with pytest.raises(TypeError, match="not a BaseComponent"):
        promote(TableView(bare, [page]), row_id, manager)

    plain = Table(Plain)
    (row_id,) = plain.spawn(1, position=(0, 0)).tolist()
    region = AtlasRegion("part", Rect(0, 0, 5, 5), (5, 5))
    view = TableView(plain, [(page, region)])
    with pytest.raises(ValueError, match="region 'part'"):
        promote(view, row_id, manager)
    assert len(bare) == len(plain) == 1
    assert not list(manager.get_all_entities())
    with pytest.raises(KeyError, match="no entity 'x'"):
        adopt(view, manager, "x")
    manager.create_entity("bare").add_component(Transform())
    with pytest.raises(KeyError, match="has no Plain"):
        adopt(view, manager, "bare")


def test_a_saved_scene_leaves_its_tables_out_and_says_so(
    world: _World, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    table = Table(Plain)
    table.spawn(1, position=(5, 5))
    _show(world.scene, table, world.sprite())
    serializer = SceneSerializer(
        PersistenceManager(FileStorageBackend(str(tmp_path / "saves")))
    )
    with caplog.at_level(logging.WARNING):
        assert serializer.save_scene(world.scene, "slot")
    assert "TableView is not saved" in caplog.text


class Pose(enum.IntEnum):
    STAND = 0
    RUN = 1


@dataclass
class Posed:
    position: Vector2
    frame: Pose = Pose.STAND


def test_a_frame_can_be_an_enum(world: _World) -> None:
    table = Table(Posed)
    table.add(Posed(Vector2(20, 20), Pose.RUN))
    small, large = world.sprite(2, 2), world.sprite(10, 10)
    _show(world.scene, table, small, large)
    assert world.shoot()[20, 23].any()

    @dataclass
    class Wrong:
        position: Vector2
        frame: bool = False

    with pytest.raises(TypeError, match="must be a int or IntEnum"):
        TableView(Table(Wrong), [small])


@pytest.mark.parametrize("turn", [0.0, 0.9])
def test_rows_are_left_out_by_the_viewport_drawn_into(turn: float) -> None:
    from pyguara.graphics.components.camera import Camera2D
    from pyguara.graphics.pipeline.viewport import Viewport

    class _Image:
        width = height = 10

    table = Table(Plain)
    table.spawn(3, position=[(0, 0), (240, 0), (0, 240)])
    camera = Camera2D(100, 100)
    camera.position, camera.rotation = Vector2(0, 0), turn
    view = TableView(table, [_Image()])  # type: ignore[list-item]
    drawn = [
        sum(batch.rows.count() for batch in _batches(view, 1.0, camera, viewport))
        for viewport in (Viewport(0, 0, 100, 100), Viewport(0, 0, 500, 500))
    ]
    assert drawn == [1, 3]
