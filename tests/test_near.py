"""`near` against measuring every pair."""

from __future__ import annotations

import numpy as np
import pytest

from pyguara.columnar import Points, near
from pyguara.common.types import Vector2


def _every_pair(points, centres, radius):
    distance = ((centres[:, None] - points[None]) ** 2).sum(axis=2)
    of, found = np.nonzero(
        distance <= np.broadcast_to(radius, len(centres))[:, None] ** 2
    )
    return found, of  # fmt: skip


@pytest.mark.parametrize("centres", [1, 8, 9, 200])
@pytest.mark.parametrize("points", [0, 1, 3000])
@pytest.mark.parametrize("widths", ["same", "zero", "mixed"])
def test_it_finds_every_pair_and_no_other(
    centres: int, points: int, widths: str
) -> None:
    rng = np.random.default_rng(centres + points)
    # Whole numbers, so that many pairs are at exactly the radius.
    at = rng.integers(-60, 60, (points, 2)).astype(float)
    around = rng.integers(-60, 60, (centres, 2)).astype(float)
    radius = {
        "same": np.full(centres, 5.0),
        "zero": np.zeros(centres),
        "mixed": rng.choice([0.0, 1.0, 2.0, 70.0], centres),
    }[widths]
    found, of = near(at, around, radius)
    expected, expected_of = _every_pair(at, around, radius)
    assert found.tolist() == expected.tolist()
    assert of.tolist() == expected_of.tolist()


def test_it_takes_one_point_a_list_of_vectors_and_a_strided_array() -> None:
    at = np.arange(12.0).reshape(3, 4)
    assert near(at[:, ::2], Vector2(4, 6), 1.0)[0].tolist() == [1]
    assert near(at[:, ::2], [Vector2(0, 2), Vector2(8, 10)], 1.0)[0].tolist() == [0, 2]
    assert near(at[:, ::2], [], 1.0)[0].tolist() == []


@pytest.mark.parametrize("count", [1, 20])
def test_what_has_no_place_is_refused(count: int) -> None:
    at, centres = np.zeros((4, 2)), np.zeros((count, 2))
    with pytest.raises(ValueError, match="radius of -1"):
        near(at, centres, -1.0)
    with pytest.raises(ValueError, match="radius of NaN"):
        near(at, centres, float("nan"))
    at[2, 1] = np.nan
    with pytest.raises(ValueError, match="point 2"):
        near(at, centres, 1.0)
    centres[0, 0] = np.inf
    with pytest.raises(ValueError, match="centre 0"):
        near(at[:2], centres, 1.0)
    with pytest.raises(ValueError, match="rows of x and y"):
        near(np.zeros((4, 3)), centres, 1.0)


def test_points_are_read_once_and_asked_many_times() -> None:
    rng = np.random.default_rng(4)
    at = rng.random((2000, 2)) * 500
    points = Points(at)
    assert len(points) == 2000
    # Radii far apart, so the grid of one question does not suit the next.
    for count, radius in ((1, 40.0), (50, 5.0), (50, 6.0), (30, 400.0), (50, 0.5)):
        around = rng.random((count, 2)) * 500
        found, of = near(points, around, radius)
        expected, expected_of = _every_pair(at, around, radius)
        assert found.tolist() == expected.tolist()
        assert of.tolist() == expected_of.tolist()


def test_points_are_a_copy() -> None:
    at = np.zeros((3, 2))
    points = Points(at)
    at += 100.0
    assert near(points, Vector2(0, 0), 1.0)[0].tolist() == [0, 1, 2]
    with pytest.raises(ValueError, match="point 0"):
        Points([(np.inf, 0.0)])
