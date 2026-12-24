"""System for managing platformer controller physics and state.

The PlatformerSystem updates PlatformerController components each frame,
handling ground detection, movement, jumping, and wall mechanics.

Movement is driven by `CharacterMover`, not the physics solver: a character
has no `RigidBody`/shape registered with the physics engine at all, only a
`CharacterBody` (velocity, ground state, knockback) and a `Collider` used
purely as a source of dimensions. Gravity is integrated here manually, since
nothing else does it for an entity with no physics body.
"""

from __future__ import annotations

from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.manager import EntityManager
from pyguara.kits.platformer_movement.controller import (
    PlatformerController,
    PlatformerInput,
    PlatformerState,
)
from pyguara.physics.bounds import character_bounds
from pyguara.physics.character_mover import CharacterMover
from pyguara.physics.components import CharacterBody, Collider, Pushable
from pyguara.physics.protocols import IPhysicsEngine
from pyguara.physics.solid_mover import SolidMover
from pyguara.physics.types import CollisionLayer

# Default half-extents for a character with no Collider -- matches the
# fallback the old raycast-based system used.
_DEFAULT_HALF_EXTENTS = Vector2(12.0, 20.0)

# Per-tick multiplier applied to a knockback's residual velocity while
# `CharacterBody.external_velocity_timer` is running. ~0.9 at 60Hz decays to
# under 0.2% of the original push within a second, which is fast enough to
# read as a hit rather than a launch, without a visible snap to zero.
EXTERNAL_VELOCITY_DECAY = 0.9


def apply_knockback(body: CharacterBody, velocity: Vector2, duration: float) -> None:
    """Override a character's velocity with a knockback for `duration` seconds.

    Consumed the way the doc that reasoned about this promised: as velocity,
    not an impulse. While the timer is running, `PlatformerSystem` ignores
    input-driven horizontal control and lets `velocity` decay back toward
    zero instead, with gravity still integrating into it underneath.

    Args:
        body: The character's CharacterBody.
        velocity: The knockback's initial velocity.
        duration: How long input control stays suppressed, in seconds.
    """
    body.velocity = velocity
    body.external_velocity = velocity
    body.external_velocity_timer = duration


class PlatformerSystem:
    """System that updates platformer controller movement and state.

    Ground/wall detection is by overlap probe, not raycast: a character has
    no shape of its own in the engine, so it can never detect itself, which
    is what let ground detection self-detect before this switch. Movement is
    swept by `CharacterMover`, so penetration cannot occur -- overlap is
    resolved before a step is committed, not after the fact.

    Attributes:
        _entity_manager: EntityManager for querying entities.
        _physics_engine: Physics engine for wall-probe overlap queries.
        _mover: CharacterMover doing the actual swept movement.
        _gravity: Manually integrated into each character's velocity, since
            an entity with no RigidBody gets none from the engine.
    """

    def __init__(
        self,
        entity_manager: EntityManager,
        physics_engine: IPhysicsEngine,
        gravity: Vector2 | None = None,
        solid_mover: SolidMover | None = None,
    ):
        """Initialize the platformer system.

        Args:
            entity_manager: EntityManager to access entities and components.
            physics_engine: Physics engine for wall-probe overlap queries.
            gravity: Downward acceleration integrated into each character's
                velocity every tick. Defaults to `(0, 900)`.
            solid_mover: Shoves a `Pushable` entity a character walks into.
                Without one, a pushable simply blocks like any other solid
                -- crates aren't a feature every game needs.
        """
        self._entity_manager = entity_manager
        self._physics_engine = physics_engine
        self._mover = CharacterMover(physics_engine)
        self._gravity = gravity if gravity is not None else Vector2(0, 900)
        self._solid_mover = solid_mover

    def update(self, delta_time: float) -> None:
        """Update all platformer controllers.

        Args:
            delta_time: Time elapsed since last update (seconds).
        """
        for entity in self._entity_manager.get_entities_with(
            PlatformerController, CharacterBody, Transform
        ):
            controller = entity.get_component(PlatformerController)
            body = entity.get_component(CharacterBody)
            transform = entity.get_component(Transform)
            collider = (
                entity.get_component(Collider)
                if entity.has_component(Collider)
                else None
            )
            # `character_bounds` applies `collider.offset`, so a collider
            # that does not sit on its entity's origin probes where
            # `debug_draw` already draws it. The offset is kept to undo on
            # the way back out: the mover works in collider-centre space,
            # and the transform's position is the entity's origin.
            centre, half_extents = character_bounds(
                transform, collider, _DEFAULT_HALF_EXTENTS
            )
            collider_offset = centre - transform.world_position
            layer = collider.layer if collider is not None else None

            # Consume this tick's movement/jump intent
            if controller.pending_input.move < 0:
                controller.facing_right = False
            elif controller.pending_input.move > 0:
                controller.facing_right = True
            controller.move_input = controller.pending_input.move
            if controller.pending_input.jump:
                controller._jump_requested = True
                controller.jump_buffer_timer = controller.jump_buffer

            # Ground/wall detection, from where the character ended up last
            # tick -- movement itself happens at the end of this one.
            self._update_ground_detection(
                controller, body, centre, half_extents, entity.id, layer
            )
            self._update_wall_detection(
                controller, centre, half_extents, entity.id, layer
            )

            self._update_timers(controller, delta_time)
            self._update_state(controller)

            self._integrate_gravity(body, delta_time)
            self._tick_knockback(body, delta_time)
            self._apply_movement(controller, body)
            self._handle_jump(controller, body)

            self._move(
                controller,
                body,
                transform,
                centre,
                collider_offset,
                half_extents,
                delta_time,
                entity.id,
                layer,
            )

            # Reset intent for next frame
            controller.pending_input = PlatformerInput()

    def reset_jump_state(self, controller: PlatformerController) -> None:
        """Reset a controller's jump-related state.

        Call this when a character lands or respawns.

        Args:
            controller: PlatformerController component.
        """
        controller._jump_requested = False
        controller.jump_buffer_timer = 0.0
        controller.coyote_timer = 0.0
        controller._can_double_jump = False
        controller._jump_used = False

    def _update_ground_detection(
        self,
        controller: PlatformerController,
        body: CharacterBody,
        centre: Vector2,
        half_extents: Vector2,
        entity_id: int | str,
        layer: CollisionLayer | None,
    ) -> None:
        """Detect ground with a one-pixel overlap probe, not a raycast.

        Args:
            controller: PlatformerController component.
            body: CharacterBody, whose `grounded` mirrors the result.
            centre: The collider's centre in world space, offset included.
            half_extents: The character's half width and half height.
            entity_id: The character, excluded from the probe. Harmless to
                pass even though the character has no shape to exclude --
                it just never matches.
            layer: What the character collides with, or None for everything.
        """
        hit = self._mover.probe(centre, half_extents, Vector2(0, 1), entity_id, layer)

        was_grounded = controller.is_grounded
        body.grounded = hit is not None
        controller.is_grounded = body.grounded

        # A grounded character has its jump back, however it got there.
        #
        # This is deliberately the *level* state, not the airborne->grounded
        # edge below. A jump blocked by a ceiling is consumed --
        # `_perform_jump` sets `_jump_used` -- without the character ever
        # leaving the ground, so the edge never fires again and the jump
        # stays spent for the rest of the run. Standing under a platform
        # with no headroom and pressing jump once was enough to lose it
        # permanently.
        #
        # Only `_jump_used` is cleared here, not the whole of
        # `reset_jump_state()`: that also wipes `jump_buffer_timer`, and
        # wiping it on every grounded tick would eat the buffered press
        # that the buffer exists to honour.
        if controller.is_grounded:
            controller._jump_used = False

        # Reset coyote time when landing
        if controller.is_grounded and not was_grounded:
            controller.coyote_timer = 0.0
            self.reset_jump_state(controller)

        # Start coyote time when leaving ground
        if not controller.is_grounded and was_grounded:
            controller.coyote_timer = controller.coyote_time

    def _update_wall_detection(
        self,
        controller: PlatformerController,
        centre: Vector2,
        half_extents: Vector2,
        entity_id: int | str,
        layer: CollisionLayer | None,
    ) -> None:
        """Detect walls with a small overlap query at upper-body height.

        Args:
            controller: PlatformerController component.
            centre: The collider's centre in world space, offset included.
            half_extents: The character's half width and half height.
            entity_id: The character, excluded so it cannot detect itself.
            layer: What the character collides with, or None for everything.
        """
        # A thin box at upper-body height, not the character's full height,
        # so a floor tile stepping up beside the character doesn't itself
        # read as a wall.
        ray_y_offset = -10  # Cast from upper body, not centre
        probe_half = Vector2(controller.wall_check_distance / 2, 10.0)

        def is_wall(side: float) -> bool:
            reach = Vector2(side * (half_extents.x + probe_half.x), ray_y_offset)
            # Out from the character's own side, the probe's full width.
            out = Vector2(side * 2 * probe_half.x, 0)
            found = self._physics_engine.overlap_box(
                centre + reach,
                probe_half,
                ignore_entity_id=entity_id,
                layer=layer,
                moving=out,
            )
            return found is not None

        controller.on_wall_left = is_wall(-1.0)
        controller.on_wall_right = is_wall(1.0)

    def _update_timers(
        self, controller: PlatformerController, delta_time: float
    ) -> None:
        """Update coyote time and jump buffer timers.

        Args:
            controller: PlatformerController component.
            delta_time: Time elapsed since last update.
        """
        # Update coyote timer
        if controller.coyote_timer > 0:
            controller.coyote_timer -= delta_time
            if controller.coyote_timer < 0:
                controller.coyote_timer = 0.0

        # Update jump buffer timer
        if controller.jump_buffer_timer > 0:
            controller.jump_buffer_timer -= delta_time
            if controller.jump_buffer_timer < 0:
                controller.jump_buffer_timer = 0.0

    def _update_state(self, controller: PlatformerController) -> None:
        """Update controller state machine.

        Args:
            controller: PlatformerController component.
        """
        if controller.is_grounded:
            controller.current_state = PlatformerState.GROUNDED
        elif (
            controller.wall_slide_enabled
            and not controller.is_grounded
            and (controller.on_wall_left or controller.on_wall_right)
        ):
            controller.current_state = PlatformerState.WALL_SLIDE
        else:
            controller.current_state = PlatformerState.AIRBORNE

    def _integrate_gravity(self, body: CharacterBody, delta_time: float) -> None:
        """Add gravity to vertical velocity.

        Nothing else does this for a character: it has no RigidBody for the
        physics engine to simulate, so unlike a dynamic body, its own
        velocity is the only place gravity can accumulate.

        Args:
            body: CharacterBody being integrated.
            delta_time: Time elapsed since last update.
        """
        body.velocity = Vector2(
            body.velocity.x, body.velocity.y + self._gravity.y * delta_time
        )

    def _tick_knockback(self, body: CharacterBody, delta_time: float) -> None:
        """Count down and decay an active knockback.

        Args:
            body: CharacterBody possibly mid-knockback.
            delta_time: Time elapsed since last update.
        """
        if body.external_velocity_timer <= 0.0:
            return

        body.external_velocity_timer = max(
            0.0, body.external_velocity_timer - delta_time
        )
        body.external_velocity = Vector2(
            body.external_velocity.x * EXTERNAL_VELOCITY_DECAY,
            body.external_velocity.y * EXTERNAL_VELOCITY_DECAY,
        )

    def _apply_movement(
        self, controller: PlatformerController, body: CharacterBody
    ) -> None:
        """Apply horizontal movement to the character's velocity.

        Args:
            controller: PlatformerController component.
            body: CharacterBody component.
        """
        current_velocity = body.velocity

        if body.external_velocity_timer > 0.0:
            # Knockback in progress: input control is suppressed. Gravity,
            # already integrated into current_velocity.y above, keeps
            # acting underneath it.
            body.velocity = Vector2(body.external_velocity.x, current_velocity.y)
            return

        # Calculate target horizontal velocity
        target_velocity_x = controller.move_input * controller.move_speed

        # Apply air control multiplier if airborne
        if controller.current_state != PlatformerState.GROUNDED:
            target_velocity_x *= controller.air_control

        # Instant stop when no input (prevents sliding and diagonal jumps)
        if controller.move_input == 0:
            new_velocity_x = 0.0
        else:
            # Don't push into walls when airborne -- on the ground, the
            # mover stops horizontal motion at the wall by construction.
            if not controller.is_grounded:
                if (
                    controller.on_wall_left
                    and controller.move_input < 0
                    or controller.on_wall_right
                    and controller.move_input > 0
                ):
                    new_velocity_x = 0.0
                else:
                    new_velocity_x = (
                        current_velocity.x
                        + (target_velocity_x - current_velocity.x)
                        * controller.acceleration
                    )
            else:
                # On ground, smoothly interpolate to target velocity
                new_velocity_x = (
                    current_velocity.x
                    + (target_velocity_x - current_velocity.x) * controller.acceleration
                )

        # Apply wall slide friction or normal fall speed clamping
        # In screen coords: positive Y is down, so falling = positive velocity.y
        if controller.current_state == PlatformerState.WALL_SLIDE:
            # Limit falling speed when wall sliding
            new_velocity_y = min(current_velocity.y, controller.wall_slide_speed)
        else:
            # Clamp falling speed to max (don't exceed terminal velocity)
            new_velocity_y = min(current_velocity.y, controller.max_fall_speed)

        body.velocity = Vector2(new_velocity_x, new_velocity_y)

    def _handle_jump(
        self, controller: PlatformerController, body: CharacterBody
    ) -> None:
        """Handle jump logic with coyote time and jump buffering.

        Args:
            controller: PlatformerController component.
            body: CharacterBody component.
        """
        # Check if jump was requested (either this frame or buffered)
        if not controller._jump_requested and controller.jump_buffer_timer <= 0:
            return

        # Wall jump takes priority
        if controller.can_wall_jump():
            self._perform_wall_jump(controller, body)
            return

        # Regular jump
        if controller.can_jump():
            self._perform_jump(controller, body)
            return

        # Clear jump request if couldn't jump
        controller._jump_requested = False

    def _perform_jump(
        self, controller: PlatformerController, body: CharacterBody
    ) -> None:
        """Execute a regular jump.

        Args:
            controller: PlatformerController component.
            body: CharacterBody component.
        """
        # Set upward velocity
        # If no horizontal input, don't preserve horizontal velocity (prevents diagonal jumps)
        if controller.move_input == 0:
            body.velocity = Vector2(0, -controller.jump_force)
        else:
            body.velocity = Vector2(body.velocity.x, -controller.jump_force)

        # Consume jump - mark as used to prevent air jumps
        controller._jump_requested = False
        controller._jump_used = True  # Can't jump again until landing
        controller.jump_buffer_timer = 0.0
        controller.coyote_timer = 0.0

    def _perform_wall_jump(
        self, controller: PlatformerController, body: CharacterBody
    ) -> None:
        """Execute a wall jump.

        Args:
            controller: PlatformerController component.
            body: CharacterBody component.
        """
        # Determine jump direction (away from wall)
        if controller.on_wall_left:
            jump_x = controller.wall_jump_force_x  # Jump right
        else:
            jump_x = -controller.wall_jump_force_x  # Jump left

        # Apply wall jump velocity
        body.velocity = Vector2(jump_x, -controller.wall_jump_force_y)

        # Consume jump
        controller._jump_requested = False
        controller.jump_buffer_timer = 0.0
        controller.coyote_timer = 0.0

    def _move(
        self,
        controller: PlatformerController,
        body: CharacterBody,
        transform: Transform,
        centre: Vector2,
        collider_offset: Vector2,
        half_extents: Vector2,
        delta_time: float,
        entity_id: int | str,
        layer: CollisionLayer | None,
    ) -> None:
        """Sweep the character by this tick's velocity and write back the result.

        Args:
            controller: PlatformerController giving the step height.
            body: CharacterBody providing velocity and the remainder
                accumulator, and receiving the updated remainder.
            transform: Transform receiving the resulting position.
            centre: The collider's centre in world space, offset included --
                the space the mover sweeps in.
            collider_offset: `Collider.offset`, subtracted from the result to
                get back to the entity's origin.
            half_extents: The character's half width and half height.
            delta_time: Time elapsed since last update.
            entity_id: The character, excluded from overlap tests.
            layer: What the character collides with, or None for everything.
        """
        origin = centre
        delta = body.velocity * delta_time
        on_ground = controller.is_grounded and delta.y >= 0
        step_height = controller.step_height if on_ground else 0
        result = self._mover.move(
            origin,
            half_extents,
            delta,
            body._remainder,
            entity_id,
            step_height,
            layer,
        )

        if self._solid_mover is not None:
            pushed = False
            if result.hit_x and self._push_if_pushable(
                result.blocking_x,
                Vector2(delta.x - (result.position.x - origin.x), 0),
                entity_id,
            ):
                pushed = True
            # Downward blocks only. `hit_y` fires on either a landing
            # (`delta.y > 0`) or a head-bump (`delta.y < 0`), and the
            # leftover motion below carries the sign of whichever it was --
            # so a character bonking its head under a crate asked
            # `SolidMover` to shove that crate *upward*, off whatever it was
            # resting on, and a KINEMATIC solid has no gravity to undo it.
            # Nothing about a head-bump makes a crate rise. The horizontal
            # branch has no such ambiguity: a push there is always away
            # from the character.
            if (
                result.hit_y
                and delta.y > 0
                and self._push_if_pushable(
                    result.blocking_y,
                    Vector2(0, delta.y - (result.position.y - origin.y)),
                    entity_id,
                )
            ):
                pushed = True
            if pushed:
                # The crate moved out of the way: retry the full move from
                # scratch rather than patching up the partial result -- one
                # retry is enough, since a crate itself only moves once per
                # push and cannot cascade further within this same tick.
                result = self._mover.move(
                    origin,
                    half_extents,
                    delta,
                    body._remainder,
                    entity_id,
                    step_height,
                    layer,
                )

        # A ceiling stops the rise. Without this the character keeps the
        # upward velocity it can no longer act on, and hangs against the
        # ceiling for the ~0.4s gravity needs to cancel it.
        #
        # A floor stops the fall just the same: gravity went on adding up
        # under a character standing still, and one walking off a ledge
        # dropped at its top speed from the first tick.
        if result.hit_y:
            body.velocity = Vector2(body.velocity.x, 0.0)

        # Back to origin space: the mover swept the collider's centre.
        transform.world_position = result.position - collider_offset
        body._remainder = result.remainder

    def _push_if_pushable(
        self,
        blocking_entity_id: int | str | None,
        remaining: Vector2,
        pusher_id: int | str,
    ) -> bool:
        """Ask SolidMover to shove whatever blocked a step, if it can be shoved.

        Args:
            blocking_entity_id: What `CharacterMover` found in the way, or
                None if nothing did.
            remaining: How much of this tick's requested motion the block
                left untravelled on that axis -- how far a push needs to
                clear it.
            pusher_id: The character doing the pushing, so `SolidMover`
                doesn't also react to its own push by shoving that same
                character back.

        Returns:
            True if the block was a `Pushable` entity and it moved.
        """
        if blocking_entity_id is None or (remaining.x == 0.0 and remaining.y == 0.0):
            return False
        entity = self._entity_manager.get_entity(str(blocking_entity_id))
        if entity is None or not entity.has_component(Pushable):
            return False
        assert self._solid_mover is not None  # guarded by the caller
        return self._solid_mover.try_move(entity, remaining, pusher_id=pusher_id)
