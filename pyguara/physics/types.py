"""Physics domain types and enumerations."""

import math
from dataclasses import dataclass
from enum import Enum, auto

from pyguara.common.types import Vector2


class BodyType(Enum):
    """Defines how a physics body behaves.

    Attributes:
        DYNAMIC: Fully simulated, affected by forces and collisions.
        KINEMATIC: Moved manually by code, pushes dynamic objects, infinite mass.
        STATIC: Immovable (walls, terrain).
    """

    DYNAMIC = auto()
    KINEMATIC = auto()
    STATIC = auto()


class ShapeType(Enum):
    """Available geometric shapes for colliders.

    Attributes:
        CIRCLE: `dimensions` is `[radius]`.
        BOX: `dimensions` is `[width, height]`.
        SEGMENT: An open line through `points`, with no thickness: terrain.
        POLYGON: A solid outline through `points`, convex or not.
        CAPSULE: `dimensions` is `[width, height]`, rounded at both ends of
            the longer side. Slides over seams a box catches on.
    """

    CIRCLE = auto()
    BOX = auto()
    SEGMENT = auto()
    POLYGON = auto()
    CAPSULE = auto()


def checked_sizes(**sizes: float) -> list[float]:
    """Return the sizes of a shape, in the order given.

    Raises:
        ValueError: If one is not a finite number above 0.
    """
    for name, size in sizes.items():
        if not (math.isfinite(size) and size > 0):
            raise ValueError(
                f"the {name} of a shape must be a finite number above 0, got {size!r}"
            )
    return [float(size) for size in sizes.values()]


class JointType(Enum):
    """Types of physics joints/constraints.

    Joints connect two RigidBodies and constrain their relative motion.

    Attributes:
        PIN: Revolute/pivot joint - allows rotation around a shared point.
        DISTANCE: Maintains fixed distance between two points on bodies.
        SPRING: Spring-damper joint - connects bodies with elastic force.
        SLIDER: Prismatic joint - allows sliding along a fixed axis.
        GEAR: Links the rotation of two bodies.
        MOTOR: Applies continuous rotational or linear force.
    """

    PIN = auto()
    DISTANCE = auto()
    SPRING = auto()
    SLIDER = auto()
    GEAR = auto()
    MOTOR = auto()


@dataclass
class CollisionLayer:
    """Configuration for collision filtering.

    Args:
        category: Bitmask representing what this object IS.
        mask: Bitmask representing what this object COLLIDES WITH.
        group: Group index (objects in same non-zero group don't collide).
    """

    category: int = 1
    mask: int = 0xFFFFFFFF
    group: int = 0


def layers_collide(first: CollisionLayer, second: CollisionLayer) -> bool:
    """Whether shapes on two layers collide: each has to accept the other.

    Two in the same non-zero group never do.
    """
    if first.group != 0 and first.group == second.group:
        return False
    return bool(first.category & second.mask) and bool(second.category & first.mask)


@dataclass(frozen=True)
class PhysicsMaterial:
    """Physical properties of a surface.

    Frozen: the presets in `pyguara.physics.materials` are shared instances,
    and `Materials.ICE.friction = 0.9` must not rewrite ice for the whole
    game. Build a new one to vary a property.

    Args:
        friction: Coefficient of friction (0.0 = slippery, 1.0 = sticky).
        restitution: Bounciness (0.0 = no bounce, 1.0 = perfect bounce).
        density: Used to calculate mass from shape size.
    """

    friction: float = 0.5
    restitution: float = 0.0
    density: float = 1.0


@dataclass
class RaycastHit:
    """Result of a raycast query.

    Args:
        position: World coordinates of the hit point.
        normal: Surface normal at the hit point.
        distance: Distance from ray origin to hit point.
        entity_id: ID of the hit entity (if available).
    """

    position: Vector2
    normal: Vector2
    distance: float
    entity_id: int | str | None = None
