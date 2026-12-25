"""Interfaces for physics engine adapters."""

from typing import Any, Protocol, runtime_checkable

from pyguara.common.types import Rect, Vector2
from pyguara.physics.types import (
    BodyType,
    CollisionLayer,
    JointType,
    PhysicsMaterial,
    RaycastHit,
    ShapeType,
)


@runtime_checkable
class IPhysicsBody(Protocol):
    """Interface for a physics body handle."""

    @property
    def position(self) -> Vector2:
        """Get the body's world position."""
        ...

    @position.setter
    def position(self, value: Vector2) -> None:
        """Set the body's world position."""
        ...

    @property
    def rotation(self) -> float:
        """Get the body's rotation in radians, as `Transform.rotation` is."""
        ...

    @rotation.setter
    def rotation(self, value: float) -> None:
        """Set the body's rotation in radians."""
        ...

    @property
    def velocity(self) -> Vector2:
        """Get the linear velocity."""
        ...

    @velocity.setter
    def velocity(self, value: Vector2) -> None:
        """Set the linear velocity."""
        ...

    @property
    def angular_velocity(self) -> float:
        """Get the spin, in radians per second."""
        ...

    @angular_velocity.setter
    def angular_velocity(self, value: float) -> None:
        """Set the spin, in radians per second."""
        ...

    def set_enabled(self, enabled: bool) -> None:
        """Take the body out of the simulation and every query, or put it back."""
        ...

    def apply_force(self, force: Vector2, point: Vector2 | None = None) -> None:
        """Apply a force to the body, for the whole of the next `update()`."""
        ...

    def apply_impulse(self, impulse: Vector2, point: Vector2 | None = None) -> None:
        """Apply an instant impulse to the body."""
        ...


@runtime_checkable
class IPhysicsEngine(Protocol):
    """Interface for the core physics simulation engine."""

    @property
    def world_id(self) -> int:
        """Which world this is: changes each time `initialize()` replaces it."""
        ...

    def new_world(self) -> "IPhysicsEngine":
        """Return another engine with these settings and a world of its own."""
        ...

    def initialize(self, gravity: Vector2) -> None:
        """Initialize the physics world."""
        ...

    def cleanup(self) -> None:
        """Destroy the physics world and free resources."""
        ...

    def set_collision_system(self, collision_system: Any) -> None:
        """Register the object that collision callbacks are routed to.

        The engine calls `on_collision_begin`/`_persist`/`_end` on it for
        every contact pair. `bootstrap.py` wires the `CollisionSystem` here
        after construction.
        """
        ...

    def update(self, delta_time: float) -> None:
        """Step the simulation forward."""
        ...

    def create_body(
        self,
        entity_id: int | str,
        body_type: BodyType,
        position: Vector2,
        mass: float = 1.0,
        fixed_rotation: bool = False,
        gravity_scale: float = 1.0,
        linear_damping: float = 0.0,
        angular_damping: float = 0.0,
        continuous: bool = False,
    ) -> IPhysicsBody:
        """Create and register a new physics body."""
        ...

    def destroy_body(self, body: IPhysicsBody) -> None:
        """Remove a body from the simulation."""
        ...

    def configure_body(
        self,
        body: IPhysicsBody,
        body_type: BodyType,
        fixed_rotation: bool,
        gravity_scale: float,
        linear_damping: float = 0.0,
        angular_damping: float = 0.0,
        continuous: bool = False,
    ) -> None:
        """Change what a body is, keeping its position, velocity and joints."""
        ...

    def clear_shapes(self, body: IPhysicsBody, mass: float) -> None:
        """Remove a body's collision shapes, before giving it others.

        Args:
            body: The body to strip.
            mass: Its mass until a shape with density gives it one.
        """
        ...

    def take_moved(self) -> list[tuple[int | str, Vector2, float]]:
        """Return `(entity_id, position, rotation)` of dynamic bodies that moved.

        Moved since the last call, so a body at rest costs nothing here.
        """
        ...

    def add_shape(
        self,
        body: IPhysicsBody,
        shape_type: ShapeType,
        dimensions: list[float],
        offset: Vector2,
        material: PhysicsMaterial,
        collision_layer: CollisionLayer,
        is_sensor: bool,
        one_way: bool = False,
        one_way_normal: Vector2 | None = None,
        points: list[Vector2] | None = None,
    ) -> Any:
        """Attach a collision shape to a body.

        Args:
            body: The body to attach to.
            shape_type: Which shape; see `ShapeType`.
            dimensions: Radius, or width and height.
            offset: Local offset from the body's centre.
            material: Friction, restitution and density.
            collision_layer: Category, mask and group filtering.
            is_sensor: Detect overlaps without blocking.
            one_way: Solid from one side only.
            one_way_normal: Which side is solid, in world space. Defaults to
                `(0, -1)` -- up the screen -- when `one_way` is set.
            points: A polygon's outline or a segment's line, around `offset`.

        Returns:
            The backend's shape object.
        """
        ...

    def raycast(
        self,
        start: Vector2,
        end: Vector2,
        mask: int = 0xFFFFFFFF,
        ignore_entity_id: int | str | None = None,
    ) -> RaycastHit | None:
        """Cast a ray in the physics world.

        Args:
            start: Ray origin in world space.
            end: Ray end in world space.
            mask: Collision mask; shapes outside it are ignored.
            ignore_entity_id: Skip hits on this entity's own body. A character
                casting to find the ground beneath its feet starts the ray at
                its own edge and would otherwise detect itself.

        Returns:
            The nearest hit, or None.
        """
        ...

    def overlap_box(
        self,
        centre: Vector2,
        half_extents: Vector2,
        mask: int = 0xFFFFFFFF,
        ignore_entity_id: int | str | None = None,
        *,
        layer: CollisionLayer | None = None,
        moving: Vector2 | None = None,
    ) -> int | str | None:
        """Report which entity's solid shape an axis-aligned box overlaps.

        The question a character mover asks before committing a step: "if I
        were here, would I be inside something, and if so, what?" Knowing
        *what* -- not just whether -- is what lets a mover recognise a
        pushable crate rather than merely stopping at it. Sensors do not
        count -- they are meant to be passed through. Single-hit by design:
        this is the mover's per-step primitive and stops at the first solid.
        Use `overlap_box_all` when every overlapping entity is wanted.

        Args:
            centre: Box centre in world space.
            half_extents: Half width and half height.
            mask: Collision mask; shapes outside it are ignored.
            ignore_entity_id: Body to disregard, normally the mover itself.
            layer: The box's own layer, in place of `mask`: only shapes it
                collides with are found, as between two bodies.
            moving: The step that brought the box here. A one-way shape then
                counts only where the step enters it by its solid face;
                without it, one counts like any other.

        Returns:
            The entity id of the first solid, non-sensor shape found
            overlapping, or None if the box is clear.
        """
        ...

    def overlap_box_all(
        self,
        centre: Vector2,
        half_extents: Vector2,
        mask: int = 0xFFFFFFFF,
        ignore_entity_id: int | str | None = None,
    ) -> list[int | str]:
        """Report every entity whose solid shape an axis-aligned box overlaps.

        The multi-hit sibling of `overlap_box`: a box-shaped melee swing, a
        marquee selection in an editor, "everything on this tile". Sensors
        are skipped. A multi-shape entity is reported once.

        Args:
            centre: Box centre in world space.
            half_extents: Half width and half height.
            mask: Collision mask; shapes outside it are ignored.
            ignore_entity_id: Body to disregard.

        Returns:
            Entity ids of the solid, non-sensor shapes the box overlaps, in
            no guaranteed order. Empty when the box is clear.
        """
        ...

    def sensors_in_box(
        self, centre: Vector2, half_extents: Vector2, layer: CollisionLayer
    ) -> list[int | str]:
        """Report every entity whose sensor an axis-aligned box overlaps.

        What `TriggerSystem` asks for a character moved by a mover, which has
        no body for the engine to report.

        Args:
            centre: Box centre in world space.
            half_extents: Half width and half height.
            layer: The layer the box is on. A sensor counts when each
                detects the other's layer.

        Returns:
            Entity ids, in no guaranteed order.
        """
        ...

    def overlap_circle(
        self,
        centre: Vector2,
        radius: float,
        mask: int = 0xFFFFFFFF,
        ignore_entity_id: int | str | None = None,
    ) -> list[int | str]:
        """Report every entity whose solid shape a circle overlaps.

        Explosion radius, melee arc, "which enemies are within aggro range".
        Sensors are skipped. A multi-shape entity is reported once.

        Args:
            centre: Circle centre in world space.
            radius: Circle radius.
            mask: Collision mask; shapes outside it are ignored.
            ignore_entity_id: Body to disregard, normally the source.

        Returns:
            Entity ids of the solid, non-sensor shapes the circle overlaps,
            in no guaranteed order. Empty when nothing is in range.
        """
        ...

    def point_query(
        self,
        point: Vector2,
        mask: int = 0xFFFFFFFF,
        ignore_entity_id: int | str | None = None,
    ) -> list[int | str]:
        """Report every entity whose solid shape contains a world point.

        Click-picking: "what is under the cursor?". Sensors are skipped. A
        multi-shape entity is reported once. Results are ordered with the
        most deeply enclosing shape first, so `result[0]` is the best pick
        when several shapes stack under the point.

        Args:
            point: The world-space point to test.
            mask: Collision mask; shapes outside it are ignored.
            ignore_entity_id: Body to disregard.

        Returns:
            Entity ids under the point, most-enclosed first. Empty when the
            point is in open space.
        """
        ...

    def region_query(
        self,
        bounds: Rect,
        mask: int = 0xFFFFFFFF,
        ignore_entity_id: int | str | None = None,
    ) -> list[int | str]:
        """Report every entity whose *bounding box* overlaps a rectangle.

        The cheapest spatial test there is: it compares axis-aligned
        bounding boxes and never the shapes themselves, so a circle or a
        rotated polygon whose box reaches into `bounds` is reported even
        when the shape does not. Use it to cut a large world down to a
        candidate set fast, then confirm each with `overlap_box_all`,
        `overlap_circle` or a per-entity check. Sensors are skipped.

        Args:
            bounds: The world-space rectangle to test against.
            mask: Collision mask; shapes outside it are ignored.
            ignore_entity_id: Body to disregard.

        Returns:
            Entity ids whose bounding box overlaps `bounds`, in no
            guaranteed order. Empty when the rectangle is clear.
        """
        ...

    def raycast_all(
        self,
        start: Vector2,
        end: Vector2,
        mask: int = 0xFFFFFFFF,
        ignore_entity_id: int | str | None = None,
    ) -> list[RaycastHit]:
        """Cast a ray and return every shape along it, nearest first.

        A piercing shot or a hitscan laser that passes through several
        targets, where `raycast` (nearest hit only) would stop at the first.
        Sensors are skipped, matching `raycast`.

        Args:
            start: Ray origin in world space.
            end: Ray end in world space.
            mask: Collision mask; shapes outside it are ignored.
            ignore_entity_id: Skip hits on this entity's own body.

        Returns:
            Every hit between `start` and `end`, ordered by distance from
            `start`. Empty when the ray hits nothing.
        """
        ...

    def create_joint(
        self,
        body_a: IPhysicsBody,
        body_b: IPhysicsBody,
        joint_type: JointType,
        anchor_a: Vector2,
        anchor_b: Vector2,
        min_distance: float,
        max_distance: float,
        stiffness: float,
        damping: float,
        max_force: float,
        collide_connected: bool,
        *,
        axis: Vector2 = Vector2(1.0, 0.0),
        ratio: float = 1.0,
        motor_speed: float = 0.0,
    ) -> Any:
        """Create a joint/constraint between two bodies.

        Args:
            body_a: First physics body.
            body_b: Second physics body.
            joint_type: Type of joint (PIN, DISTANCE, SPRING, etc.).
            anchor_a: Local anchor point on body A.
            anchor_b: Local anchor point on body B.
            min_distance: Minimum distance (for DISTANCE joints), or the
                least position along `axis` (for SLIDER joints).
            max_distance: The greatest of either.
            stiffness: Spring stiffness (for SPRING joints).
            damping: Spring damping (for SPRING joints).
            max_force: Maximum force limit, a torque for MOTOR (0 = infinite).
            collide_connected: Allow connected bodies to collide.
            axis: The direction a SLIDER slides in, in body A's frame.
            ratio: How far B turns for each radian A does (for GEAR joints).
            motor_speed: B's spin relative to A, in radians per second (for
                MOTOR joints).

        Returns:
            Physics engine-specific joint handle.
        """
        ...

    def destroy_joint(self, joint_handle: Any) -> None:
        """Remove a joint from the simulation.

        Args:
            joint_handle: Physics engine-specific joint handle.
        """
        ...
