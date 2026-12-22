"""System that turns ``Joint`` components into live physics constraints.

``Joint`` is a plain data component; on its own it does nothing. ``JointSystem``
is what reads it, asks the physics engine to create the matching constraint
once both connected bodies exist, and tears the constraint down again when
either entity, its body or the ``Joint`` itself goes away.

Like ``PhysicsSystem``, this is an opt-in system: a game that uses joints
creates one and ticks it each fixed step, after ``PhysicsSystem.update()`` so
that both bodies have been registered with the backend.

Usage:
    joint_system = JointSystem(engine, entity_manager, event_dispatcher)

    def fixed_update(self, fixed_dt: float) -> None:
        self.physics_system.update(fixed_dt)
        self.joint_system.update(fixed_dt)
"""

from typing import Any

from pyguara.ecs.component import Component
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.events.dispatcher import EventDispatcher
from pyguara.log import get_logger
from pyguara.physics.components import RigidBody
from pyguara.physics.joints import Joint
from pyguara.physics.protocols import IPhysicsEngine

logger = get_logger(__name__)


class JointSystem:
    """Creates and destroys physics constraints for ``Joint`` components.

    A ``Joint`` lives on one entity and names a second by id. The
    constraint is created once both entities have a ``RigidBody`` whose
    backend body exists; until then the joint is pending and retried on
    the next ``update()``. The backend handle is stored on
    ``Joint._joint_handle`` and in a table keyed by owner id.

    Attributes:
        _engine: The physics engine backend.
        _entity_manager: EntityManager for resolving the target entity.
        _handles: Owner entity id -> backend joint handle, for live joints.
    """

    def __init__(
        self,
        engine: IPhysicsEngine,
        entity_manager: EntityManager,
        event_dispatcher: EventDispatcher,
    ) -> None:
        """Initialise the joint system and watch its manager for removals.

        Args:
            engine: The physics engine backend.
            entity_manager: EntityManager to resolve target entities.
            event_dispatcher: Unused; removals come from `entity_manager`.
        """
        self._engine = engine
        self._entity_manager = entity_manager
        self._handles: dict[str, Any] = {}

        entity_manager.subscribe_entity_removed(self._on_entity_removed)
        entity_manager.subscribe_component_removed(RigidBody, self._on_body_removed)

    def update(self, delta_time: float) -> None:
        """Create pending constraints and drop ones whose component is gone.

        Args:
            delta_time: Fixed timestep in seconds (unused; the constraint,
                once created, is stepped by the engine).
        """
        live_owners: set[str] = set()

        for entity in self._entity_manager.get_entities_with(Joint):
            joint = entity.get_component(Joint)
            live_owners.add(entity.id)

            if joint._joint_handle is not None:
                # Already built. Keep the mirror table in sync in case this
                # system was constructed after the joint was created.
                self._handles.setdefault(entity.id, joint._joint_handle)
                continue

            self._try_create(entity.id, joint)

        # Reconcile: a handle we still track whose owner no longer carries a
        # matching live Joint (the component was removed) must be released.
        for owner_id in list(self._handles):
            if owner_id in live_owners:
                owner = self._entity_manager.get_entity(owner_id)
                if (
                    owner is not None
                    and owner.has_component(Joint)
                    and owner.get_component(Joint)._joint_handle
                    is self._handles[owner_id]
                ):
                    continue
            self._destroy(owner_id)

    def _try_create(self, owner_id: str, joint: Joint) -> None:
        """Build the constraint if both bodies are ready; otherwise defer.

        Args:
            owner_id: Id of the entity carrying the ``Joint``.
            joint: The joint component to realise.
        """
        if not joint.target_entity_id:
            return  # Unconfigured joint; nothing to connect to yet.

        if joint.target_entity_id == owner_id:
            logger.warning("Joint on entity %s targets itself; ignoring.", owner_id)
            return

        owner = self._entity_manager.get_entity(owner_id)
        target = self._entity_manager.get_entity(joint.target_entity_id)
        if owner is None or target is None:
            return

        body_a = self._body_of(owner)
        body_b = self._body_of(target)
        if body_a is None or body_b is None:
            return  # Bodies not created yet -- retry next tick.

        handle = self._engine.create_joint(
            body_a,
            body_b,
            joint.joint_type,
            joint.anchor_a,
            joint.anchor_b,
            joint.min_distance,
            joint.max_distance,
            joint.stiffness,
            joint.damping,
            joint.max_force,
            joint.collide_connected,
        )
        if handle is None:
            return

        joint._joint_handle = handle
        self._handles[owner_id] = handle

    @staticmethod
    def _body_of(entity: Any) -> Any | None:
        """Return the backend body handle for an entity, or None.

        Args:
            entity: The entity to inspect.

        Returns:
            The ``RigidBody._body_handle`` if present and created, else None.
        """
        if not entity.has_component(RigidBody):
            return None
        return entity.get_component(RigidBody)._body_handle

    def _destroy(self, owner_id: str) -> None:
        """Remove a tracked constraint and forget it.

        Args:
            owner_id: Owner entity id whose joint handle should be released.
        """
        handle = self._handles.pop(owner_id, None)
        if handle is not None:
            self._engine.destroy_joint(handle)

        entity = self._entity_manager.get_entity(owner_id)
        if entity is not None and entity.has_component(Joint):
            entity.get_component(Joint)._joint_handle = None

    def _on_entity_removed(self, entity: Entity) -> None:
        """Release every constraint that touched a removed entity.

        Args:
            entity: The removed entity; its components are still readable.
        """
        if entity.has_component(Joint):
            joint = entity.get_component(Joint)
            handle = self._handles.pop(entity.id, joint._joint_handle)
            if handle is not None:
                self._engine.destroy_joint(handle)
            joint._joint_handle = None
        self._release_targeting(entity.id)

    def _on_body_removed(self, entity: Entity, _: Component) -> None:
        """Release every constraint on a body its entity has lost.

        Each is built again if the entity is given another `RigidBody`.

        Args:
            entity: The entity that lost its body.
            _: The removed `RigidBody`.
        """
        if entity.id in self._handles:
            self._destroy(entity.id)
        self._release_targeting(entity.id)

    def _release_targeting(self, target_id: str) -> None:
        """Release the constraints other entities hold on `target_id`."""
        for owner_id in list(self._handles):
            owner = self._entity_manager.get_entity(owner_id)
            if owner is None or not owner.has_component(Joint):
                continue
            if owner.get_component(Joint).target_entity_id == target_id:
                self._destroy(owner_id)

    def cleanup(self) -> None:
        """Destroy every constraint this system created, and stop watching.

        Call it before `PhysicsSystem.cleanup()`, so no constraint outlives
        its world.
        """
        self._entity_manager.unsubscribe_entity_removed(self._on_entity_removed)
        self._entity_manager.unsubscribe_component_removed(
            RigidBody, self._on_body_removed
        )
        for owner_id in list(self._handles):
            self._destroy(owner_id)
