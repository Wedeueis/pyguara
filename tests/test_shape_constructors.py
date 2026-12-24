"""`Collider.box()` and its like say what their numbers are."""

from __future__ import annotations

from typing import Any

import pytest

from pyguara.common.types import Vector2
from pyguara.physics import Collider, ShapeType, TriggerVolume

TRIANGLE = [Vector2(0, 0), Vector2(10, 0), Vector2(0, 10)]


@pytest.mark.parametrize("kind", [Collider, TriggerVolume])
def test_each_shape_has_a_constructor(kind: Any) -> None:
    box, circle, polygon = kind.box(10, 20), kind.circle(5), kind.polygon(TRIANGLE)

    assert (box.shape_type, box.dimensions) == (ShapeType.BOX, [10.0, 20.0])
    assert (circle.shape_type, circle.dimensions) == (ShapeType.CIRCLE, [5.0])
    assert (polygon.shape_type, polygon.points) == (ShapeType.POLYGON, TRIANGLE)
    assert polygon.points is not TRIANGLE


def test_a_capsule_and_a_segment() -> None:
    capsule = Collider.capsule(12, 40)
    assert (capsule.shape_type, capsule.dimensions) == (ShapeType.CAPSULE, [12.0, 40.0])
    line = Collider.segment(TRIANGLE[:2])
    assert (line.shape_type, line.points) == (ShapeType.SEGMENT, TRIANGLE[:2])


def test_every_other_field_goes_by_keyword() -> None:
    assert Collider.box(1, 1, is_sensor=True, offset=Vector2(3, 0)) == Collider(
        dimensions=[1.0, 1.0], is_sensor=True, offset=Vector2(3, 0)
    )
    assert TriggerVolume.circle(4, tags={"player"}).tags == {"player"}


@pytest.mark.parametrize("size", [0, -1, float("nan"), float("inf")])
def test_a_size_must_be_one(size: float) -> None:
    with pytest.raises(ValueError, match="radius"):
        Collider.circle(size)
    with pytest.raises(ValueError, match="height"):
        TriggerVolume.box(10, size)


def test_an_outline_needs_enough_points() -> None:
    with pytest.raises(ValueError, match="three points"):
        Collider.polygon(TRIANGLE[:2])
    with pytest.raises(ValueError, match="two points"):
        Collider.segment(TRIANGLE[:1])
