"""Move a solid, carrying and pushing whatever it touches.

Riders are found by their position before the solid moves and carried by the
same delta. Any other actor its new footprint overlaps is pushed clear along
the axis it moves on, except by a solid their layers do not collide with, or
the open side of a one-way one. An actor is placed, not swept, and then
checked against everything but that solid; one that is not clear has been
squished, which is reported for the game to decide.
"""

from __future__ import annotations

import time

from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.events.dispatcher import EventDispatcher
from pyguara.physics.bounds import character_bounds, collider_bounds
from pyguara.physics.character_mover import SKIN
from pyguara.physics.components import CharacterBody, Collider
from pyguara.physics.events import OnActorSquished
from pyguara.physics.protocols import IPhysicsEngine
from pyguara.physics.types import layers_collide

# How close a resting gap can be and still count as riding. Matches the
# mover's own SKIN allowance: a swept actor settles within this of a
# surface, not necessarily at an exact zero gap.
RIDE_TOLERANCE = 1.0

_DEFAULT_HALF_EXTENTS = Vector2(12.0, 20.0)


def _collider(entity: Entity) -> Collider | None:
    """The entity's collider, if it has one."""
    return entity.get_component(Collider) if entity.has_component(Collider) else None


def _solid_bounds(entity: Entity) -> tuple[Vector2, Vector2]:
    """`(centre, half_extents)` of the box around a solid, turned as it is."""
    return collider_bounds(
        entity.get_component(Transform), _collider(entity), _DEFAULT_HALF_EXTENTS
    )


def _actor_bounds(entity: Entity) -> tuple[Vector2, Vector2]:
    """`(centre, half_extents)` of the box an actor's own mover sweeps."""
    return character_bounds(
        entity.get_component(Transform), _collider(entity), _DEFAULT_HALF_EXTENTS
    )


def _shrink(half: Vector2) -> Vector2:
    """Apply the same skin allowance CharacterMover queries with."""
    return Vector2(max(half.x - SKIN, 0.01), max(half.y - SKIN, 0.01))


def _is_riding(
    actor_pos: Vector2, actor_half: Vector2, solid_pos: Vector2, solid_half: Vector2
) -> bool:
    """Report whether an actor rests on top of a solid, before it moves."""
    within_x = abs(actor_pos.x - solid_pos.x) < actor_half.x + solid_half.x
    actor_bottom = actor_pos.y + actor_half.y
    solid_top = solid_pos.y - solid_half.y
    return within_x and abs(actor_bottom - solid_top) <= RIDE_TOLERANCE


def _overlap(
    actor_pos: Vector2, actor_half: Vector2, solid_pos: Vector2, solid_half: Vector2
) -> bool:
    """Report whether an actor and a solid are more than touching."""
    clear = actor_half + solid_half - Vector2(SKIN, SKIN)
    return (
        abs(actor_pos.x - solid_pos.x) < clear.x
        and abs(actor_pos.y - solid_pos.y) < clear.y
    )


def _push_delta(
    actor_pos: Vector2,
    actor_half: Vector2,
    solid_pos: Vector2,
    solid_half: Vector2,
    solid_delta: Vector2,
) -> Vector2:
    """How far to shove an actor clear of a solid's new footprint.

    Along whichever axis the solid is actually moving -- the one it would
    feel like being pushed by -- resolving the smaller of the two overlaps
    first when it moves on both.
    """
    overlap_x = (actor_half.x + solid_half.x) - abs(actor_pos.x - solid_pos.x)
    overlap_y = (actor_half.y + solid_half.y) - abs(actor_pos.y - solid_pos.y)
    if overlap_x <= 0 or overlap_y <= 0:
        return Vector2(0, 0)

    if solid_delta.x != 0 and (solid_delta.y == 0 or overlap_x <= overlap_y):
        return Vector2(overlap_x if solid_delta.x > 0 else -overlap_x, 0)
    if solid_delta.y != 0:
        return Vector2(0, overlap_y if solid_delta.y > 0 else -overlap_y)
    return Vector2(0, 0)


class SolidMover:
    """Carries and pushes `CharacterBody` actors as a solid moves.

    Attributes:
        _entity_manager: Source of actor entities to check each move.
        _engine: Used only for the post-move squish check.
        _dispatcher: Notified of a squish, if given.
    """

    def __init__(
        self,
        entity_manager: EntityManager,
        engine: IPhysicsEngine,
        dispatcher: EventDispatcher | None = None,
    ) -> None:
        """Store collaborators.

        Args:
            entity_manager: Source of actor entities.
            engine: Physics engine, for the squish overlap check.
            dispatcher: Receives `OnActorSquished`, if given.
        """
        self._entity_manager = entity_manager
        self._engine = engine
        self._dispatcher = dispatcher

    def move_solid(
        self,
        solid_entity: Entity,
        delta: Vector2,
        exclude_entity_id: int | str | None = None,
    ) -> None:
        """Carry/push every actor touched by `solid_entity`'s move.

        Args:
            solid_entity: The solid, already at its destination Transform
                this tick -- this reacts to that displacement, it doesn't
                apply it.
            delta: How far `solid_entity` moved this tick.
            exclude_entity_id: Skip this actor entirely. Set when the solid's
                own motion was itself a character pushing it (`try_move`):
                that character's position is that sweep's to decide, not
                this reactive pass's -- without excluding it, a pushed
                crate would also shove back at whoever just pushed it.
        """
        if delta.x == 0.0 and delta.y == 0.0:
            return

        solid = _collider(solid_entity)
        solid_centre, solid_half = _solid_bounds(solid_entity)
        solid_pos_before = solid_centre - delta
        solid_pos_after = solid_centre
        pushing, rideable = delta, True
        if solid is not None and solid.one_way:
            face = solid.one_way_normal
            pushing = face * max(delta.dot(face), 0.0)
            rideable = face.y < 0.0

        for actor in self._entity_manager.get_entities_with(
            CharacterBody, Transform, Collider
        ):
            if actor.id == solid_entity.id or actor.id == exclude_entity_id:
                continue
            body = actor.get_component(CharacterBody)
            transform = actor.get_component(Transform)
            layer = actor.get_component(Collider).layer
            if solid is not None and not layers_collide(layer, solid.layer):
                continue
            centre, half = _actor_bounds(actor)

            if rideable and _is_riding(centre, half, solid_pos_before, solid_half):
                self._displace(actor, body, transform, delta, solid_entity.id)
                body.riding = solid_entity.id
                continue

            if pushing is not delta and _overlap(
                centre, half, solid_pos_before, solid_half
            ):
                continue  # Passing through a one-way solid already.
            push = _push_delta(centre, half, solid_pos_after, solid_half, pushing)
            if push.x != 0.0 or push.y != 0.0:
                self._displace(actor, body, transform, push, solid_entity.id)

    def try_move(
        self, entity: Entity, delta: Vector2, pusher_id: int | str | None = None
    ) -> bool:
        """Attempt to move a `Pushable` solid by `delta`.

        Used when a character's own movement is blocked by a pushable
        entity: `PlatformerSystem` asks this before deciding whether the
        character itself gets to continue.

        Args:
            entity: The pushable solid.
            delta: The distance a character tried to push it.
            pusher_id: The character doing the pushing, excluded from the
                reactive carry/push pass below -- its own position is that
                character's own sweep to decide, not this one's.

        Returns:
            True if the push succeeded -- its Transform moved, and
            whatever else was riding or in the way of *it* was
            carried/pushed in turn. False if something else blocks it, in
            which case its Transform is left exactly where it started.
        """
        transform = entity.get_component(Transform)
        collider = _collider(entity)
        centre, half = _solid_bounds(entity)
        origin = transform.position
        transform.world_position = transform.world_position + delta

        # The box is tested at the collider's centre, which moved with the
        # transform; `transform.position` alone is the entity's origin.
        blocker = self._engine.overlap_box(
            centre + delta,
            _shrink(half),
            ignore_entity_id=entity.id,
            layer=collider.layer if collider is not None else None,
            moving=delta,
        )
        if blocker is not None:
            transform.position = origin
            return False

        self.move_solid(entity, delta, exclude_entity_id=pusher_id)
        return True

    def _displace(
        self,
        actor: Entity,
        body: CharacterBody,
        transform: Transform,
        delta: Vector2,
        solid_id: int | str,
    ) -> None:
        """Move an actor directly and check what that left it overlapping."""
        transform.world_position = transform.world_position + delta
        centre, half = _actor_bounds(actor)
        blocker = self._engine.overlap_box(
            centre,
            _shrink(half),
            ignore_entity_id=solid_id,
            layer=actor.get_component(Collider).layer,
            moving=delta,
        )
        if blocker is not None:
            body.squished = True
            if self._dispatcher is not None:
                self._dispatcher.dispatch(
                    OnActorSquished(
                        entity_id=str(actor.id),
                        solid_entity_id=str(solid_id),
                        timestamp=time.time(),
                        source=self,
                    )
                )
