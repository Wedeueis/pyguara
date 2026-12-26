"""The component that has a scene draw a table, and what it draws with."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import IntEnum
from functools import partial
from typing import Any

import numpy as np
from numpy.typing import NDArray

from pyguara.columnar.table import PREVIOUS, Table
from pyguara.common.types import Color, Vector2
from pyguara.ecs.component import BaseComponent
from pyguara.graphics.components.camera import Camera2D
from pyguara.graphics.materials.material import Material
from pyguara.graphics.pipeline.render_system import RenderSystem
from pyguara.graphics.pipeline.viewport import Viewport
from pyguara.graphics.types import RowBatch
from pyguara.native import require_extension
from pyguara.resources.atlas import Atlas, AtlasRegion
from pyguara.resources.types import Texture

Frame = Texture | tuple[Texture, AtlasRegion]
"""An image a row can show: a whole texture, or a region of an atlas's page."""


@dataclass
class TableView(BaseComponent):
    """Draws a table: every row an image, centred on the row's `position`.

    `Scene.render` draws it with the scene's sprites, all at one place in the
    order. A row is drawn by the fields its dataclass has, of these names:

    `position` (Vector2, required), `previous_position` (Vector2: drawn
    between fixed steps), `rotation` (radians), `scale` (float or Vector2),
    `frame` (int or an `IntEnum`, which of `frames`), `color` (Color, a tint), `flip_x`,
    `flip_y` and `visible` (bool).

    Attributes:
        table: The rows. They are placed in the world, so the entity has no
            `Transform`.
        frames: The images. `atlas_frames` lists an atlas's.
        layer: The render layer.
        z_index: The depth of all the rows in it.
        sort_group: Their sort group in it.
        scale: A factor on every row's size.
        y_sort: Draw rows lower on the screen over the higher ones, not the
            newer over the older.
        additive: Add to what is drawn already instead of covering it.
        visible: Whether to draw it.
        cull: Skip rows that are wholly out of view.
        material: Optional material for custom shaders.
    """

    table: Table[Any]
    frames: Sequence[Frame]
    layer: int = 0
    z_index: float = 0.0
    sort_group: int = 0
    scale: Vector2 = field(default_factory=lambda: Vector2(1.0, 1.0))
    y_sort: bool = False
    additive: bool = False
    visible: bool = True
    cull: bool = True
    material: Material | None = None

    def __post_init__(self) -> None:
        """Reject a view that could not be drawn.

        Raises:
            ValueError: If there are no frames, or the table has no
                `position`.
            TypeError: If a field that says how to draw a row is of another
                type than it must be.
        """
        if not self.frames:
            raise ValueError("a TableView needs at least one frame")
        name = self.table.row_type.__name__
        if "position" not in self.table:
            raise ValueError(f"{name} has no `position` to draw its rows at")
        for column, kinds in _DRAWN_BY.items():
            if column in self.table and not _is_one(self.table.kind(column), kinds):
                wanted = " or ".join(kind.__name__ for kind in kinds)
                raise TypeError(
                    f"{name}.{column} says how a row is drawn, so it must be a {wanted}"
                )


_DRAWN_BY: dict[str, tuple[type, ...]] = {
    "position": (Vector2,),
    "rotation": (float,),
    "scale": (float, Vector2),
    "frame": (int, IntEnum),
    "color": (Color,),
    "flip_x": (bool,),
    "flip_y": (bool,),
    "visible": (bool,),
}


def _is_one(kind: type, kinds: tuple[type, ...]) -> bool:
    return kind in kinds or (IntEnum in kinds and issubclass(kind, IntEnum))


def atlas_frames(atlas: Atlas, *names: str) -> list[Frame]:
    """List an atlas's images as frames, for `TableView.frames`.

    Args:
        atlas: The atlas.
        *names: Regions, or spritesheets, whose frames are listed in order.

    Raises:
        KeyError: If the atlas has neither of a name.
    """
    found: list[Frame] = []
    for name in names:
        region = atlas.get_region(name)
        regions = atlas.frames(name) if region is None else [region]
        found += [(atlas.pages[part.page], part) for part in regions]
    return found


def remember_positions(table: Table[Any]) -> None:
    """Copy `position` into `previous_position`, in a table that has one.

    A scene does this before each fixed step for every table it draws.
    """
    if PREVIOUS in table:
        table[PREVIOUS] = table["position"]


def submit_table(view: TableView, render_system: RenderSystem, alpha: float) -> None:
    """Queue a table's rows for this frame. `Scene.render` does it.

    Args:
        view: The view to draw.
        render_system: The scene's render system, before it flushes.
        alpha: Progress through the current tick; `Scene.render_alpha`.
    """
    if view.visible and len(view.table):
        render_system.submit_batches(
            partial(_batches, view, alpha), view.layer, view.z_index, view.sort_group
        )


def _batches(
    view: TableView, alpha: float, camera: Camera2D, viewport: Viewport
) -> Iterable[RowBatch]:
    table = view.table
    textures: list[Texture] = []
    numbers: dict[int, int] = {}
    frames: list[Any] = []
    for frame in view.frames:
        texture, region = frame if isinstance(frame, tuple) else (frame, None)
        index = numbers.setdefault(id(texture), len(textures))
        if index == len(textures):
            textures.append(texture)
        if region is None:
            frames.append((index, None, texture.width, texture.height, 0.0, 0.0, False))
        else:
            rect, offset = region.rect, region.center_offset
            cut = (rect.x, rect.y, rect.width, rect.height)
            placed_at = (*region.size, offset.x, offset.y)
            frames.append((index, cut, *placed_at, region.rotated))

    bounds = None
    if view.cull:
        # A pixel of slack: the bounds are whole pixels, the camera is not.
        seen = camera.get_view_bounds(viewport)
        bounds = (
            seen.x - 1,
            seen.y - 1,
            seen.x + seen.width + 1,
            seen.y + seen.height + 1,
        )
    offset = camera.screen_offset(viewport)
    scale = _column(table, "scale")
    placed = require_extension("TableView").place_table_rows(
        len(table),
        frames,
        table["position"],
        _column(table, PREVIOUS),
        _column(table, "rotation"),
        None if scale is None else (scale, scale.ndim),
        _column(table, "frame"),
        _column(table, "color"),
        _column(table, "flip_x"),
        _column(table, "flip_y"),
        _column(table, "visible"),
        alpha,
        (view.scale.x, view.scale.y),
        bounds,
        (
            camera.zoom,
            offset.x,
            offset.y,
            camera.rotation,
            viewport.centerx,
            viewport.centery,
        ),
        view.y_sort,
    )
    return [
        RowBatch(textures[texture], placed, run, view.additive, view.material)
        for run, (texture, _) in enumerate(placed.runs())
    ]


def _column(table: Table[Any], name: str) -> NDArray[Any] | None:
    if name not in table:
        return None
    column = table[name]
    return column.view(np.uint8) if column.dtype == bool else column
