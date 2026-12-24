"""Which of many points are near which others."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np
from numpy.typing import ArrayLike, NDArray

from pyguara.common.types import Vector2
from pyguara.native import require_extension


def near(
    points: ArrayLike,
    centres: ArrayLike | Vector2 | Sequence[Vector2],
    radius: ArrayLike,
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Find every point within `radius` of each centre.

    What a hit test over a table is made of: its positions against the
    player, against the enemies, or against themselves. A point at exactly
    `radius` counts, and so does a point that is its own centre.

    Example:
        ```python
        hit, by = near(embers["position"], enemy_positions, 12.0)
        damage = np.bincount(by, embers["heat"][hit], len(enemy_positions))
        embers.remove(hit)
        ```

    Args:
        points: Two columns, as a table's `position` is.
        centres: One point, or several.
        radius: One for every centre, or one each.

    Returns:
        Two arrays of the same length, a point's number and a centre's
        number for each pair, ordered by centre and then by point.

    Raises:
        ValueError: If a coordinate is not finite, a radius is negative or
            not finite, or an array has the wrong shape.
    """
    placed = _pairs(points, "points")
    around = _pairs(centres, "centres")
    reach = np.empty(len(around), dtype=np.float64)
    reach[:] = radius
    found, of = require_extension("near").points_near(
        placed, len(placed), around, reach, len(around)
    )
    return np.frombuffer(found, dtype=np.int64), np.frombuffer(of, dtype=np.int64)


def _pairs(given: Any, what: str) -> NDArray[np.float64]:
    pairs = np.ascontiguousarray(given, dtype=np.float64)
    if pairs.size == 0:
        return pairs.reshape(0, 2)
    if pairs.shape == (2,):
        pairs = pairs.reshape(1, 2)
    if pairs.ndim != 2 or pairs.shape[1] != 2:
        raise ValueError(f"{what} must be rows of x and y, not {pairs.shape}")
    return pairs
