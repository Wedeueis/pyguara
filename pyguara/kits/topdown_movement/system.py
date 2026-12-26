"""System driving `TopDownBody`: solid collision plus actor separation.

Solid collide-and-slide reuses `CharacterMover` exactly as `PlatformerSystem`
does -- it is already generic, with no gravity assumption, so an arbitrary
(including 8-directional) velocity slides along walls the same way
platformer motion does. Actor-vs-actor separation is the genuinely new
mechanism `CharacterMover` doesn't provide: two actors closer than the sum
of their `separation_radius` are pushed directly apart, positionally,
rather than blocked like a solid.
"""

from __future__ import annotations

from pyguara.common.components import Transform
from pyguara.common.spatial import SpatialHash
from pyguara.common.types import Vector2
from pyguara.ecs.manager import EntityManager
from pyguara.kits.topdown_movement.body import TopDownBody
from pyguara.physics.bounds import character_bounds, local_bounds
from pyguara.physics.character_mover import SKIN, CharacterMover
from pyguara.physics.components import Collider
from pyguara.physics.protocols import IPhysicsEngine
from pyguara.spatial.components import SpatialTracked

# Default half-extents for a character with no Collider -- matches the
# fallback PlatformerSystem uses for the same situation.
_DEFAULT_HALF_EXTENTS = Vector2(12.0, 12.0)

# A pair exactly on top of each other has no direction to separate along;
# push along an arbitrary fixed axis rather than divide by zero.
_DEGENERATE_PUSH_DIRECTION = Vector2(1.0, 0.0)

# The scalar types the native step computes exactly as Python would.
_PLAIN_NUMBERS = frozenset((float, int))


def step_body(
    mover: CharacterMover,
    entity_id: str,
    body: TopDownBody,
    transform: Transform,
    collider: Collider | None,
    delta_time: float,
) -> None:
    """Move one body by its velocity for one step, sliding along solids.

    This is everything a body's motion depends on apart from separation. A networked
    client replays it to predict its own character, so the host and the replay can't
    drift apart.

    Args:
        mover: Does the swept movement.
        entity_id: The body's entity, which its own collider must not block.
        body: Holds the velocity and the sub-pixel remainder.
        transform: Holds the position.
        collider: The entity's collider, or None to use the default box.
        delta_time: Length of the step in seconds.
    """
    # The collider's centre, not the entity's origin: `offset` moves the box the
    # mover sweeps, and is subtracted again on the way out.
    centre, half_extents = character_bounds(transform, collider, _DEFAULT_HALF_EXTENTS)
    collider_offset = collider.offset if collider else Vector2(0.0, 0.0)
    result = mover.move(
        centre,
        half_extents,
        body.velocity * delta_time,
        body._remainder,
        entity_id,
        layer=collider.layer if collider else None,
    )
    transform.world_position = result.position - collider_offset
    before, body._remainder = body._remainder, result.remainder
    if result.hit_x or result.hit_y:
        # From where it was put, as the batched step has it: the same last bit.
        made = transform.world_position + collider_offset - centre
        _slide(
            mover,
            entity_id,
            body,
            transform,
            half_extents,
            collider,
            collider_offset,
            before.x + body.velocity.x * delta_time - made.x if result.hit_x else 0.0,
            before.y + body.velocity.y * delta_time - made.y if result.hit_y else 0.0,
        )


def _slide(
    mover: CharacterMover,
    entity_id: str,
    body: TopDownBody,
    transform: Transform,
    half_extents: Vector2,
    collider: Collider | None,
    offset: Vector2,
    lost_x: float,
    lost_y: float,
) -> None:
    """Spend the motion a solid stopped along it, where it is diagonal."""
    position, unspent = mover.slide(
        transform.world_position + offset,
        half_extents,
        Vector2(lost_x, lost_y),
        entity_id,
        collider.layer if collider else None,
    )
    transform.world_position = position - offset
    remainder = body._remainder
    body._remainder = Vector2(
        unspent.x if lost_x else remainder.x, unspent.y if lost_y else remainder.y
    )


class TopDownSystem:
    """Moves every `TopDownBody` and separates overlapping actors.

    Attributes:
        _entity_manager: EntityManager for querying entities.
        _mover: CharacterMover doing the actual swept movement.
        _spatial_index: Source of nearby-actor candidates for separation.
    """

    def __init__(
        self,
        entity_manager: EntityManager,
        physics_engine: IPhysicsEngine,
        spatial_index: SpatialHash[str],
    ) -> None:
        """Store collaborators.

        Args:
            entity_manager: EntityManager to access entities and components.
            physics_engine: Physics engine for the mover's overlap queries.
            spatial_index: Broad-phase index `SpatialIndexSystem` keeps in
                sync; queried here to find separation candidates. An actor
                must carry `SpatialTracked` (as well as `TopDownBody`) to
                take part in separation, in either direction.
        """
        self._entity_manager = entity_manager
        self._mover = CharacterMover(physics_engine)
        self._spatial_index = spatial_index
        # An engine that can step many bodies in one call says so by having
        # `step_bodies`, exactly as `sweep_box` is offered to the mover:
        # optional, free to decline any body, and never the reference.
        self._step_bodies = getattr(physics_engine, "step_bodies", None)

    def update(self, delta_time: float) -> None:
        """Move every `TopDownBody`, then separate overlapping actors.

        Args:
            delta_time: Time elapsed since last update (seconds).
        """
        moving: list[tuple[str, TopDownBody, Transform, Collider | None]] = []
        for entity in self._entity_manager.get_entities_with(TopDownBody, Transform):
            body = entity.get_component(TopDownBody)
            if body.moved_elsewhere:
                continue
            moving.append(
                (
                    entity.id,
                    body,
                    entity.get_component(Transform),
                    (
                        entity.get_component(Collider)
                        if entity.has_component(Collider)
                        else None
                    ),
                )
            )

        if self._step_bodies is not None and type(delta_time) is float:
            moving = self._step_batched(moving, delta_time)
        for entity_id, body, transform, collider in moving:
            step_body(self._mover, entity_id, body, transform, collider, delta_time)

        self._separate_actors()

    def _step_batched(
        self,
        moving: list[tuple[str, TopDownBody, Transform, Collider | None]],
        delta_time: float,
    ) -> list[tuple[str, TopDownBody, Transform, Collider | None]]:
        """Step what the engine can in one call; return what it could not.

        Exact: each body the engine answers for ends where `step_body` would
        have put it, to the bit. The engine only answers while every solid is
        static, so the order bodies are stepped in cannot matter.

        A body is left for `step_body` if its transform has a parent, its
        centre is not a pair of floats, or its velocity or remainder is not a plain `float` or `int` (a NumPy
        scalar, say): the ordinary path computes in the body's own types, and
        a native double cannot.

        Args:
            moving: `(entity_id, body, transform, collider)` per body to move.
            delta_time: Length of the step in seconds.

        Returns:
            The bodies still to be stepped, in their original order.
        """
        rows = []
        batched = []
        rest = []
        for entry in moving:
            entity_id, body, transform, collider = entry
            if collider is None:
                centre_x, centre_y = transform.position
                offset_x = offset_y = 0.0
                half_x, half_y = _DEFAULT_HALF_EXTENTS
            else:
                position = transform.position
                offset, half = local_bounds(collider)
                offset_x, offset_y = offset
                centre_x = position[0] + offset_x
                centre_y = position[1] + offset_y
                half_x, half_y = half
            velocity = body.velocity
            remainder = body._remainder
            if (
                transform.parent is not None
                or type(centre_x) is not float
                or type(centre_y) is not float
                or type(velocity[0]) not in _PLAIN_NUMBERS
                or type(velocity[1]) not in _PLAIN_NUMBERS
                or type(remainder[0]) not in _PLAIN_NUMBERS
                or type(remainder[1]) not in _PLAIN_NUMBERS
            ):
                rest.append(entry)
                continue
            rows.append(
                (
                    centre_x,
                    centre_y,
                    offset_x,
                    offset_y,
                    half_x,
                    half_y,
                    velocity[0],
                    velocity[1],
                    remainder[0],
                    remainder[1],
                    entity_id,
                    collider.layer if collider else None,
                )
            )
            batched.append(entry)
        if not rows:
            return moving
        assert self._step_bodies is not None
        steps = self._step_bodies(rows, delta_time, SKIN)
        # A list and nothing else: None is the engine declining, and a test
        # double answers to any name with something that is not an answer.
        if type(steps) is not list or len(steps) != len(rows):
            return moving
        for entry, row, step in zip(batched, rows, steps, strict=True):
            if step is None:
                rest.append(entry)
                continue
            x, y, remainder_x, remainder_y = step
            body, transform = entry[1], entry[2]
            transform.position = Vector2(x, y)
            body._remainder = Vector2(remainder_x, remainder_y)
            asked_x = row[8] + row[6] * delta_time
            asked_y = row[9] + row[7] * delta_time
            made_x, made_y = x + row[2] - row[0], y + row[3] - row[1]
            # A whole pixel asked for and not made: a solid stopped it.
            hit_x = round(asked_x) != round(made_x)
            hit_y = round(asked_y) != round(made_y)
            if hit_x or hit_y:
                _slide(
                    self._mover,
                    entry[0],
                    body,
                    transform,
                    Vector2(row[4], row[5]),
                    entry[3],
                    Vector2(row[2], row[3]),
                    asked_x - made_x if hit_x else 0.0,
                    asked_y - made_y if hit_y else 0.0,
                )
        return rest

    def _separate_actors(self) -> None:
        """Push every overlapping, separation-enabled actor pair apart.

        Each pair is resolved once, from the one whose id sorts first.
        """
        actors: dict[str, tuple[TopDownBody, Transform, Collider | None]] = {}
        for entity in self._entity_manager.get_entities_with(
            TopDownBody, Transform, SpatialTracked
        ):
            body = entity.get_component(TopDownBody)
            if body.separation_radius <= 0:
                continue
            collider = (
                entity.get_component(Collider)
                if entity.has_component(Collider)
                else None
            )
            actors[entity.id] = body, entity.get_component(Transform), collider
        # The index finds centres, so a search has to reach the widest actor
        # that could be touching.
        largest = max(
            (body.separation_radius for body, _, _ in actors.values()), default=0.0
        )
        # Where each actor that has been pushed was before any of it.
        start: dict[str, Vector2] = {}

        for actor_id, (body, transform, _) in actors.items():
            radius = body.separation_radius
            # Sorted: the index answers in set order, which string hashing
            # changes per process, and each push moves what the next one
            # sees. Unsorted, a seeded game wouldn't repeat.
            for other_id in sorted(
                self._spatial_index.query_radius(
                    transform.world_position, radius + largest
                )
            ):
                if other_id <= actor_id or other_id not in actors:
                    continue
                other_body, other_transform, _ = actors[other_id]
                at, other_at = transform.world_position, other_transform.world_position
                offset = other_at - at
                distance = offset.magnitude
                overlap = radius + other_body.separation_radius - distance
                if overlap <= 0:
                    continue
                direction = (
                    offset.normalize()
                    if distance > 1e-6
                    else _DEGENERATE_PUSH_DIRECTION
                )
                push = direction * (overlap / 2)
                start.setdefault(actor_id, at)
                start.setdefault(other_id, other_at)
                transform.world_position = at - push
                other_transform.world_position = other_at + push

        for actor_id, position in start.items():
            _, transform, collider = actors[actor_id]
            self._stop_at_solids(actor_id, transform, collider, position)

    def _stop_at_solids(
        self,
        entity_id: str,
        transform: Transform,
        collider: Collider | None,
        start: Vector2,
    ) -> None:
        """Take back what of a push the solids do not allow.

        Args:
            entity_id: The actor.
            transform: Holds where it was pushed to, and receives the result.
            collider: Its collider, or None to use the default box.
            start: Where it was before.
        """
        centre, half_extents = character_bounds(
            transform, collider, _DEFAULT_HALF_EXTENTS
        )
        push = transform.world_position - start
        layer = collider.layer if collider else None
        # A push shorter than the box passes over nothing it does not touch
        # where it ends, so the end is all there is to look at.
        if (
            abs(push.x) <= 2 * half_extents.x
            and abs(push.y) <= 2 * half_extents.y
            and self._mover.fits(centre, half_extents, push, entity_id, layer)
        ):
            return
        came_from = centre - push
        result = self._mover.move(
            came_from, half_extents, push, entity_id=entity_id, layer=layer
        )
        if result.hit_x or result.hit_y:
            transform.world_position = start + (result.position - came_from)
