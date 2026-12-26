"""Syncs `SpatialTracked` entities into a `SpatialHash` every tick."""

from __future__ import annotations

from pyguara.common.components import Transform
from pyguara.common.spatial import SpatialHash
from pyguara.common.types import Vector2
from pyguara.ecs.component import Component
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.events.dispatcher import EventDispatcher
from pyguara.spatial.components import SpatialTracked


class SpatialIndexSystem:
    """Keeps a `SpatialHash` current with every `SpatialTracked` entity.

    An entity is inserted when it is new, has moved or has another mask, so
    a scene of things that stand still costs the index nothing. One that is
    removed, or loses either component, is dropped at once; one that is
    disabled, as `EntityPool` parks them, at the next update.

    The keys it inserts are its own: do not remove them, or clear the index,
    from elsewhere.
    """

    def __init__(
        self,
        entity_manager: EntityManager,
        index: SpatialHash[str],
        event_dispatcher: EventDispatcher,
    ) -> None:
        """Store collaborators and watch the manager for removals.

        Args:
            entity_manager: Source of `SpatialTracked` entities.
            index: The hash to keep in sync.
            event_dispatcher: Unused; removals come from `entity_manager`.
        """
        self._entity_manager = entity_manager
        self._index = index
        # What the index was last told of each entity.
        self._known: dict[str, tuple[Vector2, int]] = {}
        entity_manager.subscribe_entity_removed(self._on_entity_removed)
        for needed in (SpatialTracked, Transform):
            entity_manager.subscribe_component_removed(needed, self._on_untracked)

    def update(self, delta_time: float) -> None:
        """Give the index every tracked entity that changed.

        Args:
            delta_time: Unused; positions are read fresh from `Transform`
                every call, not integrated from a velocity here.
        """
        known, seen = self._known, 0
        for entity in self._entity_manager.get_entities_with(SpatialTracked, Transform):
            seen += 1
            position = entity.get_component(Transform).world_position
            mask = entity.get_component(SpatialTracked).mask
            last = known.get(entity.id)
            if last is not None and last[1] == mask:
                # By identity first: a transform nobody moved gives the very
                # position it gave before.
                if last[0] is position or last[0] == position:
                    continue
            self._index.insert(entity.id, position, mask)
            known[entity.id] = (position, mask)
        if seen != len(known):
            self._drop_missing()

    def _drop_missing(self) -> None:
        """Drop the entities that no longer match the query."""
        present = {
            entity.id
            for entity in self._entity_manager.get_entities_with(
                SpatialTracked, Transform
            )
        }
        for entity_id in [known for known in self._known if known not in present]:
            self._forget(entity_id)

    def _forget(self, entity_id: str) -> None:
        if self._known.pop(entity_id, None) is not None:
            self._index.remove(entity_id)

    def _on_entity_removed(self, entity: Entity) -> None:
        """Drop a removed entity's key from the index, if it was tracked."""
        self._forget(entity.id)

    def _on_untracked(self, entity: Entity, _: Component) -> None:
        """Drop an entity that lost a component it is tracked by."""
        self._forget(entity.id)

    def cleanup(self) -> None:
        """Stop watching the manager, and drop its entities from the index."""
        manager = self._entity_manager
        manager.unsubscribe_entity_removed(self._on_entity_removed)
        for needed in (SpatialTracked, Transform):
            manager.unsubscribe_component_removed(needed, self._on_untracked)
        for entity_id in list(self._known):
            self._forget(entity_id)
