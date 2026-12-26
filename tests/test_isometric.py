"""Isometric projection: conversions, picking and what hides what."""

from __future__ import annotations

import itertools
import math
import random

import pytest

from pyguara.common.types import Vector2
from pyguara.graphics.isometric import Cell, IsometricGrid

pytestmark = pytest.mark.unit

GRID = IsometricGrid(64, 32, 12)
SIZE = 7


def _ground(seed: int) -> dict[Cell, int]:
    rng = random.Random(seed)
    cells = itertools.product(range(SIZE), range(SIZE))
    return {cell: rng.randrange(7) for cell in cells if rng.random() > 0.1}


def _painted(heights: dict[Cell, int], position: Vector2) -> Cell | None:
    """Paint every column back to front, and return the last to touch the point."""
    seen = None
    for cell in sorted(heights, key=lambda c: GRID.depth(*c)):
        base = GRID.to_world(*cell)
        inset = 1 - abs(position.x - base.x) / 32
        top = base.y - heights[cell] * 12
        if inset > 0 and top - inset * 16 < position.y < base.y + inset * 16:
            seen = cell
    return seen


def test_axes_run_down_the_screen_and_height_runs_up() -> None:
    assert GRID.to_world(0, 0) == Vector2(0, 0)
    assert GRID.to_world(1, 0) == Vector2(32, 16)
    assert GRID.to_world(0, 1) == Vector2(-32, 16)
    assert GRID.to_world(0, 0, 2) == Vector2(0, -24)


@pytest.mark.parametrize("height", [0, 1, 2.5])
def test_to_grid_undoes_to_world(height: float) -> None:
    for x, y in [(0, 0), (3, 5), (2.25, -1.5)]:
        assert GRID.to_grid(GRID.to_world(x, y, height), height) == pytest.approx(
            (x, y)
        )


@pytest.mark.parametrize("seed", range(5))
def test_pick_finds_what_painting_would_show(seed: int) -> None:
    heights = _ground(seed)
    rng = random.Random(seed + 100)
    picked = 0
    for _ in range(1500):
        # Off the exact edges, where two columns touch and either is right.
        position = Vector2(rng.uniform(-240, 240), rng.uniform(-100, 240))
        found = GRID.pick(position, heights.get, 6)
        assert found == _painted(heights, position)
        picked += found is not None
    assert picked > 300


def test_pick_on_a_side_picks_that_column() -> None:
    heights = {(0, 0): 0, (1, 1): 5}
    front = GRID.to_world(1, 1)
    assert GRID.pick(Vector2(front.x, front.y), heights.get, 5) == (1, 1)


def test_pick_off_the_ground_is_nothing() -> None:
    assert GRID.pick(Vector2(5000, 0), {(0, 0): 0}.get, 0) is None


@pytest.mark.parametrize("seed", range(5))
def test_covering_is_what_would_be_painted_over_the_cell(seed: int) -> None:
    heights = _ground(seed)
    for cell, height in heights.items():
        centre = GRID.to_world(*cell, height)
        # A touch above the centre, so a column that only reaches it doesn't count.
        point = Vector2(centre.x, centre.y - 0.01)
        hiding = {
            other
            for other in heights
            if GRID.depth(*other) > GRID.depth(*cell)
            and _painted({other: heights[other]}, point) == other
        }
        beside = set(GRID.covering(cell, heights.get, 6))
        # A neighbouring diagonal only touches the centre line with its corner.
        assert hiding <= beside
        for other in beside - hiding:
            assert abs((other[0] - other[1]) - (cell[0] - cell[1])) == 1


def test_flat_ground_hides_nothing() -> None:
    flat = dict.fromkeys(itertools.product(range(4), range(4)), 3)
    assert all(GRID.covering(cell, flat.get, 3) == [] for cell in flat)


@pytest.mark.parametrize("sizes", [(0, 32, 12), (64, 0, 12), (64, 32, -1)])
def test_impossible_sizes_are_refused(sizes: tuple[float, float, float]) -> None:
    with pytest.raises(ValueError):
        IsometricGrid(*sizes)


@pytest.mark.parametrize("bad", [math.nan, math.inf])
@pytest.mark.parametrize("which", range(3))
def test_a_size_that_is_no_number_is_refused(bad: float, which: int) -> None:
    sizes = [64.0, 32.0, 12.0]
    sizes[which] = bad
    with pytest.raises(ValueError):
        IsometricGrid(*sizes)


@pytest.mark.parametrize("side", [-32, 32])
@pytest.mark.parametrize("up", [0, 10, 24])
def test_the_very_edge_of_a_column_is_part_of_it(side: int, up: int) -> None:
    heights = {(3, 3): 2}
    foot = GRID.to_world(3, 3)
    assert GRID.pick(foot + Vector2(side, -up), heights.get, 6) == (3, 3)
