"""Ids, systems and subscriptions at the edges of a tick and of a scene."""

import gc
import weakref
from dataclasses import dataclass

from pyguara.application.bootstrap import create_headless_application
from pyguara.ecs.component import BaseComponent
from pyguara.ecs.events import EntityDestroyed
from pyguara.ecs.manager import EntityManager
from pyguara.ecs.relations import ChildOf
from pyguara.events.dispatcher import EventDispatcher
from pyguara.scene.base import Scene
from pyguara.systems.manager import SystemManager


@dataclass
class A(BaseComponent):
    """One component type."""


@dataclass
class B(BaseComponent):
    """Another."""


def _ids(manager: EntityManager, *types: type) -> list[str]:
    return [entity.id for entity in manager.get_entities_with(*types)]


def test_an_id_reused_in_the_same_tick_stays_queryable() -> None:
    manager = EntityManager()
    manager.register_cached_query(A)
    manager.create_entity("p").add_component(A())
    manager.remove_entity("p")
    manager.create_entity("p").add_component(A())

    assert _ids(manager, A) == ["p"]
    manager.flush_pending_removals()

    assert _ids(manager, A) == ["p"]
    assert [e.id for e in manager.get_entities_with_cached(A)] == ["p"]


def test_a_reused_id_does_not_answer_for_its_predecessors_components() -> None:
    manager = EntityManager()
    manager.create_entity("p").add_component(A())
    manager.remove_entity("p")
    manager.create_entity("p").add_component(B())

    assert _ids(manager, A) == []
    assert list(manager.get_components(A)) == []
    assert _ids(manager, B) == ["p"]


def test_an_id_reused_by_a_removal_subscriber_stays_queryable() -> None:
    manager = EntityManager()
    manager.register_cached_query(B)
    manager.create_entity("p").add_component(A())

    def respawn(entity: object) -> None:
        manager.unsubscribe_entity_removed(respawn)
        manager.create_entity("p").add_component(B())

    manager.subscribe_entity_removed(respawn)
    manager.remove_entity("p")
    manager.flush_pending_removals()

    assert _ids(manager, A) == []
    assert _ids(manager, B) == ["p"]
    assert [e.id for e in manager.get_entities_with_cached(B)] == ["p"]


def test_a_very_deep_ownership_chain_can_be_destroyed() -> None:
    manager = EntityManager()
    previous = manager.create_entity("0")
    for index in range(1, 5000):
        entity = manager.create_entity(str(index))
        entity.add_component(ChildOf(previous.id))
        previous = entity

    manager.remove_entity("0")

    assert list(manager.get_all_entities()) == []


def test_owners_are_reported_before_what_they_own_and_siblings_in_order() -> None:
    manager = EntityManager()
    for name in ("root", "a", "a1", "b"):
        manager.create_entity(name)
    manager.set_parent("a", "root")
    manager.set_parent("a1", "a")
    manager.set_parent("b", "root")
    seen: list[str] = []
    manager.subscribe_entity_removed(lambda entity: seen.append(entity.id))

    manager.remove_entity("root")

    assert seen == ["root", "a", "a1", "b"]


class _Recorder:
    def __init__(self, name: str, ran: list[str]) -> None:
        self.name = name
        self.ran = ran

    def update(self, dt: float) -> None:
        self.ran.append(self.name)


class _Registrar(_Recorder):
    def __init__(self, ran: list[str], systems: SystemManager) -> None:
        super().__init__("registrar", ran)
        self.systems = systems

    def update(self, dt: float) -> None:
        super().update(dt)
        if not self.systems.has_system(_Recorder):
            self.systems.register(_Recorder("early", self.ran), priority=1)


def test_registering_during_an_update_runs_nothing_twice() -> None:
    systems = SystemManager()
    ran: list[str] = []
    systems.register(_Registrar(ran, systems), priority=100)

    systems.update(0.1)
    assert ran == ["registrar"]
    systems.update(0.1)
    assert ran == ["registrar", "early", "registrar"]


def test_a_system_unregistered_during_an_update_does_not_run_later_in_it() -> None:
    systems = SystemManager()
    ran: list[str] = []

    class Remover:
        def update(self, dt: float) -> None:
            systems.unregister(_Recorder)

    systems.register(Remover(), priority=1)
    systems.register(_Recorder("late", ran), priority=2)
    systems.update(0.1)

    assert ran == []


def test_a_bound_method_is_owned_by_its_object() -> None:
    dispatcher = EventDispatcher()

    class Listener:
        def __init__(self) -> None:
            self.heard = 0

        def on_event(self, event: EntityDestroyed) -> None:
            self.heard += 1

    first, second = Listener(), Listener()
    dispatcher.subscribe(EntityDestroyed, first.on_event)
    dispatcher.subscribe(EntityDestroyed, second.on_event)
    dispatcher.clear_subscribers(owner=first)
    dispatcher.dispatch(EntityDestroyed(entity=None))  # type: ignore[arg-type]

    assert (first.heard, second.heard) == (0, 1)


class _Subscriber:
    """A system that subscribes and never unsubscribes."""

    def __init__(self, manager: EntityManager, dispatcher: EventDispatcher) -> None:
        self.manager = manager
        dispatcher.subscribe(EntityDestroyed, self._on_destroyed)

    def _on_destroyed(self, event: EntityDestroyed) -> None: ...

    def update(self, dt: float) -> None: ...


class _Level(Scene):
    def on_enter(self) -> None:
        self.system_manager.register(
            _Subscriber(self.entity_manager, self.event_dispatcher), priority=500
        )


class _After(Scene):
    pass


def test_a_finished_scenes_world_is_freed() -> None:
    app = create_headless_application()
    scenes = app._scene_manager
    level = _Level("level")
    scenes.register(level)
    scenes.register(_After("after"))
    scenes.switch_to("level")
    world = weakref.ref(level.entity_manager)
    scenes.switch_to("after")
    scenes._scenes.pop("level", None)
    scenes._exited.discard(level)
    del level
    gc.collect()

    assert world() is None
