"""The world-space box a `Collider` occupies.

`collider_bounds()` is the box around the collider as the engine has it,
turned with its entity. `character_bounds()` is the box a mover sweeps,
which never turns.

Callers pass their own default half-extents: a platformer character, a
top-down one and a moving solid have deliberately different fallbacks when
no `Collider` is attached, and this is not the place to pick between them.
"""

import math
from dataclasses import replace

from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.physics.components import Collider
from pyguara.physics.types import ShapeType

_ARC_STEPS = 8


def local_bounds(collider: Collider) -> tuple[Vector2, Vector2]:
    """Return `(offset, half_extents)` of the box around an unturned collider.

    Args:
        collider: Any shape.

    Returns:
        The box's centre relative to the entity, and half its size. For a
        polygon or a segment the centre is that of its points, which need
        not surround the entity.

    Raises:
        ValueError: If a polygon or segment has no points.
    """
    if collider.shape_type is ShapeType.CIRCLE:
        radius = collider.dimensions[0]
        return collider.offset, Vector2(radius, radius)
    if collider.shape_type in (ShapeType.POLYGON, ShapeType.SEGMENT):
        if not collider.points:
            raise ValueError(f"a {collider.shape_type.name} collider needs points")
        xs = [point.x for point in collider.points]
        ys = [point.y for point in collider.points]
        middle = Vector2((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)
        half = Vector2((max(xs) - min(xs)) / 2.0, (max(ys) - min(ys)) / 2.0)
        return collider.offset + middle, half
    width, height = collider.dimensions[0], collider.dimensions[1]
    return collider.offset, Vector2(width / 2.0, height / 2.0)


def collider_outline(transform: Transform, collider: Collider) -> list[Vector2]:
    """Return a collider's outline in the world, turned as its entity is.

    For drawing. Round shapes come back as short straight steps. A segment's
    line is open, every other shape's closes back to its first point.

    Args:
        transform: The entity's transform.
        collider: Any shape.

    Returns:
        World-space points in order.
    """
    shape = collider.shape_type
    if shape in (ShapeType.POLYGON, ShapeType.SEGMENT):
        local = list(collider.points)
    elif shape is ShapeType.CIRCLE:
        radius = collider.dimensions[0]
        turn = math.pi / _ARC_STEPS
        local = [Vector2(radius, 0).rotated(turn * i) for i in range(2 * _ARC_STEPS)]
    else:
        half_x, half_y = collider.dimensions[0] / 2.0, collider.dimensions[1] / 2.0
        radius = min(half_x, half_y) if shape is ShapeType.CAPSULE else 0.0
        steps = _ARC_STEPS if radius else 0
        local = []
        for quarter, (side_x, side_y) in enumerate(
            ((1, 1), (-1, 1), (-1, -1), (1, -1))
        ):
            corner = Vector2(side_x * (half_x - radius), side_y * (half_y - radius))
            for step in range(steps + 1):
                angle = (quarter + (step / steps if steps else 0.0)) * math.pi / 2.0
                local.append(corner + Vector2(radius, 0).rotated(angle))
    centre, turned = transform.world_position, transform.world_rotation
    return [centre + (point + collider.offset).rotated(turned) for point in local]


def collider_bounds(
    transform: Transform,
    collider: Collider | None,
    default_half_extents: Vector2,
) -> tuple[Vector2, Vector2]:
    """Return the `(centre, half_extents)` of the box around a collider.

    Args:
        transform: The owning entity's transform, for where it is in the
            world and how it is turned there.
        collider: The collider, or None when the entity has none.
        default_half_extents: Half width and height to assume without a
            collider. Genre-specific, so the caller owns it.

    Returns:
        `(centre, half_extents)`, level with the world's axes.
    """
    turned = transform.world_rotation
    if collider is None or turned == 0.0:
        return character_bounds(transform, collider, default_half_extents)

    if collider.shape_type in (ShapeType.POLYGON, ShapeType.SEGMENT):
        points = [point.rotated(turned) for point in collider.points]
        middle, half_extents = local_bounds(replace(collider, points=points))
        middle -= collider.offset
    else:
        _, half = local_bounds(collider)
        # A capsule is a smaller box with this much round it.
        rounding = 0.0
        if collider.shape_type is not ShapeType.BOX:
            rounding = min(half.x, half.y)
        cos, sin = abs(math.cos(turned)), abs(math.sin(turned))
        inner_x, inner_y = half.x - rounding, half.y - rounding
        middle = Vector2(0.0, 0.0)
        half_extents = Vector2(
            cos * inner_x + sin * inner_y + rounding,
            sin * inner_x + cos * inner_y + rounding,
        )
    offset = collider.offset.rotated(turned)
    return transform.world_position + offset + middle, half_extents


def character_bounds(
    transform: Transform,
    collider: Collider | None,
    default_half_extents: Vector2,
) -> tuple[Vector2, Vector2]:
    """Return the `(centre, half_extents)` of the box a mover sweeps.

    Args:
        transform: The character's transform. Its rotation does not count:
            a character that leans to look at something still fits its door.
        collider: The collider, or None when the entity has none.
        default_half_extents: Half width and height to assume without one.

    Returns:
        `(centre, half_extents)`, the centre shifted by `collider.offset`.
    """
    if collider is None:
        return transform.world_position, default_half_extents
    offset, half_extents = local_bounds(collider)
    return transform.world_position + offset, half_extents
