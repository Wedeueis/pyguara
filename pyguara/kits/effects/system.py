"""Ticks every active `Effect` and removes any that has run its course."""

from __future__ import annotations

from pyguara.ecs.component import Component
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.events.dispatcher import EventDispatcher
from pyguara.kits.effects.container import EffectContainer, remove_effect


class EffectSystem:
    """Ticks every `EffectContainer` entity's effects, expiring as needed.

    An effect also ends, and has `on_remove()` called, when its entity or its
    container is removed and when the system itself is: what it set up, such
    as an event subscription, does not outlive what it was set up for.
    """

    def __init__(
        self, entity_manager: EntityManager, dispatcher: EventDispatcher
    ) -> None:
        """Store collaborators.

        Args:
            entity_manager: Source of `EffectContainer` entities.
            dispatcher: Forwarded to each removed effect's `on_remove()`.
        """
        self._entity_manager = entity_manager
        self._dispatcher = dispatcher
        entity_manager.subscribe_entity_removed(self._on_entity_removed)
        entity_manager.subscribe_component_removed(
            EffectContainer, self._on_container_removed
        )

    def cleanup(self) -> None:
        """End every effect, and stop watching for removals."""
        self._entity_manager.unsubscribe_entity_removed(self._on_entity_removed)
        self._entity_manager.unsubscribe_component_removed(
            EffectContainer, self._on_container_removed
        )
        for entity in self._entity_manager.get_entities_with(EffectContainer):
            self._end_all(entity.id, entity.get_component(EffectContainer))

    def _on_entity_removed(self, entity: Entity) -> None:
        if entity.has_component(EffectContainer):
            self._end_all(entity.id, entity.get_component(EffectContainer))

    def _on_container_removed(self, entity: Entity, container: Component) -> None:
        assert isinstance(container, EffectContainer)
        self._end_all(entity.id, container)

    def _end_all(self, entity_id: str, container: EffectContainer) -> None:
        for effect in list(container.effects):
            remove_effect(self._dispatcher, entity_id, container, effect)

    def update(self, dt: float) -> None:
        """Advance every active effect by `dt`, removing any now expired.

        Iterates a snapshot of each container's effect list, since
        `remove_effect()` mutates it in place -- removing a just-expired
        effect mid-iteration must not skip the one after it. One that another
        effect's tick removed is not ticked.
        """
        for entity in self._entity_manager.get_entities_with(EffectContainer):
            container = entity.get_component(EffectContainer)
            for effect in list(container.effects):
                if effect not in container.effects:
                    continue
                effect.update(dt)
                if effect.is_expired:
                    remove_effect(self._dispatcher, entity.id, container, effect)
