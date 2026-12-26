"""What `extends` brings in, when it is worked out again, and what is shared."""

from __future__ import annotations

import copy
import dataclasses
import gc
import json
import pickle
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple  # noqa: UP035 - bare ones are tested

import pytest

from pyguara.common.components import Tag, Transform
from pyguara.common.modifiers import ModifiableValue
from pyguara.common.random import RandomStream
from pyguara.common.types import Rect, Vector2
from pyguara.ecs.component import BaseComponent
from pyguara.ecs.manager import EntityManager
from pyguara.prefabs import (
    ComponentRegistry,
    PrefabCache,
    PrefabChild,
    PrefabData,
    PrefabFactory,
    PrefabVariant,
    SpawnChoice,
    SpawnTable,
    VariantLibrary,
)
from pyguara.prefabs import factory as factory_module
from pyguara.prefabs.types import PrefabInstance


@dataclass
class Bag(BaseComponent):
    """Test data: containers declared in every way that says little."""

    items: List = field(default_factory=list)  # type: ignore[type-arg]  # noqa: UP006
    table: Dict = field(default_factory=dict)  # type: ignore[type-arg]  # noqa: UP006
    marks: Set = field(default_factory=set)  # type: ignore[type-arg]  # noqa: UP006
    pair: Tuple = ()  # type: ignore[type-arg]  # noqa: UP006
    plain: list = field(default_factory=list)  # type: ignore[type-arg]
    fixed: frozenset = frozenset()  # type: ignore[type-arg]
    anything: Any = None
    area: Rect | None = None
    stat: ModifiableValue | None = None


@pytest.fixture
def registry() -> ComponentRegistry:
    made = ComponentRegistry()
    for component in (Tag, Transform, Bag):
        made.register(component)
    return made


@pytest.fixture
def world() -> EntityManager:
    return EntityManager()


def _write(folder: Path, name: str, **data: Any) -> str:
    path = folder / f"{name}.prefab.json"
    path.write_text(json.dumps({"name": name, **data}), encoding="utf-8")
    return str(path)


def _names(world: EntityManager) -> list[str]:
    return [
        e.get_component(PrefabInstance).prefab_path for e in world.get_all_entities()
    ]


class TestWhatIsInherited:
    @pytest.mark.parametrize("resolver", [None, lambda path: None])
    def test_a_missing_parent_is_an_error(
        self, world: EntityManager, registry: ComponentRegistry, resolver: Any
    ) -> None:
        lost = PrefabData("lost", extends="gone", components={"Tag": {"name": "x"}})
        factory = PrefabFactory(world, registry, resolver)
        for call in (factory.create, factory.check, factory.resolve_components):
            with pytest.raises(ValueError, match="'lost' extends 'gone'"):
                call(lost)
        assert list(world.get_all_entities()) == []

    def test_children_and_their_places(
        self, world: EntityManager, registry: ComponentRegistry
    ) -> None:
        prefabs = {
            "torch": PrefabData("torch", components={"Tag": {"name": "torch"}}),
            "sword": PrefabData("sword", components={"Tag": {"name": "sword"}}),
            "goblin": PrefabData(
                "goblin",
                children=[PrefabChild("torch"), PrefabChild("torch", name="hand")],
            ),
            "chief": PrefabData(
                "chief",
                extends="goblin",
                children=[PrefabChild("sword", name="hand"), PrefabChild("sword")],
            ),
        }
        factory = PrefabFactory(world, registry, prefabs.get)
        chief = factory.create(prefabs["chief"])
        assert sorted(_names(world)) == ["chief", "sword", "sword", "torch"]
        hand = world.get_entity("hand")
        assert hand is not None and hand.get_component(Tag).name == "sword"
        world.remove_entity(chief.id)
        assert list(world.get_all_entities()) == []

    def test_an_inherited_child_that_does_not_load_stops_it_before_it_starts(
        self, world: EntityManager, registry: ComponentRegistry
    ) -> None:
        prefabs = {
            "goblin": PrefabData("goblin", children=[PrefabChild("gone")]),
            "chief": PrefabData("chief", extends="goblin"),
        }
        factory = PrefabFactory(world, registry, prefabs.get)
        with pytest.raises(ValueError, match="'gone', which did not load"):
            factory.create(prefabs["chief"])
        with pytest.raises(ValueError, match="'gone', which did not load"):
            factory.check(prefabs["chief"])

    def test_a_prefab_may_extend_a_variant(self) -> None:
        prefabs = {
            "a.json": PrefabData(
                "a", components={"Tag": {"name": "a"}}, tags=["beast"]
            ),
            "b.json": PrefabData("b", extends="big_a", tags=["boss"]),
        }
        library = VariantLibrary(
            {
                "big_a": PrefabVariant("big_a", "a.json", {"Tag": {"name": "big"}}),
                "big_b": PrefabVariant("big_b", "b.json"),
            }
        )
        data = library.resolver(prefabs.get)("big_b")
        assert data is not None
        assert data.components == {"Tag": {"name": "big"}}
        assert data.tags == ["beast", "boss"]

    def test_a_cycle_through_both_is_found(self) -> None:
        prefabs = {"b.json": PrefabData("b", extends="v")}
        library = VariantLibrary({"v": PrefabVariant("v", "b.json")})
        with pytest.raises(ValueError, match="variant cycle: v -> v"):
            library.resolver(prefabs.get)("v")


class TestTags:
    def test_an_entity_has_the_tags_of_everything_it_is_made_from(
        self, world: EntityManager, registry: ComponentRegistry
    ) -> None:
        prefabs = {
            "a.json": PrefabData("a", tags=["beast"]),
            "b.json": PrefabData(
                "b", extends="a.json", tags=["boss"], children=[PrefabChild("c.json")]
            ),
            "c.json": PrefabData("c", tags=["crown"]),
        }
        factory = PrefabFactory(world, registry, prefabs.get)
        boss = factory.create(prefabs["b.json"])
        (crown,) = (e for e in world.get_all_entities() if e is not boss)
        assert (boss.tags, crown.tags) == ({"beast", "boss"}, {"crown"})

        boss.tags.add("dead")
        assert factory.create(prefabs["b.json"]).tags == {"beast", "boss"}


class TestSpawning:
    def test_a_batch_is_whole_or_not_there(
        self, world: EntityManager, registry: ComponentRegistry
    ) -> None:
        prefabs = {
            "leaf": PrefabData("leaf"),
            "good": PrefabData("good", children=[PrefabChild("leaf")]),
            "bad": PrefabData("bad", components={"Tag": {"nme": "typo"}}),
        }
        factory = PrefabFactory(world, registry, prefabs.get)
        before = world.create_entity("before")
        table = SpawnTable([SpawnChoice("good"), SpawnChoice("bad")])
        with pytest.raises(ValueError, match="nme"):
            factory.spawn(table, RandomStream(1), count=30)
        assert list(world.get_all_entities()) == [before]


class TestTheCache:
    def test_a_chain_is_worked_out_once(
        self,
        world: EntityManager,
        registry: ComponentRegistry,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        base = _write(tmp_path, "base", components={"Tag": {"name": "one"}})
        top = _write(tmp_path, "top", extends=base)
        cache = PrefabCache()
        factory = PrefabFactory(world, registry, cache.load)
        made: list[str] = []
        real = factory_module.flatten

        def counted(prefab: PrefabData, resolver: Any) -> PrefabData:
            made.append(prefab.name)
            return real(prefab, resolver)

        monkeypatch.setattr(factory_module, "flatten", counted)

        def spawned() -> str:
            entity = factory.create_from_path(top)
            assert entity is not None
            return str(entity.get_component(Tag).name)

        assert [spawned() for _ in range(5)] == ["one"] * 5
        assert made == ["top"]

        _write(tmp_path, "base", components={"Tag": {"name": "two"}})
        cache.invalidate(base)
        assert spawned() == "two"
        assert made == ["top", "top"]

    def test_data_read_again_is_not_kept_as_it_was(
        self, world: EntityManager, registry: ComponentRegistry, tmp_path: Path
    ) -> None:
        base = _write(tmp_path, "base")
        top = _write(tmp_path, "top", extends=base)
        cache = PrefabCache()
        factory = PrefabFactory(world, registry, cache.load)
        old = []
        for _ in range(5):
            assert factory.create_from_path(top) is not None
            old += [weakref.ref(cache.load(path)) for path in (base, top)]
            cache.invalidate(base)
            cache.invalidate(top)
        gc.collect()
        assert [ref() for ref in old] == [None] * 10

    def test_a_variant_is_worked_out_once_until_what_it_uses_changes(
        self, tmp_path: Path
    ) -> None:
        base = _write(tmp_path, "base", components={"Tag": {"name": "one"}})
        middle = _write(tmp_path, "middle", extends=base)
        cache = PrefabCache()
        library = VariantLibrary({"v": PrefabVariant("v", middle, tags=("t",))})
        resolve = library.resolver(cache.load)
        first = resolve("v")
        assert resolve("v") is first

        _write(tmp_path, "base", components={"Tag": {"name": "two"}})
        cache.invalidate(base)
        second = resolve("v")
        assert second is not None and second.components["Tag"]["name"] == "two"

        library.add(PrefabVariant("v", middle, {"Tag": {"name": "three"}}))
        third = resolve("v")
        assert third is not None and third.components["Tag"]["name"] == "three"

    def test_data_made_in_memory_may_go_on_changing(
        self, world: EntityManager, registry: ComponentRegistry
    ) -> None:
        prefabs = {"base": PrefabData("base", components={"Tag": {"name": "one"}})}
        top = PrefabData("top", extends="base")
        factory = PrefabFactory(world, registry, prefabs.get)
        assert factory.create(top).get_component(Tag).name == "one"
        prefabs["base"].components["Tag"]["name"] = "two"
        assert factory.create(top).get_component(Tag).name == "two"

    def test_what_it_hands_out_refuses_to_change(self, tmp_path: Path) -> None:
        path = _write(
            tmp_path,
            "p",
            components={"Bag": {"items": [[1], {"a": 1}]}},
            tags=["t"],
            children=[{"prefab": "c", "overrides": {"Tag": {}}}],
        )
        data = PrefabCache().load(path)
        assert data is not None
        for change in (
            lambda: data.components.clear(),
            lambda: data.components["Bag"].update(items=[]),
            lambda: data.components["Bag"]["items"].append(2),
            lambda: data.components["Bag"]["items"][1].pop("a"),
            lambda: data.children[0].overrides["Tag"].setdefault("name", "x"),
            lambda: data.tags.append("u"),
        ):
            with pytest.raises(TypeError, match="deepcopy"):
                change()

        for own in (copy.deepcopy(data), pickle.loads(pickle.dumps(data))):  # noqa: S301
            assert own == data
            own.components["Bag"]["items"][0].append(2)
            assert type(own.components) is dict and type(own.tags) is list
        assert json.loads(json.dumps(data.components)) == data.components

    def test_only_a_missing_file_is_no_prefab(self, tmp_path: Path) -> None:
        assert PrefabCache().load(str(tmp_path / "gone.prefab.json")) is None

    @pytest.mark.parametrize(
        ("name", "text", "why"),
        [
            ("p.prefab.json", "{nope", "not valid JSON"),
            ("p.prefab.yaml", "a: [", "not valid YAML"),
            ("p.prefab", "{nope", "not valid JSON"),
            ("p.prefab.json", "[]", "mapping at the top"),
            ("p.prefab.json", '{"components": {"Tag": 3}}', "components"),
            ("p.prefab.json", '{"children": {}}', "must be a list"),
            ("p.prefab.json", '{"children": [{"name": "x"}]}', "must name its"),
            ("p.prefab.json", '{"children": ["x"]}', "must name its"),
        ],
    )
    def test_a_file_that_is_not_a_prefab_says_so(
        self, tmp_path: Path, name: str, text: str, why: str
    ) -> None:
        (tmp_path / name).write_text(text, encoding="utf-8")
        with pytest.raises(ValueError, match=rf"p\.prefab.*{why}"):
            PrefabCache().load(str(tmp_path / name))


class TestFields:
    @pytest.mark.parametrize(
        "data",
        [
            {"x": 1, "y": 2, "width": 3, "height": 4},
            [1, 2, 3, 4],
            Rect(1, 2, 3, 4),
        ],
    )
    def test_a_rect_in_every_spelling(
        self, registry: ComponentRegistry, data: Any
    ) -> None:
        bag = registry.create("Bag", {"area": data})
        assert isinstance(bag, Bag)
        assert bag.area == Rect(1, 2, 3, 4) and bag.area is not data

    @pytest.mark.parametrize(
        "data",
        [[1, 2, 3], {"x": 1}, "1,2,3,4", [1, 2, 3, "4"], [1, 2, 3, float("nan")]],
    )
    def test_what_is_no_rect_is_refused(
        self, registry: ComponentRegistry, data: Any
    ) -> None:
        with pytest.raises(ValueError, match="Rect"):
            registry.create("Bag", {"area": data})

    def test_containers_that_do_not_say_what_they_hold(
        self, registry: ComponentRegistry
    ) -> None:
        bag = registry.create(
            "Bag",
            {
                "items": [1, [2]],
                "table": {"a": [1]},
                "marks": [1, 1, 2],
                "pair": [1, 2],
                "plain": [3],
                "fixed": [4],
            },
        )
        assert isinstance(bag, Bag)
        assert (bag.items, bag.table, bag.plain) == ([1, [2]], {"a": [1]}, [3])
        assert (bag.marks, bag.pair, bag.fixed) == ({1, 2}, (1, 2), frozenset({4}))

    def test_two_components_from_one_prefab_share_nothing(
        self, world: EntityManager, registry: ComponentRegistry, tmp_path: Path
    ) -> None:
        path = _write(
            tmp_path,
            "p",
            components={"Bag": {"items": [[1]], "table": {"a": [1]}, "anything": [1]}},
        )
        factory = PrefabFactory(world, registry, PrefabCache().load)
        first, second = (factory.create_from_path(path) for _ in range(2))
        assert first is not None and second is not None
        bag = first.get_component(Bag)
        bag.items[0].append(2)
        bag.table["a"].append(2)
        bag.anything.append(2)
        other = second.get_component(Bag)
        assert (other.items, other.table, other.anything) == ([[1]], {"a": [1]}, [1])

    def test_objects_given_as_data_are_copied_too(
        self, world: EntityManager, registry: ComponentRegistry
    ) -> None:
        stat = ModifiableValue(3.0)
        prefab = PrefabData("p", components={"Bag": {"stat": stat, "anything": stat}})
        bag = PrefabFactory(world, registry).create(prefab).get_component(Bag)
        assert bag.stat is not stat and bag.anything is not stat

    def test_a_deserializer_may_keep_what_it_is_given(
        self, registry: ComponentRegistry
    ) -> None:
        registry.register_deserializer("Bag", lambda data: Bag(table=data))
        data = {"a": [1]}
        bag = registry.create("Bag", data)
        assert isinstance(bag, Bag)
        bag.table["a"].append(2)
        assert data == {"a": [1]}


def test_the_positions_given_to_a_spawn_are_each_entitys_own(
    world: EntityManager, registry: ComponentRegistry
) -> None:
    prefabs = {"p": PrefabData("p", components={"Transform": {"rotation": 1.0}})}
    factory = PrefabFactory(world, registry, prefabs.get)
    made = factory.spawn(
        SpawnTable([SpawnChoice("p")]),
        RandomStream(1),
        count=2,
        positions=[Vector2(1, 1), Vector2(2, 2)],
    )
    assert [e.get_component(Transform).position for e in made] == [(1, 1), (2, 2)]
    assert dataclasses.asdict(prefabs["p"])["components"] == {
        "Transform": {"rotation": 1.0}
    }
