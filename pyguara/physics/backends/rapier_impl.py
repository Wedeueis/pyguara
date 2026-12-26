"""The physics engine: Rapier, in the native extension.

`RapierEngine` keeps `IPhysicsEngine`'s contract over a Rapier world held
in the native extension (`rust/src/physics.rs`).

A `max_force` on a joint other than a motor raises `NotImplementedError`.
`docs/physics/simulation.md` has what else to know.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pyguara.common.types import Rect, Vector2
from pyguara.log import get_logger
from pyguara.native import require_extension
from pyguara.physics.protocols import IPhysicsBody
from pyguara.physics.types import (
    BodyType,
    CollisionLayer,
    JointType,
    PhysicsMaterial,
    RaycastHit,
    ShapeType,
)

if TYPE_CHECKING:
    from pyguara.pyguara_core_rs import NativePhysicsWorld

logger = get_logger(__name__)

DEFAULT_SUBSTEPS = 4

_FULL_MASK = 0xFFFFFFFF
# What a box with no layer of its own is on: it meets everything.
_ANY_LAYER = (_FULL_MASK, _FULL_MASK, 0)

_KINDS = {BodyType.STATIC: 0, BodyType.KINEMATIC: 1, BodyType.DYNAMIC: 2}

_JOINT_KINDS = {
    JointType.PIN: 0,
    JointType.DISTANCE: 1,
    JointType.SPRING: 2,
    JointType.SLIDER: 3,
    JointType.GEAR: 4,
    JointType.MOTOR: 5,
}

# Collision event kinds, as `NativePhysicsWorld.take_events` reports them.
_BEGIN, _PERSIST, _END = 0, 1, 2


def _native_layer(layer: CollisionLayer | None) -> tuple[int, int, int] | None:
    """Give a layer as the native world takes it."""
    if layer is None:
        return None
    return (
        layer.category & _FULL_MASK,
        layer.mask & _FULL_MASK,
        layer.group & _FULL_MASK,
    )


class RapierBody:
    """A body in a `RapierEngine`, conforming to `IPhysicsBody`."""

    def __init__(self, engine: RapierEngine, handle: int, entity_id: int | str) -> None:
        """Wrap a native body handle.

        Args:
            engine: The engine that owns the body.
            handle: The native body handle.
            entity_id: The owning entity.
        """
        self._engine = engine
        self._handle = handle
        self.entity_id = entity_id

    @property
    def position(self) -> Vector2:
        """Get the body's world position."""
        x, y, _, _, _ = self._engine._world().state(self._handle)
        return Vector2(x, y)

    @position.setter
    def position(self, value: Vector2) -> None:
        """Set the body's world position."""
        self._engine._world().set_position(self._handle, value.x, value.y)

    @property
    def rotation(self) -> float:
        """Get the body's rotation in radians."""
        return float(self._engine._world().state(self._handle)[2])

    @rotation.setter
    def rotation(self, value: float) -> None:
        """Set the body's rotation in radians."""
        self._engine._world().set_rotation(self._handle, value)

    @property
    def velocity(self) -> Vector2:
        """Get the linear velocity."""
        _, _, _, vx, vy = self._engine._world().state(self._handle)
        return Vector2(vx, vy)

    @velocity.setter
    def velocity(self, value: Vector2) -> None:
        """Set the linear velocity."""
        self._engine._world().set_velocity(self._handle, value.x, value.y)

    @property
    def angular_velocity(self) -> float:
        """Get the spin, in radians per second."""
        return float(self._engine._world().angular_velocity(self._handle))

    @angular_velocity.setter
    def angular_velocity(self, value: float) -> None:
        """Set the spin, in radians per second."""
        self._engine._world().set_angular_velocity(self._handle, value)

    def set_enabled(self, enabled: bool) -> None:
        """Take the body out of the simulation and every query, or put it back."""
        self._engine._world().set_body_enabled(self._handle, enabled)

    def apply_force(self, force: Vector2, point: Vector2 | None = None) -> None:
        """Apply a force at a point in the body's frame, for all of the next step."""
        px, py = (point.x, point.y) if point else (0.0, 0.0)
        self._engine._world().apply_force(self._handle, force.x, force.y, px, py)

    def apply_impulse(self, impulse: Vector2, point: Vector2 | None = None) -> None:
        """Apply an instant impulse at a point in the body's frame."""
        px, py = (point.x, point.y) if point else (0.0, 0.0)
        self._engine._world().apply_impulse(self._handle, impulse.x, impulse.y, px, py)


class RapierJoint:
    """A joint in a `RapierEngine`."""

    def __init__(self, handle: int, joint_type: JointType) -> None:
        """Wrap a native joint handle.

        Args:
            handle: The native joint handle.
            joint_type: What kind of joint it is.
        """
        self.handle = handle
        self.joint_type = joint_type


class RapierEngine:
    """`IPhysicsEngine` over a native Rapier world."""

    def __init__(self, substeps: int = DEFAULT_SUBSTEPS) -> None:
        """Configure the engine; `initialize` builds the world.

        Args:
            substeps: Solver steps per `update()`, each of `delta_time /
                substeps`.

        Raises:
            ValueError: If `substeps` is below 1.
        """
        if substeps < 1:
            raise ValueError(f"substeps must be at least 1, got {substeps}")
        self._substeps = substeps
        self._native: NativePhysicsWorld | None = None
        self._collision_system: Any | None = None
        self._bodies: dict[int | str, RapierBody] = {}
        # Native owner slot <-> entity id. A slot, not the id itself,
        # because an entity id may be a string.
        self._owners: dict[int, int | str] = {}
        self._slots: dict[int | str, int] = {}
        self._released: list[int] = []
        self._next_slot = 1
        self._world_id = 0

    @property
    def world_id(self) -> int:
        """Which world this is: changes each time `initialize()` replaces it."""
        return self._world_id

    def new_world(self) -> RapierEngine:
        """Return another engine with these settings and a world of its own."""
        return RapierEngine(substeps=self._substeps)

    def _world(self) -> Any:
        """Return the native world.

        Raises:
            RuntimeError: If `initialize` has not run.
        """
        if self._native is None:
            raise RuntimeError(
                "Physics engine not initialized. Call initialize(gravity) first."
            )
        return self._native

    def _slot_of(self, entity_id: int | str | None) -> int | None:
        """Return the owner slot of an entity, or None."""
        return None if entity_id is None else self._slots.get(entity_id)

    def _entity_of(self, slot: int) -> int | str | None:
        """Return the entity owning a slot, or None."""
        return self._owners.get(slot)

    def initialize(self, gravity: Vector2) -> None:
        """Create the world with `gravity`, in pixels per second squared."""
        self._world_id += 1
        extension = require_extension("RapierEngine")
        self._native = extension.NativePhysicsWorld(
            gravity.x, gravity.y, self._substeps
        )
        self._native.set_reporting(self._collision_system is not None)
        self._bodies.clear()
        self._owners.clear()
        self._slots.clear()
        self._released.clear()

    def cleanup(self) -> None:
        """Drop the world and every body in it."""
        self._native = None
        self._bodies.clear()
        self._owners.clear()
        self._slots.clear()
        self._released.clear()
        self._collision_system = None

    def set_collision_system(self, collision_system: Any) -> None:
        """Route collision begin, persist and end to `collision_system`.

        None stops reporting, which also stops paying for it.
        """
        self._collision_system = collision_system
        if self._native is not None:
            self._native.set_reporting(collision_system is not None)

    def update(self, delta_time: float) -> None:
        """Step the world, then report the step's collisions in order.

        Events are reported after the step, not during it. A pair whose
        `on_collision_begin` returns False stops being resolved from the
        next solver step, not at once; it is still reported while it
        overlaps.
        """
        if self._native is None:
            return
        self._native.step(delta_time)
        self._dispatch(self._native.take_events())
        for slot in self._released:
            self._owners.pop(slot, None)
        self._released.clear()

    def _dispatch(self, events: list[tuple[Any, ...]]) -> None:
        """Hand the native events to the collision system."""
        system = self._collision_system
        if system is None:
            return
        for (
            kind,
            collider_a,
            collider_b,
            slot_a,
            slot_b,
            x,
            y,
            normal_x,
            normal_y,
            impulse,
            sensor_slot,
        ) in events:
            entity_a = self._entity_of(slot_a)
            entity_b = self._entity_of(slot_b)
            if entity_a is None or entity_b is None:
                continue
            sensor = None if sensor_slot is None else self._entity_of(sensor_slot)
            sensor_id = None if sensor is None else str(sensor)
            if kind == _END:
                system.on_collision_end(str(entity_a), str(entity_b), sensor_id)
                continue
            handler = (
                system.on_collision_begin
                if kind == _BEGIN
                else system.on_collision_persist
            )
            process = handler(
                str(entity_a),
                str(entity_b),
                Vector2(x, y),
                Vector2(normal_x, normal_y),
                impulse,
                sensor_id,
            )
            # A sensor resolves nothing, so there is nothing to stop.
            if not process and sensor_slot is None:
                self._world().suppress(collider_a, collider_b)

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
        """Create and register a new physics body.

        `mass` holds only until a collider with density is attached, which
        replaces it with the collider's own mass.

        Raises:
            RuntimeError: If the engine has not been initialized.
        """
        world = self._world()
        slot = self._next_slot
        self._next_slot += 1
        handle = world.create_body(
            _KINDS[body_type],
            position.x,
            position.y,
            mass,
            fixed_rotation,
            gravity_scale,
            slot,
        )
        body = RapierBody(self, handle, entity_id)
        self._bodies[entity_id] = body
        self._owners[slot] = entity_id
        self._slots[entity_id] = slot
        if linear_damping or angular_damping or continuous:
            self.configure_body(
                body,
                body_type,
                fixed_rotation,
                gravity_scale,
                linear_damping,
                angular_damping,
                continuous,
            )
        return body

    def destroy_body(self, body: IPhysicsBody) -> None:
        """Remove a body and its colliders.

        Raises:
            TypeError: If the handle is not one of this backend's bodies.
        """
        if not isinstance(body, RapierBody):
            raise TypeError(
                f"Invalid body handle for Rapier backend: expected RapierBody, "
                f"got {type(body).__name__}"
            )
        if self._native is None:
            return
        self._native.remove_body(body._handle)
        # The slot is kept until the end events that name it have been
        # reported, so it is released at the next update instead of now.
        self._bodies.pop(body.entity_id, None)
        slot = self._slots.pop(body.entity_id, None)
        if slot is not None:
            # The ends of its contacts are reported by the next update and
            # name this slot, so the mapping outlives the body until then.
            self._released.append(slot)

    @staticmethod
    def _own(body: IPhysicsBody) -> RapierBody:
        """Return `body` as this backend's own type.

        Raises:
            TypeError: If the handle is not one of this backend's bodies.
        """
        if not isinstance(body, RapierBody):
            raise TypeError(
                f"Invalid body handle for Rapier backend: expected RapierBody, "
                f"got {type(body).__name__}"
            )
        return body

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
        self._world().configure_body(
            self._own(body)._handle,
            _KINDS[body_type],
            fixed_rotation,
            gravity_scale,
            linear_damping,
            angular_damping,
            continuous,
        )

    def clear_shapes(self, body: IPhysicsBody, mass: float) -> None:
        """Remove a body's colliders; `mass` holds until it is given others."""
        self._world().clear_colliders(self._own(body)._handle, mass)

    def take_moved(self) -> list[tuple[int | str, Vector2, float]]:
        """Return dynamic bodies that moved since the last call."""
        owners = self._owners
        return [
            (owners[slot], Vector2(x, y), angle)
            for slot, x, y, angle in self._world().take_moved()
            if slot in owners
        ]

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
        """Attach a collider, solid from every side or one.

        A one-way collider drops each solver step's contacts whose normal
        does not leave its solid face.

        Raises:
            TypeError: If the handle is not one of this backend's bodies.
            ValueError: For a polygon or segment with too few points, or a
                polygon that encloses no area or crosses itself.
        """
        if not isinstance(body, RapierBody):
            raise TypeError(
                f"Invalid body handle for Rapier backend: expected RapierBody, "
                f"got {type(body).__name__}"
            )
        solid_face: tuple[float, float] | None = None
        if one_way:
            normal = one_way_normal if one_way_normal is not None else Vector2(0, -1)
            solid_face = (normal.x, normal.y)
        first = second = 0.0
        if shape_type is ShapeType.CIRCLE:
            first = dimensions[0]
        elif shape_type in (ShapeType.BOX, ShapeType.CAPSULE):
            first, second = dimensions[0], dimensions[1]
        return self._world().add_collider(
            body._handle,
            shape_type.name.lower(),
            first,
            second,
            offset.x,
            offset.y,
            material.friction,
            material.restitution,
            material.density,
            collision_layer.category & _FULL_MASK,
            collision_layer.mask & _FULL_MASK,
            collision_layer.group & _FULL_MASK,
            is_sensor,
            solid_face,
            [(point.x, point.y) for point in points or ()],
        )

    def _entities(self, slots: list[int]) -> list[int | str]:
        """Map owner slots to entity ids, dropping any no longer known."""
        found = [self._entity_of(slot) for slot in slots]
        return [entity for entity in found if entity is not None]

    def raycast(
        self,
        start: Vector2,
        end: Vector2,
        mask: int = _FULL_MASK,
        ignore_entity_id: int | str | None = None,
    ) -> RaycastHit | None:
        """Return the nearest solid hit along a segment, or None."""
        if self._native is None:
            return None
        hit = self._native.raycast(
            start.x,
            start.y,
            end.x,
            end.y,
            mask & _FULL_MASK,
            self._slot_of(ignore_entity_id),
        )
        return None if hit is None else self._hit(start, *hit)

    def raycast_all(
        self,
        start: Vector2,
        end: Vector2,
        mask: int = _FULL_MASK,
        ignore_entity_id: int | str | None = None,
    ) -> list[RaycastHit]:
        """Return every body a segment hits, nearest first, once each.

        A body with several shapes is hit where its nearest shape is.
        """
        if self._native is None:
            return []
        rows = self._native.raycast_all(
            start.x,
            start.y,
            end.x,
            end.y,
            mask & _FULL_MASK,
            self._slot_of(ignore_entity_id),
        )
        hits = []
        seen: set[int] = set()
        for x, y, normal_x, normal_y, slot in rows:
            # One row per collider, nearest first: a body's first is its hit.
            if slot in seen:
                continue
            seen.add(slot)
            hits.append(self._hit(start, x, y, normal_x, normal_y, slot))
        return hits

    def _hit(
        self,
        start: Vector2,
        x: float,
        y: float,
        normal_x: float,
        normal_y: float,
        slot: int,
    ) -> RaycastHit:
        """Describe where a ray from `start` met a body."""
        point = Vector2(x, y)
        return RaycastHit(
            position=point,
            normal=Vector2(normal_x, normal_y),
            distance=start.distance_to(point),
            entity_id=self._entity_of(slot),
        )

    def overlap_box(
        self,
        centre: Vector2,
        half_extents: Vector2,
        mask: int = _FULL_MASK,
        ignore_entity_id: int | str | None = None,
        *,
        layer: CollisionLayer | None = None,
        moving: Vector2 | None = None,
    ) -> int | str | None:
        """Return the first entity whose solid shape overlaps a box, or None."""
        if self._native is None:
            return None
        found = self._entities(
            self._native.overlap_box(
                centre.x,
                centre.y,
                half_extents.x,
                half_extents.y,
                mask & _FULL_MASK,
                self._slot_of(ignore_entity_id),
                _native_layer(layer),
                None if moving is None else (moving.x, moving.y),
            )
        )
        return found[0] if found else None

    def sweep_box(
        self,
        position: Vector2,
        half_extents: Vector2,
        delta: Vector2,
        remainder: Vector2,
        ignore_entity_id: int | str | None = None,
        layer: CollisionLayer | None = None,
    ) -> tuple[float, float, float, float, int | str | None, int | str | None] | None:
        """Run a whole `CharacterMover.move` natively.

        Each probe is answered as `overlap_box` answers it, so the move
        ends where the mover's own loop would.

        Args:
            position: Current centre of the box.
            half_extents: The probe's half extents, skin already removed.
            delta: Desired movement.
            remainder: Sub-pixel motion carried in.
            ignore_entity_id: Body to disregard.
            layer: The box's own layer, or None to be stopped by every solid.

        Returns:
            `(x, y, remainder_x, remainder_y, blocking_x, blocking_y)`, or
            None to leave the move to the caller's loop: for values that
            are not plain floats or ints, or a blocker no entity owns.
        """
        if self._native is None:
            return None
        kinds = (
            type(position.x),
            type(position.y),
            type(delta.x),
            type(delta.y),
            type(remainder.x),
            type(remainder.y),
        )
        for kind in kinds:
            if kind is not float and kind is not int:
                return None
        swept = self._native.sweep(
            position.x,
            position.y,
            half_extents.x,
            half_extents.y,
            delta.x,
            delta.y,
            remainder.x,
            remainder.y,
            self._slot_of(ignore_entity_id),
            _native_layer(layer),
        )
        if swept is None:
            return None
        x, y, remainder_x, remainder_y, slot_x, slot_y = swept
        blocking_x = None if slot_x is None else self._entity_of(slot_x)
        blocking_y = None if slot_y is None else self._entity_of(slot_y)
        if (slot_x is not None and blocking_x is None) or (
            slot_y is not None and blocking_y is None
        ):
            return None
        # The types the loop would have given: an int coordinate plus whole
        # steps is an int, and an int remainder plus an int distance stays
        # one unless a block reset it to 0.0.
        if kinds[0] is int:
            x = int(x)
        if kinds[1] is int:
            y = int(y)
        if kinds[2] is int and kinds[4] is int and blocking_x is None:
            remainder_x = int(remainder_x)
        if kinds[3] is int and kinds[5] is int and blocking_y is None:
            remainder_y = int(remainder_y)
        return x, y, remainder_x, remainder_y, blocking_x, blocking_y

    def step_bodies(
        self,
        rows: list[
            tuple[
                float,
                float,
                float,
                float,
                float,
                float,
                float,
                float,
                float,
                float,
                int | str,
                CollisionLayer | None,
            ]
        ],
        delta_time: float,
        skin: float,
    ) -> list[tuple[float, float, float, float] | None] | None:
        """Run `step_body` for many bodies in one native call.

        Args:
            rows: Per body, `(centre_x, centre_y, offset_x, offset_y, half_x,
                half_y, velocity_x, velocity_y, remainder_x, remainder_y,
                entity_id, layer)`, as `TopDownSystem` builds them.
            delta_time: Length of the step in seconds.
            skin: What the mover shrinks its probe by on each side.

        Returns:
            Per row, the body's new `(x, y, remainder_x, remainder_y)`, or
            None for a body to step the ordinary way. None for the whole
            call before `initialize`.
        """
        if self._native is None:
            return None
        slots = self._slots
        native_rows = [
            (*row[:10], slots.get(row[10]), _native_layer(row[11]) or _ANY_LAYER)
            for row in rows
        ]
        steps: list[tuple[float, float, float, float] | None] = (
            self._native.step_bodies(native_rows, delta_time, skin)
        )
        return steps

    def overlap_box_all(
        self,
        centre: Vector2,
        half_extents: Vector2,
        mask: int = _FULL_MASK,
        ignore_entity_id: int | str | None = None,
    ) -> list[int | str]:
        """Return every entity whose solid shape overlaps a box."""
        if self._native is None:
            return []
        return self._entities(
            self._native.overlap_box(
                centre.x,
                centre.y,
                half_extents.x,
                half_extents.y,
                mask & _FULL_MASK,
                self._slot_of(ignore_entity_id),
            )
        )

    def sensors_in_box(
        self, centre: Vector2, half_extents: Vector2, layer: CollisionLayer
    ) -> list[int | str]:
        """Return every entity whose sensor overlaps a box on a layer."""
        if self._native is None:
            return []
        return self._entities(
            self._native.sensors_in_box(
                centre.x,
                centre.y,
                half_extents.x,
                half_extents.y,
                layer.category & _FULL_MASK,
                layer.mask & _FULL_MASK,
            )
        )

    def overlap_circle(
        self,
        centre: Vector2,
        radius: float,
        mask: int = _FULL_MASK,
        ignore_entity_id: int | str | None = None,
    ) -> list[int | str]:
        """Return every entity whose solid shape overlaps a circle."""
        if self._native is None:
            return []
        return self._entities(
            self._native.overlap_circle(
                centre.x,
                centre.y,
                radius,
                mask & _FULL_MASK,
                self._slot_of(ignore_entity_id),
            )
        )

    def point_query(
        self,
        point: Vector2,
        mask: int = _FULL_MASK,
        ignore_entity_id: int | str | None = None,
    ) -> list[int | str]:
        """Return every entity whose solid shape contains a point, deepest first."""
        if self._native is None:
            return []
        return self._entities(
            self._native.point_query(
                point.x, point.y, mask & _FULL_MASK, self._slot_of(ignore_entity_id)
            )
        )

    def region_query(
        self,
        bounds: Rect,
        mask: int = _FULL_MASK,
        ignore_entity_id: int | str | None = None,
    ) -> list[int | str]:
        """Return every entity whose bounding box overlaps a rectangle."""
        if self._native is None:
            return []
        return self._entities(
            self._native.region_query(
                float(bounds.left),
                float(bounds.top),
                float(bounds.right),
                float(bounds.bottom),
                mask & _FULL_MASK,
                self._slot_of(ignore_entity_id),
            )
        )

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
        """Join two bodies with the constraint `joint_type` names.

        `PIN` is a rod at the anchors' current distance; `DISTANCE` is a
        stiff spring when its limits are equal and distance limits when
        not; `SPRING` rests at `min_distance`. `SLIDER`, `GEAR` and `MOTOR`
        start from how the bodies are turned when the joint is made.

        Raises:
            TypeError: If either handle is not one of this backend's bodies.
            ValueError: For a setting that is not finite, or a slider whose
                axis has no direction.
            NotImplementedError: For a `max_force` on anything but a motor,
                which Rapier can limit only on a motor.
        """
        if not isinstance(body_a, RapierBody) or not isinstance(body_b, RapierBody):
            raise TypeError(
                f"Invalid body handles for Rapier backend: expected RapierBody, "
                f"got {type(body_a).__name__} and {type(body_b).__name__}"
            )
        if max_force > 0 and joint_type is not JointType.MOTOR:
            raise NotImplementedError(
                f"The Rapier backend can limit the force of a MOTOR joint only, "
                f"not a {joint_type.name} joint; leave max_force at 0."
            )
        handle = self._world().create_joint(
            _JOINT_KINDS[joint_type],
            body_a._handle,
            body_b._handle,
            anchor_a.x,
            anchor_a.y,
            anchor_b.x,
            anchor_b.y,
            min_distance,
            max_distance,
            stiffness,
            damping,
            max_force,
            collide_connected,
            (axis.x, axis.y),
            ratio,
            motor_speed,
        )
        return RapierJoint(handle, joint_type)

    def destroy_joint(self, joint_handle: Any) -> None:
        """Remove a joint.

        Raises:
            TypeError: If the handle is not one of this backend's joints.
        """
        if not isinstance(joint_handle, RapierJoint):
            raise TypeError(
                f"Invalid joint handle for Rapier backend: expected RapierJoint, "
                f"got {type(joint_handle).__name__}"
            )
        if self._native is not None:
            self._native.remove_joint(joint_handle.handle)
