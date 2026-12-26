"""System responsible for syncing ECS entities with the Physics Engine."""

from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.component import Component
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.events.dispatcher import EventDispatcher
from pyguara.physics.components import Collider, ExtraColliders, RigidBody
from pyguara.physics.protocols import IPhysicsBody, IPhysicsEngine
from pyguara.physics.types import BodyType


class _Mirror:
    """What the engine last held for one entity, to notice what the game changed."""

    __slots__ = ("body", "body_type", "enabled", "position", "rotation", "transform")

    def __init__(self, body: RigidBody, transform: Transform) -> None:
        """Mirror a body just created from `transform`."""
        self.body = body
        self.body_type = body.body_type
        self.enabled = True
        self.transform = transform
        self.position = transform.world_position
        self.rotation = transform.world_rotation


def _interpolate(transform: Transform) -> None:
    """Have a transform drawn between ticks, starting from where it is."""
    transform.interpolate = True
    transform.previous_position = transform.position
    transform.previous_rotation = transform.rotation


class PhysicsSystem:
    """The bridge between the ECS world and the physics engine.

    Each tick it gives the engine what the game changed (new bodies, removed
    components, moved transforms), steps it, and writes the bodies the
    simulation moved back to their transforms.

    Build it on a world of its own, `scene.physics_engine`: creating one
    re-initialises the engine it is given.
    """

    def __init__(
        self,
        engine: IPhysicsEngine,
        entity_manager: EntityManager,
        event_dispatcher: EventDispatcher,
        gravity: Vector2 | None = None,
    ) -> None:
        """Initialize the physics system.

        Args:
            engine: The physics engine backend.
            entity_manager: The entity manager for querying physics entities.
            event_dispatcher: The global event dispatcher.
            gravity: World gravity vector. Defaults to (0, 0) for top-down games.
                     Use (0, 800) or similar for side-scrollers.
        """
        self._engine = engine
        self._entity_manager = entity_manager
        self._dispatcher = event_dispatcher
        self._mirrors: dict[str, _Mirror] = {}
        # How many of them are disabled, for entities out of the query.
        self._parked = 0
        self._pending_teardown: list[IPhysicsBody] = []
        self._stale_shapes: set[str] = set()
        self._stale_bodies: set[str] = set()

        if gravity is None:
            gravity = Vector2(0, 0)
        self._engine.initialize(gravity=gravity)
        self._world_id = self._engine.world_id

        entity_manager.subscribe_entity_removed(self._on_entity_removed)
        entity_manager.subscribe_component_removed(RigidBody, self._on_body_removed)
        entity_manager.subscribe_component_changed(RigidBody, self._on_body_changed)
        for shapes in (Collider, ExtraColliders):
            entity_manager.subscribe_component_added(shapes, self._on_shapes_changed)
            entity_manager.subscribe_component_removed(shapes, self._on_shapes_changed)
            entity_manager.subscribe_component_changed(shapes, self._on_shapes_changed)

    def _on_entity_removed(self, entity: Entity) -> None:
        """Queue a removed entity's physics body for teardown, if it has one."""
        if entity.has_component(RigidBody):
            self._retire(entity.id, entity.get_component(RigidBody))

    def _on_body_removed(self, entity: Entity, body: Component) -> None:
        """Queue the body of an entity that lost its `RigidBody`."""
        assert isinstance(body, RigidBody)
        self._retire(entity.id, body)

    def _on_body_changed(self, entity: Entity, _: Component) -> None:
        """Note that a `RigidBody` was edited, to follow at the next sync."""
        self._stale_bodies.add(entity.id)

    def _on_shapes_changed(self, entity: Entity, _: Component) -> None:
        """Note that a body's shapes were edited, to follow at the next sync."""
        self._stale_shapes.add(entity.id)

    def _retire(self, entity_id: str, body: RigidBody) -> None:
        """Forget an entity's body and queue it for destruction."""
        mirror = self._mirrors.pop(entity_id, None)
        if mirror is not None and not mirror.enabled:
            self._parked -= 1
        if body._body_handle is not None:
            self._pending_teardown.append(body._body_handle)
            body._body_handle = None

    def sync_kinematic_transforms(self) -> None:
        """Push what the game changed into the engine, ahead of any query.

        Removes and creates bodies, applies edited `RigidBody` and `Collider`
        components, and moves every body whose transform the game has set.
        Call it before a system that queries the engine in the same tick
        (`SolidSystem`, a character's probes). `update()` also calls it.

        Raises:
            RuntimeError: If another `PhysicsSystem` has since taken over
                this one's engine.
        """
        if self._engine.world_id != self._world_id:
            raise RuntimeError(
                "This PhysicsSystem's world was replaced: another PhysicsSystem "
                "was built on the same engine. Give each scene its own with "
                "`scene.physics_engine` instead of `container.get(IPhysicsEngine)`."
            )
        # Before anything else touches the engine, so destroyed bodies never
        # take part in this tick.
        for handle in self._pending_teardown:
            self._engine.destroy_body(handle)
        self._pending_teardown.clear()

        seen = 0
        for entity in self._entity_manager.get_entities_with(Transform, RigidBody):
            transform = entity.get_component(Transform)
            rb = entity.get_component(RigidBody)
            seen += 1
            if rb._body_handle is None:
                self._create_physics_entity(entity, transform, rb)
                continue
            mirror = self._mirrors.get(entity.id)
            if mirror is None:
                mirror = self._mirrors[entity.id] = _Mirror(rb, transform)
            if not mirror.enabled:
                rb._body_handle.set_enabled(True)
                mirror.enabled = True
                self._parked -= 1
            # By identity: a position the game set is a new object, and one
            # this system wrote is the very object it remembers.
            position = transform.world_position
            if position is not mirror.position:
                if position != mirror.position:
                    rb._body_handle.position = position
                mirror.position = position
            rotation = transform.world_rotation
            if rotation != mirror.rotation:
                rb._body_handle.rotation = rotation
                mirror.rotation = rotation
            mirror.transform = transform

        if self._stale_bodies or self._stale_shapes:
            self._apply_edits()
        if seen + self._parked != len(self._mirrors):
            self._park_missing()

    def _apply_edits(self) -> None:
        """Bring bodies whose components were edited up to date."""
        for entity_id in self._stale_bodies:
            mirror = self._mirrors.get(entity_id)
            if mirror is not None and mirror.body._body_handle is not None:
                body = mirror.body
                assert body._body_handle is not None
                self._engine.configure_body(
                    body._body_handle,
                    body.body_type,
                    body.fixed_rotation,
                    body.gravity_scale,
                    body.linear_damping,
                    body.angular_damping,
                    body.continuous,
                )
                mirror.body_type = body.body_type
                moves = body.body_type is not BodyType.STATIC
                if moves and not mirror.transform.interpolate:
                    _interpolate(mirror.transform)
                # Its mass is applied along with its shapes.
                self._stale_shapes.add(entity_id)
        for entity_id in self._stale_shapes:
            mirror = self._mirrors.get(entity_id)
            entity = self._entity_manager.get_entity(entity_id)
            if mirror is None or entity is None:
                continue
            handle = mirror.body._body_handle
            if handle is not None:
                self._engine.clear_shapes(handle, mirror.body.mass)
                self._add_shapes(entity, handle)
        self._stale_bodies.clear()
        self._stale_shapes.clear()

    def _park_missing(self) -> None:
        """Disable the bodies of entities that no longer match the query.

        A disabled entity, as `EntityPool` keeps them, or one without a
        `Transform`: nothing would draw or move it, so it must not collide.
        """
        present = {
            entity.id
            for entity in self._entity_manager.get_entities_with(Transform, RigidBody)
        }
        for entity_id, mirror in self._mirrors.items():
            if mirror.enabled and entity_id not in present:
                handle = mirror.body._body_handle
                if handle is not None:
                    handle.set_enabled(False)
                mirror.enabled = False
                self._parked += 1

    def update(self, dt: float) -> None:
        """Advance the physics simulation and sync transforms.

        Args:
            dt: Delta time in seconds.
        """
        self.sync_kinematic_transforms()
        self._engine.update(dt)

        for entity_id, position, rotation in self._engine.take_moved():
            # A collision handler may have removed the entity, its body or
            # its transform while the step was being reported.
            mirror = self._mirrors.get(str(entity_id))
            if mirror is None or not mirror.enabled:
                continue
            transform = mirror.transform
            if (
                transform.world_position is not mirror.position
                or transform.world_rotation != mirror.rotation
            ):
                # One of those handlers moved it. Its word is the later one,
                # and the next sync gives it to the engine.
                continue
            transform.world_position = position
            transform.world_rotation = rotation
            mirror.position = transform.world_position
            mirror.rotation = transform.world_rotation

    def _create_physics_entity(
        self, entity: Entity, transform: Transform, rb: RigidBody
    ) -> None:
        """Register an entity with the physics backend, body then shapes."""
        # This transform is now stepped at the fixed physics rate, so the
        # renderer must draw it between ticks or motion stutters on any
        # display not locked to that rate. Opt in here rather than asking
        # every game to remember: the system that makes a transform
        # fixed-stepped is the one that knows it needs interpolating.
        # A static body does not move, so there is nothing to draw between.
        if rb.body_type is not BodyType.STATIC:
            _interpolate(transform)

        body_handle = self._engine.create_body(
            entity.id,
            rb.body_type,
            transform.world_position,
            rb.mass,
            fixed_rotation=rb.fixed_rotation,
            gravity_scale=rb.gravity_scale,
            linear_damping=rb.linear_damping,
            angular_damping=rb.angular_damping,
            continuous=rb.continuous,
        )
        body_handle.rotation = transform.world_rotation
        if rb._start_velocity is not None:
            body_handle.velocity = rb._start_velocity
        if rb._start_spin:
            body_handle.angular_velocity = rb._start_spin
        rb._body_handle = body_handle
        self._mirrors[entity.id] = _Mirror(rb, transform)
        self._add_shapes(entity, body_handle)

    def _add_shapes(self, entity: Entity, handle: IPhysicsBody) -> None:
        """Give a body the shapes its entity's collider components describe."""
        colliders: list[Collider] = []
        if entity.has_component(Collider):
            colliders.append(entity.get_component(Collider))
        if entity.has_component(ExtraColliders):
            colliders.extend(entity.get_component(ExtraColliders).colliders)
        for col in colliders:
            self._engine.add_shape(
                handle,
                col.shape_type,
                col.dimensions,
                col.offset,
                col.material,
                col.layer,
                col.is_sensor,
                one_way=col.one_way,
                one_way_normal=col.one_way_normal,
                points=col.points,
            )

    def cleanup(self) -> None:
        """Drop the physics world and stop watching the entities.

        Leaves alone an engine another `PhysicsSystem` has taken over.
        """
        manager = self._entity_manager
        manager.unsubscribe_entity_removed(self._on_entity_removed)
        manager.unsubscribe_component_removed(RigidBody, self._on_body_removed)
        manager.unsubscribe_component_changed(RigidBody, self._on_body_changed)
        for shapes in (Collider, ExtraColliders):
            manager.unsubscribe_component_added(shapes, self._on_shapes_changed)
            manager.unsubscribe_component_removed(shapes, self._on_shapes_changed)
            manager.unsubscribe_component_changed(shapes, self._on_shapes_changed)
        for mirror in self._mirrors.values():
            mirror.body._body_handle = None
        self._mirrors.clear()
        self._parked = 0
        self._pending_teardown.clear()
        if self._engine.world_id == self._world_id:
            self._engine.cleanup()
