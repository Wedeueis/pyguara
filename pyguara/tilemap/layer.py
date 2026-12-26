"""One layer of a `Tilemap`: a dense grid of global tile ids."""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from typing import Any

from pyguara.common.grid import Cell
from pyguara.common.types import Color, Rect, Vector2
from pyguara.physics.tilemap import merge_tile_rects

EMPTY_GID = 0

FLIP_HORIZONTAL = 4
"""An orientation bit: the tile is mirrored left to right."""

FLIP_VERTICAL = 2
"""An orientation bit: the tile is mirrored top to bottom."""

FLIP_DIAGONAL = 1
"""An orientation bit: rows and columns are swapped, before either mirror."""

CHUNK_TILES = 16
"""The edge, in tiles, of the squares a layer's changes are tracked in."""


class TileLayer:
    """A dense `width` x `height` grid of global tile ids.

    Knows nothing of tilesets or `Tilemap` -- `collision_rects()` takes a
    property lookup as a parameter rather than reaching for one, so this
    stays a plain grid a `Tilemap` composes rather than a piece that
    depends on it.

    Attributes:
        origin: The cell of the grid's top-left tile. `(0, 0)` except in a
            map whose layers have no fixed extent, which may start anywhere.
        visible: Whether to draw it. A hidden layer still collides.
        opacity: From 0, invisible, to 1.
        offset: Where the layer is from the map's corner, in pixels, for the
            picture and for the body a `TileCollision` makes.
        parallax: How far it moves with the camera, per axis: 1 with the
            map, 0 fixed to the screen.
        tint: Multiplied into the tiles when they are drawn.
        properties: The custom properties given to the layer itself.
    """

    def __init__(
        self,
        width: int,
        height: int,
        tiles: list[list[int]] | None = None,
        *,
        orientations: Mapping[Cell, int] | None = None,
        origin: Cell = (0, 0),
        visible: bool = True,
        opacity: float = 1.0,
        offset: Vector2 | None = None,
        parallax: Vector2 | None = None,
        tint: Color | None = None,
        properties: Mapping[str, Any] | None = None,
    ) -> None:
        """Create a layer, optionally seeded with existing tile data.

        Args:
            width: Columns.
            height: Rows.
            tiles: Row-major initial tile ids (`tiles[y][x]`), `EMPTY_GID`
                (0) meaning no tile. Defaults to an all-empty grid; copied
                if given.
            orientations: The `FLIP_*` bits of each mirrored cell.
            origin: The cell of the top-left tile.
            visible: Whether to draw it.
            opacity: From 0 to 1.
            offset: Pixels from the map's corner. Defaults to none.
            parallax: Movement with the camera, per axis. Defaults to `(1, 1)`.
            tint: Multiplied into the tiles. Defaults to white.
            properties: Custom properties of the layer.

        Raises:
            ValueError: If `tiles` is given and does not match `width` x
                `height`.
        """
        self.width = width
        self.height = height
        self.origin = origin
        self.visible = visible
        self.opacity = opacity
        self.offset = offset if offset is not None else Vector2(0, 0)
        self.parallax = parallax if parallax is not None else Vector2(1, 1)
        self.tint = tint if tint is not None else Color(255, 255, 255)
        self.properties: Mapping[str, Any] = properties if properties else {}
        self._orientations = dict(orientations) if orientations else {}
        self._turned = any(o & FLIP_DIAGONAL for o in self._orientations.values())
        if tiles is None:
            self._tiles = [[EMPTY_GID] * width for _ in range(height)]
        else:
            if len(tiles) != height or any(len(row) != width for row in tiles):
                raise ValueError(f"tiles must be {height} rows of {width} columns each")
            self._tiles = [list(row) for row in tiles]
        # The merge, and the tile size it was made for.
        self._collision_rects: tuple[tuple[int, int], list[Rect]] | None = None
        self._revision = 0
        self._chunk_revisions: dict[Cell, int] = {}

    @property
    def revision(self) -> int:
        """How many times a tile has been set, for noticing a change."""
        return self._revision

    @property
    def has_turned(self) -> bool:
        """Whether a tile has ever been turned on its side in this layer.

        Such a tile is as wide as it was tall.
        """
        return self._turned

    def copy(self) -> TileLayer:
        """Return a layer with the same tiles, which changes on its own."""
        twin = copy.copy(self)
        twin._tiles = [list(row) for row in self._tiles]
        twin._orientations = dict(self._orientations)
        twin._chunk_revisions = dict(self._chunk_revisions)
        return twin

    def chunk_revision(self, chunk: Cell) -> int:
        """Return `revision` as of the last change in a chunk.

        Args:
            chunk: The chunk's column and row, `CHUNK_TILES` to a side,
                counted from the grid's top-left tile.
        """
        return self._chunk_revisions.get(chunk, 0)

    def holds(self, cell: Cell) -> bool:
        """Report whether a cell is inside the grid."""
        x, y = cell[0] - self.origin[0], cell[1] - self.origin[1]
        return 0 <= x < self.width and 0 <= y < self.height

    def get_tile(self, cell: Cell) -> int:
        """Return the global tile id at `cell`, or `EMPTY_GID` if none.

        A cell outside the grid has none.
        """
        x, y = cell[0] - self.origin[0], cell[1] - self.origin[1]
        if 0 <= x < self.width and 0 <= y < self.height:
            return self._tiles[y][x]
        return EMPTY_GID

    def orientation(self, cell: Cell) -> int:
        """Return how the tile at `cell` is mirrored, as `FLIP_*` bits."""
        return self._orientations.get(cell, 0)

    def set_tile(self, cell: Cell, gid: int, orientation: int = 0) -> None:
        """Set the global tile id at `cell`.

        The picture and the collision made from this layer follow it.

        Args:
            cell: Where.
            gid: The tile, or `EMPTY_GID` for none.
            orientation: `FLIP_*` bits to mirror it by.

        Raises:
            IndexError: If `cell` is outside the grid.
        """
        if not self.holds(cell):
            raise IndexError(
                f"cell {tuple(cell)} is outside a {self.width}x{self.height} "
                f"layer starting at {tuple(self.origin)}"
            )
        x, y = cell[0] - self.origin[0], cell[1] - self.origin[1]
        self._tiles[y][x] = gid
        if orientation:
            self._orientations[cell] = orientation
            self._turned = self._turned or bool(orientation & FLIP_DIAGONAL)
        else:
            self._orientations.pop(cell, None)
        self._collision_rects = None
        self._revision += 1
        self._chunk_revisions[x // CHUNK_TILES, y // CHUNK_TILES] = self._revision

    def collision_rects(
        self,
        properties_for: Callable[[int], Mapping[str, Any]],
        tile_size: int | tuple[int, int],
    ) -> list[Rect]:
        """Return merged collision rectangles for every tile marked solid.

        Cached until the next `set_tile()` call -- recomputing on every
        query would re-run the merge for a layer that hasn't changed.

        Args:
            properties_for: Resolves a gid to its tile's custom properties;
                a tile is solid iff `properties_for(gid)["solid"]` is
                truthy. Normally `Tilemap.properties_for`.
            tile_size: A tile's `(width, height)` in pixels, or one number
                for a square tile.
        """
        size = (tile_size, tile_size) if isinstance(tile_size, int) else tile_size
        if self._collision_rects is None or self._collision_rects[0] != size:
            self._collision_rects = (
                size,
                self.merged_rects(
                    lambda gid: bool(properties_for(gid).get("solid", False)), size
                ),
            )
        return self._collision_rects[1]

    def merged_rects(
        self, matches: Callable[[int], bool], tile_size: tuple[int, int]
    ) -> list[Rect]:
        """Cover the tiles a test accepts with as few rectangles as merging finds.

        They are where the cells are: the layer's `offset` is not added.

        Args:
            matches: Whether a gid is to be covered. Asked once per gid.
            tile_size: A tile's `(width, height)` in pixels.

        Returns:
            The rectangles, in the map's pixels.
        """
        answers = {EMPTY_GID: False}
        for row in self._tiles:
            for gid in row:
                if gid not in answers:
                    answers[gid] = matches(gid)
        rects = merge_tile_rects(
            [[answers[gid] for gid in row] for row in self._tiles], tile_size
        )
        left, top = self.origin[0] * tile_size[0], self.origin[1] * tile_size[1]
        if left or top:
            rects = [Rect(r.x + left, r.y + top, r.width, r.height) for r in rects]
        return rects
