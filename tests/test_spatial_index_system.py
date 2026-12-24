"""Tests for `SpatialIndexSystem`/`SpatialTracked` (pyguara/spatial/)."""

from __future__ import annotations

import pytest

from pyguara.common.components import Transform
from pyguara.common.spatial import SpatialHash
from pyguara.common.types import Vector2
from pyguara.ecs.entity import Entity
from pyguara.ecs.events import EntityDestroyed
from pyguara.ecs.manager import EntityManager
from pyguara.events.dispatcher import EventDispatcher
from pyguara.spatial.components import SpatialTracked
from pyguara.spatial.system import SpatialIndexSystem


def _wire_entity_destroyed(manager: EntityManager, dispatcher: EventDispatcher) -> None:
    """Mirrors `Scene.resolve_dependencies()`'s removal-hook wiring."""
    manager.subscribe_entity_removed(
        lambda e: dispatcher.dispatch(EntityDestroyed(entity=e, source=None))
    )


def test_update_inserts_tracked_entities_at_their_world_position(
    event_dispatcher,
) -> None:
    manager = EntityManager()
    index = SpatialHash[str]()
    system = SpatialIndexSystem(manager, index, event_dispatcher)

    entity = manager.create_entity()
    entity.add_component(Transform(position=Vector2(10, 10)))
    entity.add_component(SpatialTracked())

    system.update(0.1)

    assert index.query_radius(Vector2(10, 10), radius=1.0) == [entity.id]


def test_update_moves_an_already_tracked_entity(event_dispatcher) -> None:
    manager = EntityManager()
    index = SpatialHash[str]()
    system = SpatialIndexSystem(manager, index, event_dispatcher)

    entity = manager.create_entity()
    transform = entity.add_component(Transform(position=Vector2(0, 0)))
    entity.add_component(SpatialTracked())
    system.update(0.1)

    transform.position = Vector2(500, 500)
    system.update(0.1)

    assert index.query_radius(Vector2(0, 0), radius=10.0) == []
    assert index.query_radius(Vector2(500, 500), radius=10.0) == [entity.id]


def test_untracked_entity_is_never_indexed(event_dispatcher) -> None:
    manager = EntityManager()
    index = SpatialHash[str]()
    system = SpatialIndexSystem(manager, index, event_dispatcher)

    entity = manager.create_entity()
    entity.add_component(Transform(position=Vector2(0, 0)))

    system.update(0.1)

    assert index.query_radius(Vector2(0, 0), radius=10.0) == []


def test_entity_destroyed_removes_it_from_the_index(event_dispatcher) -> None:
    manager = EntityManager()
    _wire_entity_destroyed(manager, event_dispatcher)
    index = SpatialHash[str]()
    system = SpatialIndexSystem(manager, index, event_dispatcher)

    entity = manager.create_entity()
    entity.add_component(Transform(position=Vector2(0, 0)))
    entity.add_component(SpatialTracked())
    system.update(0.1)

    manager.remove_entity(entity.id)

    assert index.query_radius(Vector2(0, 0), radius=10.0) == []


def test_destroying_an_untracked_entity_is_a_noop(event_dispatcher) -> None:
    manager = EntityManager()
    _wire_entity_destroyed(manager, event_dispatcher)
    index = SpatialHash[str]()
    SpatialIndexSystem(manager, index, event_dispatcher)

    entity = manager.create_entity()
    entity.add_component(Transform(position=Vector2(0, 0)))

    manager.remove_entity(entity.id)  # must not raise


def test_mask_is_forwarded_from_the_component(event_dispatcher) -> None:
    manager = EntityManager()
    index = SpatialHash[str]()
    system = SpatialIndexSystem(manager, index, event_dispatcher)

    entity = manager.create_entity()
    entity.add_component(Transform(position=Vector2(0, 0)))
    entity.add_component(SpatialTracked(mask=0b01))

    system.update(0.1)

    assert index.query_radius(Vector2(0, 0), radius=10.0, mask=0b10) == []
    assert index.query_radius(Vector2(0, 0), radius=10.0, mask=0b01) == [entity.id]


class _Counting(SpatialHash[str]):
    """An index that counts what it is told."""

    def __init__(self) -> None:
        super().__init__()
        self.inserts = 0

    def insert(self, key: str, position: Vector2, mask: int = 0xFFFFFFFF) -> None:
        self.inserts += 1
        super().insert(key, position, mask)


def _tracked(manager: EntityManager, x: float) -> Entity:
    entity = manager.create_entity()
    entity.add_component(Transform(position=Vector2(x, 0)))
    entity.add_component(SpatialTracked())
    return entity


def test_only_what_changed_is_inserted_again(event_dispatcher) -> None:
    manager, index = EntityManager(), _Counting()
    system = SpatialIndexSystem(manager, index, event_dispatcher)
    entities = [_tracked(manager, 100.0 * place) for place in range(10)]
    system.update(0.1)
    assert index.inserts == 10

    system.update(0.1)
    assert index.inserts == 10

    transform = entities[3].get_component(Transform)
    transform.position = Vector2(300, 0)
    system.update(0.1)
    assert index.inserts == 10, "it was put where it was"

    transform.position = Vector2(300, 50)
    entities[4].get_component(SpatialTracked).mask = 2
    system.update(0.1)
    assert index.inserts == 12
    assert index.query_radius(Vector2(300, 50), 1.0) == [entities[3].id]
    assert index.query_radius(Vector2(400, 0), 1.0, mask=1) == []


@pytest.mark.parametrize("lost", [SpatialTracked, Transform])
def test_an_entity_that_loses_a_component_leaves_the_index(
    event_dispatcher, lost
) -> None:
    manager, index = EntityManager(), SpatialHash[str]()
    system = SpatialIndexSystem(manager, index, event_dispatcher)
    entity, other = _tracked(manager, 0.0), _tracked(manager, 5.0)
    system.update(0.1)

    entity.remove_component(lost)

    assert index.query_radius(Vector2(0, 0), 10.0) == [other.id]
    entity.add_component(lost())
    system.update(0.1)
    assert len(index) == 2


def test_a_disabled_entity_leaves_the_index_until_it_is_enabled(
    event_dispatcher,
) -> None:
    manager, index = EntityManager(), SpatialHash[str]()
    system = SpatialIndexSystem(manager, index, event_dispatcher)
    entity, other = _tracked(manager, 0.0), _tracked(manager, 5.0)
    system.update(0.1)

    manager.set_entity_enabled(entity.id, False)
    system.update(0.1)
    assert index.query_radius(Vector2(0, 0), 10.0) == [other.id]

    manager.set_entity_enabled(entity.id, True)
    system.update(0.1)
    assert len(index) == 2


def test_a_system_that_is_done_leaves_the_index_as_it_found_it(
    event_dispatcher,
) -> None:
    manager, index = EntityManager(), SpatialHash[str]()
    index.insert("theirs", Vector2(0, 0))
    system = SpatialIndexSystem(manager, index, event_dispatcher)
    _tracked(manager, 0.0)
    system.update(0.1)

    system.cleanup()

    assert index.query_radius(Vector2(0, 0), 10.0) == ["theirs"]
