"""System for managing trigger volume state and events.

`Scene.use_physics()` registers it. It turns the engine's reports of what
overlaps a sensor into what is inside each `TriggerVolume`, minding whether
the volume is active and which tags it accepts.
"""

from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.events.dispatcher import EventDispatcher
from pyguara.physics.bounds import character_bounds
from pyguara.physics.components import Collider, RigidBody
from pyguara.physics.events import (
    OnTriggerEnter,
    OnTriggerExit,
    OnVolumeEnter,
    OnVolumeExit,
)
from pyguara.physics.physics_system import PhysicsSystem
from pyguara.physics.protocols import IPhysicsEngine
from pyguara.physics.trigger_volume import EntityTags, TriggerVolume
from pyguara.physics.types import BodyType


class TriggerSystem:
    """Keeps every `TriggerVolume` up to date, and says who enters and leaves.

    It gives a volume the sensor `Collider` and the body it needs, records who
    is inside, and dispatches `OnVolumeEnter` and `OnVolumeExit`. A character
    moved by a mover has a `Collider` and no `RigidBody`, so the engine reports
    nothing about it; this system looks for those itself, each tick there is a
    volume in the scene.
    """

    def __init__(
        self,
        entity_manager: EntityManager,
        event_dispatcher: EventDispatcher,
        physics_engine: IPhysicsEngine | None = None,
        physics_system: PhysicsSystem | None = None,
    ):
        """Initialize the trigger system.

        Args:
            entity_manager: EntityManager to access entities and components.
            event_dispatcher: Where trigger events come from and go to.
            physics_engine: Asked which volumes a character without a body is
                in. Without it, only bodies are seen.
            physics_system: Asked to bring the volumes up to date before the
                engine is. Without it, a new or moved one is a tick late.
        """
        self._entity_manager = entity_manager
        self._event_dispatcher = event_dispatcher
        self._engine = physics_engine
        self._physics_system = physics_system

        # Everything overlapping each volume, active or not and whatever its
        # tags, so switching one on finds who is there. A dict for its order.
        self._touching: dict[str, dict[str, None]] = {}
        self._was_active: dict[str, bool] = {}
        # Which volumes each character without a body was in last tick.
        self._swept: dict[str, set[str]] = {}

        self._event_dispatcher.subscribe(OnTriggerEnter, self._on_trigger_enter)
        self._event_dispatcher.subscribe(OnTriggerExit, self._on_trigger_exit)

    def update(self, delta_time: float) -> None:
        """Set up new volumes, follow characters, and notice switches.

        Args:
            delta_time: Time elapsed since last update (unused).
        """
        live: set[str] = set()
        for entity in self._entity_manager.get_entities_with(TriggerVolume):
            live.add(entity.id)
            if not entity.has_component(Collider):
                self._create_trigger_collider(entity)
            if not entity.has_component(RigidBody):
                self._create_trigger_body(entity)
        for gone in [key for key in self._touching if key not in live]:
            del self._touching[gone]
        for gone in [key for key in self._was_active if key not in live]:
            del self._was_active[gone]

        if self._engine is not None and (live or self._swept):
            self._follow_characters(self._engine, live)

        for entity_id in sorted(live):
            volume = self._volume(entity_id)
            if volume is None:
                continue
            was_active = self._was_active.get(entity_id, False)
            self._was_active[entity_id] = volume.active
            if volume.active and not was_active:
                self._switched_on(entity_id, volume)

    def _switched_on(self, volume_id: str, volume: TriggerVolume) -> None:
        """Start a volume afresh: whoever is in it now enters it."""
        volume.entities_inside.clear()
        for other in list(self._touching.get(volume_id, ())):
            self._enter(volume_id, volume, other)

    def _follow_characters(self, engine: IPhysicsEngine, volumes: set[str]) -> None:
        """Report the characters without a body that came into or left a volume."""
        found: dict[str, set[str]] = {}
        synced = self._physics_system is None
        if volumes:
            for entity in self._entity_manager.get_entities_with(
                Collider, Transform, without=(RigidBody,)
            ):
                collider = entity.get_component(Collider)
                if collider.is_sensor:
                    continue
                if not synced and self._physics_system is not None:
                    self._physics_system.sync_kinematic_transforms()
                    synced = True
                centre, half_extents = character_bounds(
                    entity.get_component(Transform), collider, Vector2(0, 0)
                )
                inside = engine.sensors_in_box(centre, half_extents, collider.layer)
                if inside:
                    found[entity.id] = {str(i) for i in inside} & volumes
        for other in sorted(self._swept.keys() | found.keys()):
            before = self._swept.get(other, set())
            now = found.get(other, set())
            for volume_id in sorted(before - now):
                self._event_dispatcher.dispatch(OnTriggerExit(volume_id, other))
            for volume_id in sorted(now - before):
                self._event_dispatcher.dispatch(OnTriggerEnter(volume_id, other))
        self._swept = {other: inside for other, inside in found.items() if inside}

    def _create_trigger_collider(self, entity: Entity) -> None:
        """Create a sensor Collider for a TriggerVolume entity.

        Args:
            entity: Entity with TriggerVolume component.
        """
        trigger_volume = entity.get_component(TriggerVolume)

        # Create sensor collider matching the trigger volume shape
        collider = Collider(
            shape_type=trigger_volume.shape_type,
            dimensions=trigger_volume.dimensions.copy(),
            points=list(trigger_volume.points),
            is_sensor=True,  # Critical: must be a sensor
        )

        entity.add_component(collider)

    def _create_trigger_body(self, entity: Entity) -> None:
        """Give a bodyless TriggerVolume entity a static RigidBody.

        ``PhysicsSystem`` only registers shapes for entities that have a
        ``RigidBody``; without one the sensor Collider is never added to the
        simulation and no trigger event ever fires. A trigger that needs to
        move (mounted on a platform, say) should carry its own KINEMATIC
        body -- this only fills in the common stationary case.

        Args:
            entity: Entity with TriggerVolume but no RigidBody.
        """
        entity.add_component(RigidBody(body_type=BodyType.STATIC))

    def _volume(self, entity_id: str) -> TriggerVolume | None:
        """The entity's volume, or None if it has none or is gone."""
        entity = self._entity_manager.get_entity(entity_id)
        if entity is None or not entity.has_component(TriggerVolume):
            return None
        return entity.get_component(TriggerVolume)

    def _on_trigger_enter(self, event: OnTriggerEnter) -> None:
        """Note an overlap that began, and let the entity in if it may."""
        volume = self._volume(event.trigger_entity)
        if volume is None:
            return
        self._touching.setdefault(event.trigger_entity, {})[event.other_entity] = None
        # Switched on since the last tick: `update` starts it afresh, and
        # everyone in it enters once.
        was_active = self._was_active.setdefault(event.trigger_entity, volume.active)
        if volume.active and was_active:
            self._enter(event.trigger_entity, volume, event.other_entity)

    def _enter(self, volume_id: str, volume: TriggerVolume, other_id: str) -> None:
        """Let an entity into an active volume, if its tags match."""
        if not volume.active or other_id in volume.entities_inside:
            return
        if volume.tags:
            other = self._entity_manager.get_entity(other_id)
            tags = (
                other.get_component(EntityTags).tags
                if other is not None and other.has_component(EntityTags)
                else None
            )
            if not volume.matches_tags(tags):
                return
        volume.entities_inside.add(other_id)
        if volume.one_shot:
            volume.active = False
        self._event_dispatcher.dispatch(OnVolumeEnter(volume_id, other_id, source=self))

    def _on_trigger_exit(self, event: OnTriggerExit) -> None:
        """Note an overlap that ended, active or not."""
        self._touching.get(event.trigger_entity, {}).pop(event.other_entity, None)
        volume = self._volume(event.trigger_entity)
        if volume is None or event.other_entity not in volume.entities_inside:
            return
        volume.entities_inside.discard(event.other_entity)
        self._event_dispatcher.dispatch(
            OnVolumeExit(event.trigger_entity, event.other_entity, source=self)
        )

    def cleanup(self) -> None:
        """Stop listening for overlaps, and forget those there are."""
        self._event_dispatcher.unsubscribe(OnTriggerEnter, self._on_trigger_enter)
        self._event_dispatcher.unsubscribe(OnTriggerExit, self._on_trigger_exit)
        self._touching.clear()
        self._was_active.clear()
        self._swept.clear()

    def clear_all_triggers(self) -> None:
        """Clear all entities from all trigger volumes.

        Useful for resetting game state or transitioning scenes.
        """
        for entity in self._entity_manager.get_entities_with(TriggerVolume):
            trigger_volume = entity.get_component(TriggerVolume)
            trigger_volume.entities_inside.clear()

    def get_triggers_containing(self, entity_id: str) -> list:
        """Get all trigger volumes that contain a specific entity.

        Args:
            entity_id: Entity ID to search for.

        Returns:
            List of entities with TriggerVolume containing the entity.
        """
        triggers = []
        for entity in self._entity_manager.get_entities_with(TriggerVolume):
            trigger_volume = entity.get_component(TriggerVolume)
            if trigger_volume.contains_entity(entity_id):
                triggers.append(entity)
        return triggers
