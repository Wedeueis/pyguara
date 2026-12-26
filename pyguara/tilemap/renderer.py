"""Draw a `Tilemap`: tiles baked into chunk textures, a quad per chunk.

A chunk is baked the first time it comes into view and again when a tile
in it changes, so a frame costs a handful of quads however many tiles are
on screen. Tiles inside a chunk share one texture, so nothing shows
between them at a fractional zoom. Animated tiles are drawn on top, each
as itself.
"""

from __future__ import annotations

import math
from collections import OrderedDict
from collections.abc import Callable, Iterable
from functools import partial
from typing import Any
from weakref import WeakKeyDictionary

import numpy as np
from numpy.typing import NDArray

from pyguara.common.grid import Cell
from pyguara.common.types import Rect, Vector2
from pyguara.graphics.components.camera import Camera2D
from pyguara.graphics.pipeline.render_system import RenderSystem
from pyguara.graphics.pipeline.viewport import Viewport
from pyguara.graphics.protocols import TextureFactory
from pyguara.graphics.types import RenderBatch
from pyguara.resources.manager import ResourceManager
from pyguara.resources.types import Texture
from pyguara.tilemap.components import TilemapView
from pyguara.tilemap.layer import (
    CHUNK_TILES,
    EMPTY_GID,
    FLIP_DIAGONAL,
    FLIP_HORIZONTAL,
    FLIP_VERTICAL,
    TileLayer,
)
from pyguara.tilemap.tilemap import Tilemap

Pixels = NDArray[np.uint8]

_SPARE_CHUNKS = 32
"""How many chunks a layer keeps beyond the ones on screen."""


class _Art:
    """The pictures of one map's tiles, as arrays to copy from."""

    def __init__(self, tilemap: Tilemap, resources: ResourceManager) -> None:
        """Load every image the map's tilesets name.

        Raises:
            ResourceLoadError: If one of them does not load.
            TypeError: If one loads without pixels to read.
        """
        self.tilemap = tilemap
        self.revision = resources.revision
        paths = {t.image.path for t in tilemap.tilesets if t.image is not None}
        for tileset in tilemap.tilesets:
            paths.update(path for path, _ in tileset.tile_images.values())
        self.textures: dict[str, Texture] = {
            path: resources.load(path, Texture)  # type: ignore[type-abstract]
            for path in sorted(paths)
        }
        self.smooth = any(getattr(t, "smooth", False) for t in self.textures.values())
        self._sheets: dict[str, Pixels] = {}
        self._tiles: dict[tuple[int, int], Pixels | None] = {}

        tallest, widest = tilemap.tile_height, tilemap.tile_width
        for tileset in tilemap.tilesets:
            if tileset.image is not None:
                widest = max(widest, tileset.image.tile_width)
                tallest = max(tallest, tileset.image.tile_height)
            for path, part in tileset.tile_images.values():
                texture = self.textures[path]
                widest = max(widest, part.width if part else texture.width)
                tallest = max(tallest, part.height if part else texture.height)
        self._widest, self._tallest = widest, tallest

    def reach(self, layer: TileLayer) -> tuple[int, int]:
        """Return how far a layer's tiles reach past their cells, in pixels.

        A tile larger than a cell stands on the cell's bottom left and
        reaches over its neighbours, past the edge of its chunk.

        Returns:
            How far above, and how far to the right.
        """
        widest, tallest = self._widest, self._tallest
        if layer.has_turned:
            widest = tallest = max(widest, tallest)
        return tallest - self.tilemap.tile_height, widest - self.tilemap.tile_width

    def is_current(self, resources: ResourceManager) -> bool:
        """Whether no image has been reloaded since these were read."""
        if self.revision != resources.revision:
            for path, texture in self.textures.items():
                if resources.load(path, Texture) is not texture:  # type: ignore[type-abstract]
                    return False
            self.revision = resources.revision
        return True

    def place(self, gid: int) -> tuple[Texture, Rect] | None:
        """Return the texture and rectangle a tile is cut from, or None if blank."""
        tileset = self.tilemap.tileset_for(gid)
        if tileset is None:
            return None
        found = tileset.picture(gid - tileset.first_gid)
        if found is None:
            return None
        path, part = found
        texture = self.textures[path]
        return texture, part or Rect(0, 0, texture.width, texture.height)

    def tile(self, gid: int, orientation: int) -> Pixels | None:
        """Return a tile's pixels, mirrored as asked, or None if it is blank."""
        key = gid, orientation
        if key not in self._tiles:
            self._tiles[key] = self._cut(gid, orientation)
        return self._tiles[key]

    def _cut(self, gid: int, orientation: int) -> Pixels | None:
        place = self.place(gid)
        if place is None:
            return None
        texture, rect = place
        sheet = self._sheets.get(texture.path)
        if sheet is None:
            data = texture.read_rgba()
            if data is None:
                raise TypeError(
                    f"'{texture.path}' has no pixels to read, so a tilemap "
                    f"cannot be drawn from it"
                )
            sheet = np.frombuffer(data, np.uint8).reshape(
                texture.height, texture.width, 4
            )
            self._sheets[texture.path] = sheet
        tile = sheet[rect.y : rect.y + rect.height, rect.x : rect.x + rect.width]
        if tile.shape[:2] != (rect.height, rect.width):
            raise ValueError(
                f"tile {gid} is at {rect} of '{texture.path}', which is only "
                f"{texture.width}x{texture.height}"
            )
        if orientation & FLIP_DIAGONAL:
            tile = tile.transpose(1, 0, 2)
        if orientation & FLIP_HORIZONTAL:
            tile = tile[:, ::-1]
        if orientation & FLIP_VERTICAL:
            tile = tile[::-1]
        return tile if tile[..., 3].any() else None


class _Chunk:
    """One baked square of a layer: its picture, and the tiles that move."""

    __slots__ = ("animated", "over", "revision", "texture")

    def __init__(
        self,
        revision: int,
        texture: Texture | None,
        over: int,
        animated: list[tuple[Cell, int]],
    ) -> None:
        self.revision = revision
        self.texture = texture
        # Pixels of the picture above the chunk's first row of cells.
        self.over = over
        self.animated = animated


class TilemapRenderer:
    """Bakes and draws the maps of one scene.

    `Scene.render` uses it for every `TilemapView`; a scene that draws for
    itself calls `submit` before it flushes its render system.
    """

    def __init__(
        self,
        resources: ResourceManager,
        textures: TextureFactory,
        hold: Callable[[str], object] | None = None,
    ) -> None:
        """Draw maps with images from `resources`.

        Args:
            resources: Loads the tilesets' images.
            textures: Makes the chunks' textures.
            hold: Called with each image's path, to keep it in memory;
                `Scene.load`.
        """
        self._resources = resources
        self._hold = hold
        self._factory = textures
        self._art: WeakKeyDictionary[Tilemap, _Art] = WeakKeyDictionary()
        self._chunks: WeakKeyDictionary[TileLayer, OrderedDict[Cell, _Chunk]] = (
            WeakKeyDictionary()
        )

    def submit(
        self, view: TilemapView, position: Vector2, render_system: RenderSystem
    ) -> None:
        """Queue a map's visible layers for this frame.

        Args:
            view: The map and where in the drawing order it goes.
            position: The world position of the map's top-left corner.
            render_system: What draws the frame.

        Raises:
            ResourceLoadError: If a tileset's image does not load.
        """
        art = self._art.get(view.tilemap)
        if art is None or not art.is_current(self._resources):
            art = self._art[view.tilemap] = _Art(view.tilemap, self._resources)
            if self._hold is not None:
                for path in art.textures:
                    self._hold(path)
            for layer in view.tilemap.layers.values():
                self._chunks.pop(layer, None)
        for name, layer in view.tilemap.layers.items():
            if not layer.visible or layer.opacity <= 0.0:
                continue
            target = view.layers.get(name)
            if target is None:
                target = int(layer.properties.get("render_layer", view.layer))
            render_system.submit_batches(
                partial(self._batches, art, layer, position, view.elapsed),
                layer=target,
                z_index=view.z_index,
            )

    def _batches(
        self,
        art: _Art,
        layer: TileLayer,
        position: Vector2,
        elapsed: float,
        camera: Camera2D,
        viewport: Viewport,
    ) -> Iterable[RenderBatch]:
        """Build the frame's batches for one layer.

        They are placed for a camera that is not turned; the render system
        turns them with the rest of the frame.
        """
        tilemap = art.tilemap
        eye, view = camera.position, camera.get_view_bounds(viewport)
        zoom, screen = camera.zoom, camera.screen_offset(viewport)
        base = (
            position
            + layer.offset
            + Vector2(
                eye.x * (1.0 - layer.parallax.x) + layer.origin[0] * tilemap.tile_width,
                eye.y * (1.0 - layer.parallax.y)
                + layer.origin[1] * tilemap.tile_height,
            )
        )
        wide = CHUNK_TILES * tilemap.tile_width
        high = CHUNK_TILES * tilemap.tile_height
        # A pixel of slack: the bounds are whole pixels, the camera is not.
        left, top = view.x - 1 - base.x, view.y - 1 - base.y
        right, bottom = left + view.width + 2, top + view.height + 2
        over, beside = art.reach(layer)
        columns = range(
            max(0, math.floor((left - beside) / wide)),
            min(math.ceil(layer.width / CHUNK_TILES), math.floor(right / wide) + 1),
        )
        rows = range(
            max(0, math.floor(top / high)),
            min(
                math.ceil(layer.height / CHUNK_TILES),
                math.floor((bottom + over) / high) + 1,
            ),
        )

        baked = self._chunks.setdefault(layer, OrderedDict())
        tint = _tint(layer)
        batches: list[RenderBatch] = []
        moving: dict[Texture, RenderBatch] = {}
        for row in rows:
            for column in columns:
                chunk = self._chunk(art, layer, baked, (column, row))
                if chunk.texture is not None:
                    texture = chunk.texture
                    x = base.x + column * wide + texture.width / 2
                    y = base.y + row * high - chunk.over + texture.height / 2
                    batches.append(
                        RenderBatch(
                            texture=texture,
                            destinations=[(x * zoom + screen.x, y * zoom + screen.y)],
                            colors=[tint] if tint else [],
                            colors_enabled=tint is not None,
                            centered=True,
                            zoom=zoom,
                        )
                    )
                for cell, gid in chunk.animated:
                    self._animate(
                        art, layer, cell, gid, elapsed, base, zoom, screen, tint, moving
                    )

        spare = len(baked) - len(rows) * len(columns) - _SPARE_CHUNKS
        for _ in range(spare):
            baked.popitem(last=False)
        return [*batches, *moving.values()]

    def _animate(
        self,
        art: _Art,
        layer: TileLayer,
        cell: Cell,
        gid: int,
        elapsed: float,
        base: Vector2,
        zoom: float,
        screen: Vector2,
        tint: tuple[int, int, int, int] | None,
        moving: dict[Texture, RenderBatch],
    ) -> None:
        """Add an animated tile's present frame to its texture's batch."""
        tilemap = art.tilemap
        tileset = tilemap.tileset_for(gid)
        assert tileset is not None
        shown = tileset.first_gid + tileset.frame_at(gid - tileset.first_gid, elapsed)
        place = art.place(shown)
        if place is None:
            return
        texture, rect = place
        batch = moving.get(texture)
        if batch is None:
            batch = moving[texture] = RenderBatch(
                texture=texture,
                destinations=[],
                transforms_enabled=True,
                colors_enabled=tint is not None,
                source_rects_enabled=True,
                centered=True,
                zoom=zoom,
            )
        orientation = layer.orientation(
            (cell[0] + layer.origin[0], cell[1] + layer.origin[1])
        )
        across = -1.0 if orientation & FLIP_HORIZONTAL else 1.0
        down = -1.0 if orientation & FLIP_VERTICAL else 1.0
        width, height = rect.width, rect.height
        turn, scale = 0.0, (across, down)
        if orientation & FLIP_DIAGONAL:
            # Swapping rows and columns is a mirror and a quarter turn.
            turn, scale = 90.0, (down, -across)
            width, height = height, width
        x = base.x + cell[0] * tilemap.tile_width + width / 2
        y = base.y + (cell[1] + 1) * tilemap.tile_height - height / 2
        batch.destinations.append((x * zoom + screen.x, y * zoom + screen.y))
        batch.rotations.append(turn)
        batch.scales.append(scale)
        batch.source_rects.append(rect)
        if tint is not None:
            batch.colors.append(tint)

    def _chunk(
        self,
        art: _Art,
        layer: TileLayer,
        baked: OrderedDict[Cell, _Chunk],
        at: Cell,
    ) -> _Chunk:
        """Return a chunk, baking it if it is new or has changed."""
        revision = layer.chunk_revision(at)
        chunk = baked.get(at)
        if chunk is None or chunk.revision != revision:
            chunk = baked[at] = self._bake(art, layer, at, revision)
        baked.move_to_end(at)
        return chunk

    def _bake(self, art: _Art, layer: TileLayer, at: Cell, revision: int) -> _Chunk:
        """Copy a chunk's still tiles into one picture, and list the others."""
        tilemap = art.tilemap
        cell_w, cell_h = tilemap.tile_width, tilemap.tile_height
        over, beside = art.reach(layer)
        first_x, first_y = at[0] * CHUNK_TILES, at[1] * CHUNK_TILES
        across = min(CHUNK_TILES, layer.width - first_x)
        down = min(CHUNK_TILES, layer.height - first_y)
        picture: Pixels | None = None
        animated: list[tuple[Cell, int]] = []
        for y in range(down):
            for x in range(across):
                cell = first_x + x, first_y + y
                placed = cell[0] + layer.origin[0], cell[1] + layer.origin[1]
                gid = layer.get_tile(placed)
                if gid == EMPTY_GID:
                    continue
                tileset = tilemap.tileset_for(gid)
                if tileset is not None and tileset.animations.get(
                    gid - tileset.first_gid
                ):
                    animated.append((cell, gid))
                    continue
                tile = art.tile(gid, layer.orientation(placed))
                if tile is None:
                    continue
                if picture is None:
                    picture = np.zeros(
                        (down * cell_h + over, across * cell_w + beside, 4),
                        np.uint8,
                    )
                height, width = tile.shape[:2]
                bottom = over + (y + 1) * cell_h
                target = picture[
                    bottom - height : bottom, x * cell_w : x * cell_w + width
                ]
                # A larger tile may have reached into this cell already.
                if (over or beside) and target[..., 3].any():
                    _draw_over(target, tile)
                else:
                    target[:] = tile
        texture: Texture | None = None
        if picture is not None:
            texture = self._factory.create_from_bytes(
                f"{tilemap.path}[{at[0]},{at[1]}]",
                picture.tobytes(),
                picture.shape[1],
                picture.shape[0],
            )
            if art.smooth:
                made: Any = texture
                made.smooth = True
        return _Chunk(revision, texture, over, animated)


def _tint(layer: TileLayer) -> tuple[int, int, int, int] | None:
    """Return the colour a layer's tiles are multiplied by, or None for white."""
    tint = layer.tint
    color = (tint.r, tint.g, tint.b, round(tint.a * min(1.0, layer.opacity)))
    return None if color == (255, 255, 255, 255) else color


def _draw_over(target: Pixels, tile: Pixels) -> None:
    """Draw a tile over pixels that may already hold its neighbour's."""
    alpha = tile[..., 3:4].astype(np.float32) / 255.0
    under = target[..., 3:4].astype(np.float32) / 255.0 * (1.0 - alpha)
    total = alpha + under
    colour = tile[..., :3] * alpha + target[..., :3] * under
    np.divide(colour, total, out=colour, where=total > 0.0)
    target[..., :3] = np.rint(colour)
    target[..., 3:4] = np.rint(total * 255.0)
