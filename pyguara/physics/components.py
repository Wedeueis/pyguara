"""ECS components for physics."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Self, TypedDict, Unpack

from pyguara.common.types import Vector2
from pyguara.ecs.component import BaseComponent
from pyguara.physics.protocols import IPhysicsBody
from pyguara.physics.types import (
    BodyType,
    CollisionLayer,
    PhysicsMaterial,
    ShapeType,
    checked_sizes,
)


class ColliderOptions(TypedDict, total=False):
    """What every shape of `Collider` can be given, by keyword."""

    offset: Vector2
    material: PhysicsMaterial
    layer: CollisionLayer
    is_sensor: bool
    one_way: bool
    one_way_normal: Vector2


@dataclass
class Collider(BaseComponent):
    """Component defining the collision shape.

    Make one with `Collider.box(32, 48)`, `circle()`, `capsule()`,
    `polygon()` or `segment()`, which take what their shape needs and every
    other field by keyword.

    Attributes:
        shape_type: Geometric shape.
        dimensions: `[radius]` for a circle, `[width, height]` for a box or a
            capsule. In world pixels: `Transform.scale` does not resize it.
        points: The outline of a `POLYGON` or the line of a `SEGMENT`, around
            the entity's position. Unused by the other shapes.
        offset: Local offset from the RigidBody center.
        one_way: Solid from one side only. A character jumping from below
            passes through and then lands on top -- the drop-through platform
            every 2D platformer has. The engine rejects the contact each
            step the other body is on the pass-through side.
        one_way_normal: Which side is solid, in world space. Defaults to
            `(0, -1)`: up the screen, i.e. a platform you land on from above.
            Ignored unless `one_way` is set.
    """

    shape_type: ShapeType = ShapeType.BOX
    dimensions: list[float] = field(default_factory=lambda: [32.0, 32.0])
    offset: Vector2 = field(default_factory=lambda: Vector2(0, 0))
    material: PhysicsMaterial = field(default_factory=PhysicsMaterial)
    layer: CollisionLayer = field(default_factory=CollisionLayer)
    is_sensor: bool = False
    one_way: bool = False
    one_way_normal: Vector2 = field(default_factory=lambda: Vector2(0, -1))
    points: list[Vector2] = field(default_factory=list)

    @classmethod
    def box(
        cls, width: float, height: float, **options: Unpack[ColliderOptions]
    ) -> Self:
        """Make a rectangle, centred on the entity.

        Raises:
            ValueError: If a side is not a finite number above 0.
        """
        sides = checked_sizes(width=width, height=height)
        return cls(shape_type=ShapeType.BOX, dimensions=sides, **options)

    @classmethod
    def circle(cls, radius: float, **options: Unpack[ColliderOptions]) -> Self:
        """Make a circle, centred on the entity.

        Raises:
            ValueError: If the radius is not a finite number above 0.
        """
        return cls(
            shape_type=ShapeType.CIRCLE,
            dimensions=checked_sizes(radius=radius),
            **options,
        )

    @classmethod
    def capsule(
        cls, width: float, height: float, **options: Unpack[ColliderOptions]
    ) -> Self:
        """Make a box whose shorter sides are half circles.

        Args:
            width: From side to side.
            height: From end to end, the round parts included.
            **options: Any other field of a collider.

        Raises:
            ValueError: If a side is not a finite number above 0.
        """
        sides = checked_sizes(width=width, height=height)
        return cls(shape_type=ShapeType.CAPSULE, dimensions=sides, **options)

    @classmethod
    def polygon(
        cls, points: Iterable[Vector2], **options: Unpack[ColliderOptions]
    ) -> Self:
        """Make a solid outline, convex or not, around the entity.

        Raises:
            ValueError: If there are fewer than three points.
        """
        outline = list(points)
        if len(outline) < 3:
            raise ValueError(f"a polygon needs three points, got {len(outline)}")
        return cls(shape_type=ShapeType.POLYGON, points=outline, **options)

    @classmethod
    def segment(
        cls, points: Iterable[Vector2], **options: Unpack[ColliderOptions]
    ) -> Self:
        """Make an open line with no thickness, such as terrain.

        Raises:
            ValueError: If there are fewer than two points.
        """
        line = list(points)
        if len(line) < 2:
            raise ValueError(f"a segment needs two points, got {len(line)}")
        return cls(shape_type=ShapeType.SEGMENT, points=line, **options)


@dataclass
class ExtraColliders(BaseComponent):
    """More shapes for an entity's body, beside its `Collider`.

    For a body no single shape fits: an L-shaped wall, a tank with a round
    turret. Each keeps its own material, layer and sensor flag.

    Attributes:
        colliders: The additional shapes.
    """

    colliders: list[Collider] = field(default_factory=list)


@dataclass
class RigidBody(BaseComponent):
    """Component representing a physical object.

    After changing a field of this or of a `Collider` on a live entity, call
    `entity_manager.notify_component_changed()`, and the simulation follows.

    Attributes:
        mass: The mass of the body (default 1.0).
        body_type: Static, Dynamic, or Kinematic.
        fixed_rotation: If True, physics won't rotate the object.
        gravity_scale: Scale factor for gravity applied to this body.
        linear_damping: How fast it slows down by itself, as drag would. 0
            never does; at 1 it loses about 63% of its speed in a second.
        angular_damping: The same for its spin.
        continuous: Never let it pass through a moving body, however fast it
            goes. For bullets: it costs more. Nothing passes through a static
            body, whatever this says.
    """

    # Dataclass fields
    mass: float = 1.0
    body_type: BodyType = BodyType.DYNAMIC
    fixed_rotation: bool = False
    gravity_scale: float = 1.0
    linear_damping: float = 0.0
    angular_damping: float = 0.0
    continuous: bool = False

    # Internal handle (injected by system)
    _body_handle: IPhysicsBody | None = field(default=None, repr=False)
    # What the body starts with, set before the system has made it.
    _start_velocity: Vector2 | None = field(default=None, init=False, repr=False)
    _start_spin: float = field(default=0.0, init=False, repr=False)

    @property
    def velocity(self) -> Vector2:
        """How it is moving, in pixels a second. Set it to move the body."""
        if self._body_handle is not None:
            return self._body_handle.velocity
        return self._start_velocity or Vector2(0, 0)

    @velocity.setter
    def velocity(self, value: Vector2) -> None:
        if self._body_handle is not None:
            self._body_handle.velocity = value
        else:
            self._start_velocity = value

    @property
    def angular_velocity(self) -> float:
        """How fast it is turning, in radians a second, clockwise."""
        if self._body_handle is not None:
            return self._body_handle.angular_velocity
        return self._start_spin

    @angular_velocity.setter
    def angular_velocity(self, value: float) -> None:
        if self._body_handle is not None:
            self._body_handle.angular_velocity = value
        else:
            self._start_spin = value

    @property
    def handle(self) -> IPhysicsBody | None:
        """Access the underlying physics body interface."""
        return self._body_handle


@dataclass
class CharacterBody(BaseComponent):
    """A character moved by `CharacterMover`, not the physics solver.

    Replaces `RigidBody` for a platformer character: there is no shape
    registered with the physics engine at all, so the character cannot
    detect its own collider (the self-detection bug class this audit found
    for ground rays becomes structurally impossible rather than guarded
    against) and solver friction is never asked to carry or push it --
    `SolidSystem`/`SolidMover` do that explicitly instead.

    Attributes:
        velocity: Current velocity in pixels/second. `PlatformerSystem`
            integrates gravity into this itself, since nothing else does
            for an entity with no physics body.
        grounded: Whether the character is currently resting on something.
            Set every tick from `CharacterMover.probe()`, not from
            `MoveResult.grounded` -- a resting character often has zero
            vertical velocity, and a move of zero distance never attempts
            a step to report blocked.
        riding: Entity id of the `MovingSolid` currently carrying this
            character, or None. Lets `SolidSystem` recognise the same
            platform across ticks rather than re-detecting a rider fresh
            every frame.
        squished: Set when a solid pushed this character somewhere with no
            free space at all. The game decides what that means; nothing
            here clears it automatically.
        external_velocity: A knockback velocity overriding normal input
            control while `external_velocity_timer` is running.
        external_velocity_timer: Seconds remaining on the current
            knockback. Ticks down to zero in `PlatformerSystem.update()`.
    """

    velocity: Vector2 = field(default_factory=lambda: Vector2(0, 0))
    grounded: bool = field(default=False, init=False)
    riding: int | str | None = field(default=None, init=False)
    squished: bool = field(default=False, init=False)

    external_velocity: Vector2 = field(
        default_factory=lambda: Vector2(0, 0), init=False
    )
    external_velocity_timer: float = field(default=0.0, init=False)

    _remainder: Vector2 = field(default_factory=lambda: Vector2(0, 0), repr=False)

    @property
    def remainder(self) -> Vector2:
        """The part of a pixel it has moved by but not been moved to yet.

        Give it to `CharacterMover.move()`, and keep the one it returns.
        """
        return self._remainder

    @remainder.setter
    def remainder(self, remainder: Vector2) -> None:
        self._remainder = remainder


@dataclass
class MovingSolid(BaseComponent):
    """Marks an entity whose motion should carry and push actors.

    A `MovingSolid` is still an ordinary `RigidBody`/`Collider` as far as
    the physics engine is concerned (so genuinely dynamic bodies -- debris, ragdolls
    -- keep colliding with it normally); `SolidSystem` additionally moves
    any `CharacterBody` resting on or in the way of it by the same delta
    each tick it moves, using `SolidMover`.
    """


@dataclass
class Pushable(BaseComponent):
    """Marks a `MovingSolid` a character can shove, not just ride or block on.

    When `CharacterMover` finds its sweep blocked by a `Pushable` entity,
    it asks `SolidMover` to move that entity by the remaining delta first:
    if the pushable can move, the character continues behind it; if the
    pushable is itself blocked, the character stops too.
    """
