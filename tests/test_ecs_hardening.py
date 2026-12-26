"""The world while it changes: queries, clones, ownership and pools."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field

import pytest

from pyguara.common.components import Transform, set_parent
from pyguara.common.types import Vector2
from pyguara.ecs.component import BaseComponent
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.ecs.pool import EntityPool, Poolable
from pyguara.ecs.relations import ChildOf


@dataclass
class Burning(BaseComponent):
    """A component to query for."""

    heat: float = 1.0


@dataclass
class Wet(BaseComponent):
    """Another."""


@dataclass
class Frozen(BaseComponent):
    """One that nobody has to begin with."""


@pytest.fixture
def world() -> EntityManager:
    """Four entities, a to d, all burning and wet."""
    manager = EntityManager()
    for name in "abcd":
        entity = manager.create_entity(name)
        entity.add_component(Burning())
        entity.add_component(Wet())
    return manager


QUERIES: dict[str, Callable[[EntityManager], list[str] | object]] = {
    "one type": lambda w: w.get_entities_with(Burning),
    "two types": lambda w: w.get_entities_with(Burning, Wet),
    "any of": lambda w: w.get_entities_with(any_of=(Burning,)),
    "cached": lambda w: w.get_entities_with_cached(Burning),
    "components": lambda w: (p[0].entity for p in w.get_components(Burning)),
    "with entity": lambda w: (p[0] for p in w.get_components_with_entity(Burning)),
}


@pytest.fixture(params=list(QUERIES))
def query(request: pytest.FixtureRequest, world: EntityManager):
    """Each way to iterate over what burns."""
    world.register_cached_query(Burning)
    return QUERIES[request.param]


def test_a_query_may_take_off_what_it_asked_for(world, query) -> None:
    """The usual "put them all out" loop reaches everybody."""
    seen = []
    for entity in query(world):
        seen.append(entity.id)
        entity.remove_component(Burning)

    assert seen == list("abcd")
    assert list(world.get_entities_with(Burning)) == []


def test_a_query_does_not_meet_what_started_to_match_meanwhile(world, query) -> None:
    """Or a loop that spawns what it iterates would never end."""
    seen = []
    for entity in query(world):
        seen.append(entity.id)
        world.create_entity(f"{entity.id}2").add_component(Burning())

    assert seen == list("abcd")
    assert len(list(world.get_entities_with(Burning))) == 8


def test_what_lost_the_component_before_its_turn_is_skipped(world, query) -> None:
    """A system is not handed an entity without what it asked for."""
    seen = []
    for entity in query(world):
        seen.append(entity.id)
        if entity.id == "a":
            world.get_entity("c").remove_component(Burning)

    assert seen == ["a", "b", "d"]


@pytest.mark.parametrize("already", [False, True], ids=["none yet", "one already"])
def test_what_was_disabled_before_its_turn_is_skipped(world, query, already) -> None:
    """Whether or not another was disabled when the query began."""
    if already:
        world.create_entity("parked").add_component(Burning())
        world.set_entity_enabled("parked", False)
    seen = []
    for entity in query(world):
        seen.append(entity.id)
        if entity.id == "a":
            world.set_entity_enabled("b", False)
            world.set_entity_enabled("c", False)
            world.set_entity_enabled("c", True)

    assert seen == ["a", "c", "d"]


@pytest.mark.parametrize("terms", [{"without": (Frozen,)}, {"any_of": (Wet,)}])
def test_a_narrowed_query_skips_the_disabled_too(world, terms) -> None:
    seen = []
    for entity in world.get_entities_with(Burning, **terms):
        seen.append(entity.id)
        world.set_entity_enabled("c", False)

    assert seen == ["a", "b", "d"]


def test_an_id_given_to_another_entity_does_not_match_for_the_old_one(
    world, query
) -> None:
    """The new entity has none of what the query asked for."""
    seen = []
    for entity in query(world):
        seen.append(entity.id)
        if entity.id == "a":
            world.remove_entity("c")
            world.create_entity("c")

    assert seen == ["a", "b", "d"]


@pytest.mark.parametrize("types", [(Burning,), ()], ids=["narrowed", "alone"])
def test_what_gained_an_excluded_component_meanwhile_is_skipped(world, types) -> None:
    """Freezing the neighbours takes them out of the loop over the unfrozen."""
    seen = []
    for entity in world.get_entities_with(*types, without=(Frozen,)):
        seen.append(entity.id)
        if entity.id == "a":
            world.get_entity("b").add_component(Frozen())
            world.get_entity("c").add_component(Frozen())
            world.get_entity("c").remove_component(Frozen)

    assert seen == ["a", "c", "d"]


@pytest.mark.parametrize("types", [(Burning,), ()], ids=["narrowed", "alone"])
def test_any_of_wants_one_of_them_when_the_turn_comes(world, types) -> None:
    """Which one it was when the query began does not matter."""
    seen = []
    for entity in world.get_entities_with(*types, any_of=(Wet, Frozen)):
        seen.append(entity.id)
        if entity.id == "a":
            world.get_entity("b").remove_component(Wet)
            world.get_entity("c").remove_component(Wet)
            world.get_entity("c").add_component(Frozen())

    assert seen == ["a", "c", "d"]


def test_what_was_destroyed_before_its_turn_is_skipped(world, query) -> None:
    """Even when its indexes are settled inside the query."""
    seen = []
    for entity in query(world):
        seen.append(entity.id)
        if entity.id == "a":
            world.remove_entity("c")
            world.flush_pending_removals()

    assert seen == ["a", "b", "d"]


@pytest.mark.parametrize(
    "everything",
    [
        lambda w: w.get_all_entities(),
        lambda w: w.get_entities_with(without=(Transform,)),
    ],
    ids=["all entities", "without only"],
)
def test_a_scan_of_the_world_may_create_and_destroy(world, everything) -> None:
    """Neither the new ones nor the dead ones are met."""
    seen = []
    for entity in everything(world):
        seen.append(entity.id)
        world.create_entity(f"{entity.id}2")
        if entity.id == "a":
            world.remove_entity("c")

    assert seen == ["a", "b", "d"]


def test_nested_queries_over_one_type_each_keep_their_place(world) -> None:
    """The inner query ends while the outer one still reads the index."""
    seen = []
    for outer in world.get_entities_with(Burning):
        inner = [e.id for e in world.get_entities_with(Burning)]
        seen.append((outer.id, len(inner)))
        world.create_entity(f"{outer.id}2").add_component(Burning())

    assert seen == [("a", 4), ("b", 5), ("c", 6), ("d", 7)]


def test_an_index_is_copied_only_while_it_is_read(world) -> None:
    """A change after a query, finished or given up, costs no copy."""
    index = world._component_index[Burning]
    list(world.get_entities_with(Burning))
    next(world.get_entities_with(Burning))
    world.get_entity("a").remove_component(Burning)
    assert world._component_index[Burning] is index
    assert world._readers == {}

    reading = world.get_entities_with(Burning)
    next(reading)
    world.get_entity("b").remove_component(Burning)
    copied = world._component_index[Burning]
    assert copied is not index
    world.get_entity("c").remove_component(Burning)
    assert world._component_index[Burning] is copied


class Handle:
    """What a backend gives out: it cannot be copied."""

    def __init__(self) -> None:
        """Hold a lock, as a native object would."""
        self.lock = threading.Lock()


@dataclass
class Bodied(BaseComponent):
    """Data, and a handle that a system keeps."""

    mass: float = 1.0
    tags: list[str] = field(default_factory=list)
    _handle: Handle | None = None
    _contacts: list[str] = field(default_factory=list)


@dataclass(slots=True)
class SlottedBody(BaseComponent):
    """The same with slots."""

    mass: float = 1.0
    _handle: Handle | None = None


def test_a_clone_leaves_a_handle_that_cannot_be_copied() -> None:
    """The handle is left out, not copied and then dropped."""
    entity = Entity()
    entity.add_component(Bodied(2.0, ["x"], Handle(), ["y"]))
    entity.add_component(SlottedBody(3.0, Handle()))

    clone = entity.clone()

    bodied = clone.get_component(Bodied)
    assert (bodied.mass, bodied.tags) == (2.0, ["x"])
    assert (bodied._handle, bodied._contacts) == (None, [])
    assert bodied.tags is not entity.get_component(Bodied).tags
    assert bodied.entity is clone
    slotted = clone.get_component(SlottedBody)
    assert (slotted.mass, slotted._handle, slotted.entity) == (3.0, None, clone)


def test_a_clone_of_a_parented_transform_stands_where_it_stood() -> None:
    """Without the hierarchy, which holds entities that cannot be copied."""
    world = EntityManager()
    parent, child, grandchild = (world.create_entity() for _ in range(3))
    parent.add_component(Transform(Vector2(100, 50)))
    child.add_component(Transform(Vector2(110, 60), rotation=0.5))
    grandchild.add_component(Transform(Vector2(1, 1)))
    set_parent(child.transform, parent.transform)
    set_parent(grandchild.transform, child.transform)

    clone = child.clone()
    parent.transform.position = Vector2(0, 0)

    assert clone.transform.position == Vector2(110, 60)
    assert clone.transform.rotation == pytest.approx(0.5)
    assert clone.transform._parent is None
    assert clone.transform._children == []
    assert parent.transform._children == [child.transform]


def test_a_clone_of_a_moving_transform_keeps_its_previous_pose() -> None:
    """So that a clone of a drawn body does not jump on its first frame."""
    entity = Entity()
    entity.add_component(Transform(Vector2(5, 5), interpolate=True))
    entity.transform.previous_position = Vector2(4, 4)

    clone = entity.clone()

    assert clone.transform.interpolate is True
    assert clone.transform.previous_position == Vector2(4, 4)


def test_an_owner_that_is_not_there_is_refused(world) -> None:
    """However the relation is attached, and nothing of it stays."""
    child = world.get_entity("a")
    with pytest.raises(KeyError, match="nobody"):
        child.add_component(ChildOf("nobody"))

    assert not child.has_component(ChildOf)
    assert list(world.get_entities_with(ChildOf)) == []
    assert world.children_of("nobody") == []
    world.set_parent("a", "b")
    assert world.parent_of("a") == "b"


def test_a_circle_of_owners_is_refused_when_attached_by_hand(world) -> None:
    """A circle once made the next `set_parent()` walk for ever."""
    world.set_parent("a", "b")
    world.set_parent("b", "c")
    for owner in ("a", "c"):
        with pytest.raises(ValueError, match="own"):
            world.get_entity("c").add_component(ChildOf(owner))

    world.set_parent("d", "a")
    world.remove_entity("c")
    assert [e.id for e in world.get_all_entities()] == []


@pytest.mark.parametrize(
    ("owner", "error"), [("nobody", KeyError), ("new", ValueError)]
)
def test_an_entity_that_names_a_bad_owner_is_not_added(world, owner, error) -> None:
    """The world is as it was, and the entity can still be put right."""
    entity = Entity("new")
    entity.add_component(ChildOf(owner))
    with pytest.raises(error):
        world.add_entity(entity)

    assert world.get_entity("new") is None
    entity.remove_component(ChildOf)
    entity.add_component(ChildOf("a"))
    world.add_entity(entity)
    assert world.children_of("a") == ["new"]


def double(value: float) -> float:
    """Any function."""
    return value * 2


def test_a_field_may_start_as_a_function() -> None:
    """A default is data, and is not taken for a method."""

    @dataclass
    class Eased(BaseComponent):
        curve: Callable[[float], float] = double
        kind: type = int

    @dataclass(slots=True)
    class SlottedEased(BaseComponent):
        curve: Callable[[float], float] = double

    assert Eased().curve(2) == 4
    assert SlottedEased().curve(3) == 6
    with pytest.raises(TypeError, match="tick"):

        @dataclass
        class Bad(BaseComponent):
            curve: Callable[[float], float] = double

            def tick(self) -> None:
                """Do something, which a component may not."""


def _bullet(manager: EntityManager, index: int) -> Entity:
    entity = manager.create_entity(f"bullet{index}")
    entity.add_component(Poolable())
    return entity


def test_a_pool_does_not_hand_out_what_was_destroyed() -> None:
    """Idle or in play, a destroyed entity leaves the pool."""
    world = EntityManager()
    pool = EntityPool(world, "bullets", 3, _bullet)
    in_play = pool.acquire()
    world.remove_entity(in_play.id)
    world.remove_entity("bullet1")

    assert (pool.available_count, pool.active_count) == (1, 0)
    pool.release(in_play)
    assert pool.acquire().id == "bullet0"
    assert pool.acquire() is None

    world.clear()
    assert (pool.available_count, pool.active_count) == (0, 0)
