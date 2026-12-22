from unittest.mock import MagicMock

from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.events import EntityDestroyed
from pyguara.ecs.manager import EntityManager
from pyguara.events.dispatcher import EventDispatcher
from pyguara.physics.backends.rapier_impl import RapierEngine
from pyguara.physics.components import Collider, RigidBody
from pyguara.physics.physics_system import PhysicsSystem
from pyguara.physics.types import BodyType, CollisionLayer, PhysicsMaterial, ShapeType


def _wire_entity_destroyed(manager: EntityManager, dispatcher: EventDispatcher) -> None:
    """Wire a manager's removal hook to dispatch EntityDestroyed, mirroring
    Scene.resolve_dependencies()."""
    manager.subscribe_entity_removed(
        lambda e: dispatcher.dispatch(EntityDestroyed(entity=e, source=None))
    )


def test_physics_initialization(event_dispatcher):
    mock_engine = MagicMock()
    mock_entity_manager = MagicMock()
    PhysicsSystem(mock_engine, mock_entity_manager, event_dispatcher)

    mock_engine.initialize.assert_called_once()


def _body_world(
    event_dispatcher: EventDispatcher, gravity: Vector2 = Vector2(0, 0)
) -> tuple[RapierEngine, EntityManager, PhysicsSystem]:
    engine = RapierEngine()
    manager = EntityManager()
    return engine, manager, PhysicsSystem(engine, manager, event_dispatcher, gravity)


def test_an_entity_becomes_a_body_where_its_transform_is(event_dispatcher):
    engine, manager, system = _body_world(event_dispatcher)
    e = manager.create_entity()
    e.add_component(Transform(position=Vector2(10, 10)))
    e.add_component(RigidBody(body_type=BodyType.DYNAMIC))
    e.add_component(Collider(shape_type=ShapeType.CIRCLE, dimensions=[10]))

    system.update(0.1)

    assert engine.point_query(Vector2(10, 10)) == [e.id]
    assert engine.point_query(Vector2(30, 10)) == []


def test_a_dynamic_body_moves_its_transform(event_dispatcher):
    _, manager, system = _body_world(event_dispatcher, gravity=Vector2(0, 100))
    e = manager.create_entity()
    transform = e.add_component(Transform(position=Vector2(0, 0)))
    e.add_component(RigidBody(body_type=BodyType.DYNAMIC))
    e.add_component(Collider(shape_type=ShapeType.CIRCLE, dimensions=[10]))

    system.update(1 / 60)
    system.update(1 / 60)

    assert transform.position.y > 0


def test_a_moved_transform_moves_its_kinematic_body(event_dispatcher):
    engine, manager, system = _body_world(event_dispatcher)
    e = manager.create_entity()
    transform = e.add_component(Transform(position=Vector2(0, 0)))
    e.add_component(RigidBody(body_type=BodyType.KINEMATIC))
    e.add_component(Collider(shape_type=ShapeType.CIRCLE, dimensions=[10]))
    system.update(1 / 60)

    transform.position = Vector2(100, 100)
    system.update(1 / 60)

    assert engine.point_query(Vector2(100, 100)) == [e.id]
    assert engine.point_query(Vector2(0, 0)) == []


# -- Physics teardown bridge (wayfinder ticket 27) --


def test_entity_destroyed_queues_body_and_drains_before_engine_step(event_dispatcher):
    """destroy_body must be called for the removed entity's handle, and
    before the engine steps this frame -- not synchronously at dispatch."""
    mock_engine = MagicMock()
    manager = EntityManager()
    _wire_entity_destroyed(manager, event_dispatcher)
    sys = PhysicsSystem(mock_engine, manager, event_dispatcher)

    mock_body = MagicMock()
    e = manager.create_entity()
    e.add_component(Transform(position=Vector2(0, 0)))
    rb = e.add_component(RigidBody(body_type=BodyType.DYNAMIC))
    rb._body_handle = mock_body

    manager.remove_entity(e.id)

    # Dispatch is synchronous, but teardown must not have happened yet --
    # only queued.
    mock_engine.destroy_body.assert_not_called()

    calls: list[str] = []
    mock_engine.destroy_body.side_effect = lambda *_: calls.append("destroy")
    mock_engine.update.side_effect = lambda *_: calls.append("step")

    sys.update(0.1)

    mock_engine.destroy_body.assert_called_once_with(mock_body)
    assert calls == ["destroy", "step"]

    # Draining is one-shot -- a second update doesn't re-destroy anything.
    sys.update(0.1)
    mock_engine.destroy_body.assert_called_once_with(mock_body)


def test_entity_destroyed_before_body_created_is_noop(event_dispatcher):
    """An entity removed before PhysicsSystem.update() ever ran (so
    `_body_handle` is still None) must not queue a phantom teardown."""
    mock_engine = MagicMock()
    manager = EntityManager()
    _wire_entity_destroyed(manager, event_dispatcher)
    sys = PhysicsSystem(mock_engine, manager, event_dispatcher)

    e = manager.create_entity()
    e.add_component(Transform(position=Vector2(0, 0)))
    e.add_component(RigidBody(body_type=BodyType.DYNAMIC))

    manager.remove_entity(e.id)
    sys.update(0.1)

    mock_engine.destroy_body.assert_not_called()


def test_entity_destroyed_without_rigidbody_is_noop(event_dispatcher):
    """An entity with no RigidBody at all must not error out the handler."""
    mock_engine = MagicMock()
    manager = EntityManager()
    _wire_entity_destroyed(manager, event_dispatcher)
    sys = PhysicsSystem(mock_engine, manager, event_dispatcher)

    e = manager.create_entity()
    e.add_component(Transform(position=Vector2(0, 0)))

    manager.remove_entity(e.id)
    sys.update(0.1)

    mock_engine.destroy_body.assert_not_called()


def test_destroy_body_removes_body_and_shapes_from_the_world():
    """`destroy_body()` against the real backend: the body and its shapes
    leave the world -- a query no longer finds them -- and `_bodies` drops
    the entry."""
    engine = RapierEngine()
    engine.initialize(gravity=Vector2(0, 0))

    handle = engine.create_body("e1", BodyType.DYNAMIC, Vector2(0, 0), mass=1.0)
    engine.add_shape(
        handle,
        ShapeType.CIRCLE,
        [10],
        Vector2(0, 0),
        material=PhysicsMaterial(),
        collision_layer=CollisionLayer(),
        is_sensor=False,
    )

    assert "e1" in engine._bodies
    assert engine.point_query(Vector2(0, 0)) == ["e1"]

    engine.destroy_body(handle)

    assert "e1" not in engine._bodies
    assert engine.point_query(Vector2(0, 0)) == []


def test_destroyed_entity_body_stops_advancing_through_physics_system(event_dispatcher):
    """End-to-end: PhysicsSystem + real RapierEngine. After an entity is
    removed, its body is torn down and no longer participates in
    simulation -- stepping again produces no further movement."""
    engine = RapierEngine()
    manager = EntityManager()
    _wire_entity_destroyed(manager, event_dispatcher)
    sys = PhysicsSystem(engine, manager, event_dispatcher, gravity=Vector2(0, 100))

    e = manager.create_entity()
    e.add_component(Transform(position=Vector2(0, 0)))
    rb = e.add_component(RigidBody(body_type=BodyType.DYNAMIC))
    e.add_component(Collider(shape_type=ShapeType.CIRCLE, dimensions=[10]))

    sys.update(0.1)
    assert rb._body_handle is not None
    where = rb._body_handle.position
    assert engine.point_query(where) == [e.id]

    manager.remove_entity(e.id)
    sys.update(0.1)

    assert engine.point_query(where) == []
    assert engine._bodies == {}

    # Stepping further must not raise (body is fully detached) and must not
    # resurrect it into the space.
    sys.update(0.1)
    assert engine._bodies == {}
