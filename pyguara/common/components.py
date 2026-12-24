"""ECS components shared by every subsystem.

Axis convention matches `pyguara.common.types`: Y increases downwards, so the
`up` direction is negative Y.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from pyguara.common.types import Vector2
from pyguara.ecs.component import BaseComponent


@dataclass(slots=True)
class Tag(BaseComponent):
    """A human-readable name for an entity, for debugging and editor display.

    Attributes:
        name: The display name.
    """

    name: str = "Entity"


@dataclass(slots=True)
class ResourceLink(BaseComponent):
    """Records the data resource an entity was built from.

    Attributes:
        resource_path: Path of the source resource.
    """

    resource_path: str


class Transform(BaseComponent):
    """Position, rotation and scale in 2D space, with optional parenting.

    A transform may be parented to another, in which case its stored values
    are local to that parent and the `world_*` properties resolve the chain.
    World values are cached and recomputed lazily: a setter marks the subtree
    dirty, and the next `world_*` read rebuilds only what it needs.

    Angles are in radians throughout, except `rotation_degrees`. Behaviour
    (`set_parent`, `teleport`, `look_at`, the coordinate conversions) is
    free functions beside this class.

    Attributes:
        interpolate: Whether the renderer draws this between fixed ticks.
            Set automatically by `PhysicsSystem` for bodies it creates, which
            are the transforms that need it: they advance at the fixed rate,
            so drawing the raw tick position stutters on any display not
            locked to it. Leave it off for a transform a system moves every
            frame in variable-rate `update()` -- that is already frame-exact,
            and interpolating it mixes two clocks and adds judder instead of
            removing it. Use `teleport()` for moves that are not motion.
        previous_position: Position at the previous fixed tick, maintained by
            `SceneManager.fixed_update()` while `interpolate` is set.
        previous_rotation: Rotation at the previous fixed tick, likewise.
    """

    __slots__ = (
        "__weakref__",
        "_children",
        "_is_dirty",
        "_local_position",
        "_local_rotation",
        "_local_scale",
        "_parent",
        "_world_position",
        "_world_rotation",
        "_world_scale",
        "interpolate",
        "previous_position",
        "previous_rotation",
    )

    def __init__(
        self,
        position: Vector2 | None = None,
        rotation: float = 0.0,
        scale: Vector2 | None = None,
        interpolate: bool = False,
    ) -> None:
        """Initialise an unparented transform.

        Args:
            position: Local position. Defaults to the origin.
            rotation: Local rotation in radians.
            scale: Local scale. Defaults to `(1, 1)`.
            interpolate: Draw between fixed ticks. Physics-driven
                transforms get this automatically; see the class docstring.
        """
        super().__init__()

        # `is None`, not `or`: a zero Vector2 is falsy, so `scale or
        # default` silently rewrote an explicitly requested zero scale to (1, 1).
        self._local_position = position if position is not None else Vector2(0.0, 0.0)
        self._local_rotation = rotation
        self._local_scale = scale if scale is not None else Vector2(1.0, 1.0)

        self._parent: Transform | None = None
        self._children: list[Transform] = []

        # Cached world transform
        self._world_position: Vector2 = self._local_position
        self._world_rotation: float = self._local_rotation
        self._world_scale: Vector2 = self._local_scale
        self._is_dirty: bool = True

        # Fixed-timestep render interpolation (opt-in): when True,
        # SceneManager.fixed_update() snapshots both once per tick, before any
        # system moves this Transform, and `render_pose` draws between them
        # and the current values.
        self.interpolate = interpolate
        self.previous_position: Vector2 = self._local_position
        self.previous_rotation: float = self._local_rotation

    def __deepcopy__(self, memo: dict[int, Any]) -> Transform:
        """Copy it as a root where it stands, without its parent and children.

        Copying those would copy the hierarchy around it, up to entities that
        cannot be copied.
        """
        copied = Transform(
            self.world_position,
            self.world_rotation,
            self.world_scale,
            self.interpolate,
        )
        if self._parent is None:
            copied.previous_position = self.previous_position
            copied.previous_rotation = self.previous_rotation
        memo[id(self)] = copied
        return copied

    # --- Properties ---

    @property
    def position(self) -> Vector2:
        """Get the local position."""
        return self._local_position

    @position.setter
    def position(self, value: Vector2) -> None:
        """Set the local position and mark hierarchy as dirty."""
        self._local_position = value
        self._mark_dirty()

    @property
    def rotation(self) -> float:
        """Get the local rotation in radians."""
        return self._local_rotation

    @rotation.setter
    def rotation(self, value: float) -> None:
        """Set the local rotation in radians and mark hierarchy as dirty."""
        self._local_rotation = float(value)
        self._mark_dirty()

    @property
    def rotation_degrees(self) -> float:
        """Get the local rotation in degrees."""
        return math.degrees(self._local_rotation)

    @rotation_degrees.setter
    def rotation_degrees(self, value: float) -> None:
        """Set the local rotation in degrees."""
        self._local_rotation = math.radians(value)
        self._mark_dirty()

    @property
    def scale(self) -> Vector2:
        """Get the local scale."""
        return self._local_scale

    @scale.setter
    def scale(self, value: Vector2) -> None:
        """Set the local scale and mark hierarchy as dirty."""
        self._local_scale = value
        self._mark_dirty()

    @property
    def world_position(self) -> Vector2:
        """Get the absolute world position."""
        self._update_world_transform()
        return self._world_position

    @world_position.setter
    def world_position(self, value: Vector2) -> None:
        """Set the absolute world position by adjusting local position."""
        if self._parent:
            self._parent._update_world_transform()
            # Convert world position to local space
            local_pos = world_to_local(self._parent, value)
            self.position = local_pos
        else:
            self.position = value

    @property
    def world_rotation(self) -> float:
        """Get the absolute world rotation in radians."""
        self._update_world_transform()
        return self._world_rotation

    @world_rotation.setter
    def world_rotation(self, value: float) -> None:
        """Set the absolute world rotation by adjusting local rotation."""
        if self._parent:
            self._parent._update_world_transform()
            parent_rot = self._parent.world_rotation
            self.rotation = value - parent_rot
        else:
            self.rotation = value

    @property
    def world_scale(self) -> Vector2:
        """Get the absolute world scale."""
        self._update_world_transform()
        return self._world_scale

    # --- Hierarchy Management ---

    @property
    def parent(self) -> Transform | None:
        """The parent transform, or None if this one is a root."""
        return self._parent

    @property
    def children(self) -> list[Transform]:
        """A snapshot copy of this transform's direct children."""
        return list(self._children)

    # --- Direction Vectors ---

    @property
    def right(self) -> Vector2:
        """The world-space right direction, `(1, 0)` at zero rotation."""
        return Vector2.right().rotated(self.world_rotation)

    @property
    def left(self) -> Vector2:
        """The world-space left direction, `(-1, 0)` at zero rotation."""
        return Vector2.left().rotated(self.world_rotation)

    @property
    def up(self) -> Vector2:
        """The world-space up direction, `(0, -1)` at zero rotation.

        Y increases downwards, so up is negative Y, as in `Vector2.up()`.
        """
        return Vector2.up().rotated(self.world_rotation)

    @property
    def down(self) -> Vector2:
        """The world-space down direction, `(0, 1)` at zero rotation."""
        return Vector2.down().rotated(self.world_rotation)

    @property
    def forward(self) -> Vector2:
        """The facing direction; an alias for `right`.

        Zero rotation faces `(1, 0)`, and `look_at()` rotates to match.
        """
        return self.right

    # --- Operations ---

    # --- Coordinate Conversion ---

    # --- Internal Updates ---

    def _mark_dirty(self) -> None:
        """Invalidate the cached world transform of this subtree.

        Stops at an already-dirty node. That is safe because cleaning a node
        also cleans all of its ancestors, so a dirty node can never have a
        clean descendant.
        """
        if not self._is_dirty:
            self._is_dirty = True
            for child in self._children:
                child._mark_dirty()

    def _update_world_transform(self) -> None:
        """Recompute the cached world transform if it is stale."""
        if not self._is_dirty:
            return

        if self._parent:
            self._parent._update_world_transform()

            scaled_pos = Vector2(
                self._local_position.x * self._parent._world_scale.x,
                self._local_position.y * self._parent._world_scale.y,
            )
            rotated_pos = scaled_pos.rotated(self._parent._world_rotation)

            self._world_position = self._parent._world_position + rotated_pos
            self._world_rotation = self._parent._world_rotation + self._local_rotation
            self._world_scale = Vector2(
                self._parent._world_scale.x * self._local_scale.x,
                self._parent._world_scale.y * self._local_scale.y,
            )
        else:
            self._world_position = self._local_position
            self._world_rotation = self._local_rotation
            self._world_scale = self._local_scale

        self._is_dirty = False

    def __repr__(self) -> str:
        """Return a debug representation with degrees for readability."""
        return (
            f"Transform(pos={self.position}, "
            f"rot={math.degrees(self.rotation):.1f}°, "
            f"scale={self.scale})"
        )


# --- Transform behaviour -------------------------------------------
#
# Free functions rather than methods, and the reason is the data-only
# rule: `Transform` is a component, and a component is data. The same
# split the rest of the engine already uses -- `StatBlock`/`get_stat`,
# `Health`/`apply_damage` -- applied to the one component every
# subsystem touches.
#
# What stayed on the class is everything expressible as a property:
# `position`/`rotation`/`scale`, the cached `world_*` trio and its dirty
# propagation, and the direction vectors. Those are reads of the
# component's own state, they are what the other 100-odd call sites in
# this repository use, and `BaseComponent` permits properties -- so
# moving them would have been a migration with no rule behind it.
#
# These functions touch `Transform`'s private fields (`_parent`,
# `_children`, `_mark_dirty`). That is deliberate: they are the class's
# behaviour, living beside it in its own module, not an outside caller
# reaching in.


def teleport(transform: Transform, position: Vector2) -> None:
    """Move without drawing the journey.

    A normal position change is interpolated, so the renderer draws the
    entity partway between where it was and where it now is. That is what
    makes ordinary motion smooth, and exactly wrong for a move that is not
    motion: a respawn, a level load, wrapping around a screen edge. Those
    would be drawn as a streak across everything in between for one frame.

    This sets both the current and previous position, leaving nothing to
    interpolate across, and does the same for the current rotation.

    Args:
        transform: The transform to move.
        position: Where to place the transform.
    """
    transform.position = position
    transform.previous_position = transform.position
    transform.previous_rotation = transform.rotation


def render_pose(transform: Transform, alpha: float) -> tuple[Vector2, float, Vector2]:
    """Return where, how turned and how large to draw this transform.

    The world position, rotation in radians and scale: `world_position` and
    its siblings, with every `interpolate` transform in the chain taken
    between two ticks (see `render_position`). A rotation turns the short
    way round.

    Args:
        transform: The transform to draw.
        alpha: Progress through the current tick; `Scene.render_alpha`.

    Returns:
        `(position, rotation, scale)` in world space.
    """
    if transform._parent is not None and not _between_ticks(transform):
        transform._update_world_transform()
        return (
            transform._world_position,
            transform._world_rotation,
            transform._world_scale,
        )
    return _pose_between(transform, alpha)


def _pose_between(transform: Transform, alpha: float) -> tuple[Vector2, float, Vector2]:
    """Work a pose out from the root down, `alpha` of the way through a tick."""
    position, rotation = transform._local_position, transform._local_rotation
    if transform.interpolate:
        position = transform.previous_position.lerp(position, alpha)
        before = transform.previous_rotation
        if before != rotation:
            turn = math.remainder(rotation - before, math.tau)
            rotation = before + turn * alpha
    parent = transform._parent
    if parent is None:
        return position, rotation, transform._local_scale
    origin, turned, size = _pose_between(parent, alpha)
    offset = Vector2(position.x * size.x, position.y * size.y)
    scale = transform._local_scale
    return (
        origin + (offset.rotated(turned) if turned else offset),
        turned + rotation,
        Vector2(size.x * scale.x, size.y * scale.y),
    )


def _between_ticks(transform: Transform) -> bool:
    """Whether this transform, or one above it, is drawn on its way somewhere."""
    node: Transform | None = transform
    while node is not None:
        if node.interpolate and (
            node.previous_rotation != node._local_rotation
            or (
                node.previous_position is not node._local_position
                and node.previous_position != node._local_position
            )
        ):
            return True
        node = node._parent
    return False


def render_position(transform: Transform, alpha: float) -> Vector2:
    """Return where this transform should be drawn between two ticks.

    A transform with `interpolate` set is drawn between its position at
    the previous fixed tick and the current one, by how far the frame sits
    between them. That removes the stutter of a fixed-rate body on a
    display running at another rate, and costs one tick of latency. A
    transform that has not opted in is drawn where it is, unless a parent
    of it has.

    Args:
        transform: The transform to locate.
        alpha: Progress through the current tick, 0.0 to 1.0. The
            application hands this to `Scene.render` as `render_alpha`.

    Returns:
        The world position to draw at.
    """
    return render_pose(transform, alpha)[0]


def is_ancestor_of(transform: Transform, other: Transform) -> bool:
    """Report whether this transform is somewhere above `other`.

    Args:
        transform: The candidate ancestor.
        other: The candidate descendant.

    Returns:
        True if `other` is this transform or below it in the hierarchy.
    """
    node: Transform | None = other
    while node is not None:
        if node is transform:
            return True
        node = node._parent
    return False


def set_parent(
    transform: Transform,
    parent: Transform | None,
    keep_world_transform: bool = True,
) -> None:
    """Attach this transform to a parent, or detach it with None.

    Args:
        transform: The transform to reparent.
        parent: The new parent, or None to make this a root.
        keep_world_transform: Preserve the current world position,
            rotation and scale by rewriting the local values.

    Raises:
        ValueError: If `parent` is this transform or one of its own
            descendants. Such a cycle has no world transform, and every
            later `world_*` read would recurse until the stack ran out.
    """
    if parent is transform._parent:
        return

    if parent is not None and is_ancestor_of(transform, parent):
        raise ValueError(
            "Cannot parent a Transform to itself or to one of its own "
            "descendants; the resulting cycle has no world transform."
        )

    world_pos: Vector2 | None = None
    world_rot: float | None = None
    world_scl: Vector2 | None = None

    if keep_world_transform:
        world_pos = transform.world_position
        world_rot = transform.world_rotation
        world_scl = transform.world_scale

    if transform._parent and transform in transform._parent._children:
        transform._parent._children.remove(transform)

    transform._parent = parent
    if parent:
        parent._children.append(transform)

    if keep_world_transform and world_pos is not None:
        assert world_rot is not None
        assert world_scl is not None

        if parent:
            parent._update_world_transform()
            transform.position = world_to_local(parent, world_pos)
            transform.rotation = world_rot - parent.world_rotation

            # A zero-scaled parent has no invertible transform; leave the
            # local scale alone rather than dividing by zero.
            p_scale = parent.world_scale
            if p_scale.x != 0 and p_scale.y != 0:
                transform.scale = Vector2(
                    world_scl.x / p_scale.x, world_scl.y / p_scale.y
                )
        else:
            transform.position = world_pos
            transform.rotation = world_rot
            transform.scale = world_scl

    transform._mark_dirty()


def translate(transform: Transform, translation: Vector2) -> None:
    """Move by an offset in local space.

    Args:
        transform: The transform to move.
        translation: The offset to add to the local position.
    """
    transform.position += translation


def rotate(transform: Transform, angle_radians: float) -> None:
    """Turn by an angle in radians.

    Args:
        transform: The transform to turn.
        angle_radians: The angle to add to the local rotation. Use
            `math.radians()` to convert, or set `rotation_degrees`.
    """
    transform.rotation += angle_radians


def look_at(transform: Transform, target: Vector2) -> None:
    """Rotate so `forward` points at a world position.

    Args:
        transform: The transform to rotate.
        target: The world point to face.
    """
    direction = target - transform.world_position
    transform.world_rotation = math.atan2(direction.y, direction.x)


def distance_to(transform: Transform, other: Transform) -> float:
    """Return the world-space distance to another transform.

    Args:
        transform: The transform to measure from.
        other: The transform to measure to.

    Returns:
        The straight-line distance between world positions.
    """
    return transform.world_position.distance_to(other.world_position)


def local_to_world(transform: Transform, local_point: Vector2) -> Vector2:
    """Convert a point from this transform's local space to world space.

    Args:
        transform: The transform whose local space the point is in.
        local_point: The point in local space.

    Returns:
        The same point in world space.
    """
    transform._update_world_transform()

    scaled = Vector2(
        local_point.x * transform._world_scale.x,
        local_point.y * transform._world_scale.y,
    )
    rotated = scaled.rotated(transform._world_rotation)
    return rotated + transform._world_position


def world_to_local(transform: Transform, world_point: Vector2) -> Vector2:
    """Convert a point from world space to this transform's local space.

    Args:
        transform: The transform whose local space to convert into.
        world_point: The point in world space.

    Returns:
        The same point in local space, or the origin if either world scale
        axis is zero, which makes the transform non-invertible.
    """
    transform._update_world_transform()

    translated = world_point - transform._world_position
    unrotated = translated.rotated(-transform._world_rotation)
    if transform._world_scale.x == 0 or transform._world_scale.y == 0:
        return Vector2(0, 0)

    return Vector2(
        unrotated.x / transform._world_scale.x, unrotated.y / transform._world_scale.y
    )
