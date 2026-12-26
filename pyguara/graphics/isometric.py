"""Isometric projection for a square grid with height: the arithmetic, no drawing.

A cell is a column of ground with a flat diamond on top. `x` runs down and
to the right on screen, `y` down and to the left, and height straight up.
World coordinates are the ones `Camera2D` takes.

Drawing the columns in order of `depth`, each followed by what stands on
it, puts everything in front of what it hides.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from pyguara.common.types import Vector2

__all__ = ["Cell", "HeightOf", "IsometricGrid"]

Cell = tuple[int, int]

HeightOf = Callable[[Cell], int | None]
"""Returns the height of a cell's top, or None where there is no ground."""


@dataclass(frozen=True, slots=True)
class IsometricGrid:
    """Converts between grid cells and world positions.

    Attributes:
        tile_width: Width of a tile's diamond, in world units.
        tile_height: Height of a tile's diamond. Half the width gives the
            usual 2:1 look.
        step_height: How far up one step of height moves a tile.
    """

    tile_width: float
    tile_height: float
    step_height: float

    def __post_init__(self) -> None:
        """Reject sizes that cannot be projected.

        Raises:
            ValueError: If the diamond has no size, a step goes down, or one of
                them is not a finite number.
        """
        if not (0 < self.tile_width < math.inf and 0 < self.tile_height < math.inf):
            raise ValueError(
                f"a tile must have a size, not {self.tile_width}x{self.tile_height}"
            )
        if not 0 <= self.step_height < math.inf:
            raise ValueError(
                f"step_height must be zero or more, and finite: {self.step_height}"
            )

    def to_world(self, x: float, y: float, height: float = 0.0) -> Vector2:
        """Return the world position of a point on the grid.

        Whole numbers give the centre of a tile's top. Fractions give points
        between tiles, such as a unit walking.

        Args:
            x: Grid column.
            y: Grid row.
            height: Steps above the ground plane.
        """
        return Vector2(
            (x - y) * self.tile_width / 2,
            (x + y) * self.tile_height / 2 - height * self.step_height,
        )

    def to_grid(self, position: Vector2, height: float = 0.0) -> tuple[float, float]:
        """Return the grid point at a world position, taken to be at `height`.

        The inverse of `to_world` for the same height.
        """
        across = position.x / (self.tile_width / 2)
        down = (position.y + height * self.step_height) / (self.tile_height / 2)
        return (down + across) / 2, (down - across) / 2

    @staticmethod
    def depth(x: float, y: float) -> float:
        """Return how near a cell is to the viewer. Draw in ascending order.

        Two cells of the same depth never overlap on screen, so their order
        does not matter.
        """
        return x + y

    def pick(
        self, position: Vector2, height_of: HeightOf, max_height: int
    ) -> Cell | None:
        """Return the cell whose column is visible at a world position.

        Pointing at the side of a column picks that column.

        Args:
            position: A world position, such as the pointer's.
            height_of: Returns each cell's height. Nothing below zero is drawn.
            max_height: The greatest height `height_of` returns.

        Returns:
            The nearest column that covers the position, or None.
        """
        half_width, half_height = self.tile_width / 2, self.tile_height / 2
        across = position.x / half_width
        level = position.y / half_height
        # A column of height zero spans one row either side of its centre, and
        # height only ever makes it reach further up.
        furthest = math.ceil(level - 1)
        nearest = math.floor(level + 1 + max_height * self.step_height / half_height)
        # Two columns side by side, or three where a middle one's centre is.
        diagonals = range(math.ceil(across - 1), math.floor(across + 1) + 1)
        for depth in range(nearest, furthest - 1, -1):
            for diagonal in diagonals:
                if (depth + diagonal) % 2:
                    continue
                cell = ((depth + diagonal) // 2, (depth - diagonal) // 2)
                height = height_of(cell)
                if height is not None and self._covers(cell, height, position):
                    return cell
        return None

    def _covers(self, cell: Cell, height: int, position: Vector2) -> bool:
        """Whether a column's outline, top diamond and sides, holds a position."""
        base = self.to_world(*cell)
        inset = 1 - abs(position.x - base.x) / (self.tile_width / 2)
        if inset < 0:
            return False
        reach = inset * self.tile_height / 2
        top = base.y - height * self.step_height
        return top - reach <= position.y <= base.y + reach

    def covering(self, cell: Cell, height_of: HeightOf, max_height: int) -> list[Cell]:
        """Return the columns that hide the middle of a cell's top.

        Those are the ones to fade so that whoever stands there can be seen.

        Args:
            cell: The cell to look at.
            height_of: Returns each cell's height.
            max_height: The greatest height `height_of` returns.

        Returns:
            The cells in front of it that rise over its centre, nearest to it
            first. Empty if the cell is not on the ground.
        """
        height = height_of(cell)
        if height is None:
            return []
        feet = self.to_world(*cell, height).y
        rise = (max_height - height) * self.step_height
        found = []
        for ahead in range(1, math.ceil(rise / (self.tile_height / 2)) + 2):
            for diagonal in (-1, 0, 1):
                if (ahead + diagonal) % 2:
                    continue
                front = (
                    cell[0] + (ahead + diagonal) // 2,
                    cell[1] + (ahead - diagonal) // 2,
                )
                other = height_of(front)
                if other is None:
                    continue
                edge = self.to_world(*front, other).y
                if diagonal == 0:
                    edge -= self.tile_height / 2
                if edge < feet:
                    found.append(front)
        return found
