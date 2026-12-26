"""A table's columns, rows and ids."""

from __future__ import annotations

import copy
import enum
import json
from dataclasses import dataclass, field

import numpy as np
import pytest

from pyguara.columnar import Table
from pyguara.common.types import Color, Vector2


class Mood(enum.IntEnum):
    CALM = 0
    ANGRY = 1


@dataclass
class Ember:
    position: Vector2
    velocity: Vector2 = field(default_factory=lambda: Vector2(1.0, 2.0))
    life: float = 3.0
    hits: int = 0
    wet: bool = False
    mood: Mood = Mood.CALM
    tint: Color = field(default_factory=lambda: Color(255, 128, 0))


@pytest.fixture
def embers() -> Table[Ember]:
    table = Table(Ember)
    table.spawn(4, position=[(0, 0), (1, 10), (2, 20), (3, 30)], hits=[0, 1, 2, 3])
    return table


def test_a_column_is_shaped_by_its_type(embers: Table[Ember]) -> None:
    shapes = {
        name: (embers[name].dtype.str, embers[name].shape) for name in embers.fields
    }
    assert shapes == {
        "position": ("<f8", (4, 2)),
        "velocity": ("<f8", (4, 2)),
        "life": ("<f8", (4,)),
        "hits": ("<i8", (4,)),
        "wet": ("|b1", (4,)),
        "mood": ("<i8", (4,)),
        "tint": ("|u1", (4, 4)),
    }  # fmt: skip
    assert embers["velocity"].tolist() == [[1.0, 2.0]] * 4
    assert embers["tint"][3].tolist() == [255, 128, 0, 255]


def test_a_rule_writes_the_columns_in_place(embers: Table[Ember]) -> None:
    embers["position"] += embers["velocity"] * 0.5
    embers["life"] -= 1.0
    embers["wet"] = embers["position"][:, 1] > 15.0
    assert embers["position"].tolist() == [[0.5, 1], [1.5, 11], [2.5, 21], [3.5, 31]]
    assert embers["life"].tolist() == [2.0] * 4
    assert embers["wet"].tolist() == [False, False, True, True]


def test_an_instance_goes_in_and_comes_out_the_same(embers: Table[Ember]) -> None:
    ember = Ember(
        Vector2(7, 8), Vector2(0.1, 0.2), 0.3, 9, True, Mood.ANGRY, Color(1, 2, 3, 4)
    )
    row_id = embers.add(ember)
    back = embers.get(row_id)
    assert back == ember
    assert type(back.position) is Vector2 and type(back.tint) is Color
    assert back.wet is True and back.mood is Mood.ANGRY and type(back.hits) is int
    assert embers.pop(row_id) == ember
    assert len(embers) == 4 and not embers.alive(row_id)[0]


def test_removing_keeps_the_order_and_the_ids(embers: Table[Ember]) -> None:
    ids = embers.ids.tolist()
    assert embers.remove(embers["hits"] == 1) == 1
    assert embers.remove([2, 2, 2]) == 1  # by row, however often it is named
    assert embers["hits"].tolist() == [0, 2]
    assert embers.ids.tolist() == [ids[0], ids[2]]
    assert embers.rows([ids[2], ids[0]]).tolist() == [1, 0]
    assert embers.alive(ids).tolist() == [True, False, True, False]
    with pytest.raises(KeyError, match=str(ids[1])):
        embers.row(ids[1])
    embers.clear()
    assert len(embers) == 0 and not embers.alive(ids).any()
    assert embers.spawn(1, position=(0, 0))[0] > ids[-1], "an id was used again"


@pytest.mark.parametrize("nothing", [[], np.empty(0, np.int64), np.zeros(4, bool)])
def test_removing_nothing_leaves_the_arrays_live(
    embers: Table[Ember], nothing: object
) -> None:
    life = embers["life"]
    assert embers.remove(nothing) == 0  # type: ignore[arg-type]
    life[0] = 9.0
    assert embers["life"][0] == 9.0


def test_an_array_from_before_a_change_cannot_be_written(embers: Table[Ember]) -> None:
    for change in (
        lambda: embers.remove([0]),
        lambda: embers.spawn(1, position=(0, 0)),
        lambda: embers.spawn(500, position=(0, 0)),
        embers.clear,
    ):
        life = embers["life"]
        change()
        with pytest.raises(ValueError, match="read-only"):
            life[0] = 5.0


def test_a_spawn_that_fails_adds_nothing(embers: Table[Ember]) -> None:
    life = embers["life"]
    with pytest.raises(TypeError, match="did you mean 'position'"):
        embers.spawn(1, positon=(0, 0))
    with pytest.raises(TypeError, match=r"Ember.position has no default"):
        embers.spawn(1000)
    with pytest.raises(ValueError, match="broadcast"):
        embers.spawn(3, position=[(0, 0), (1, 1)])
    with pytest.raises(ValueError, match="-1"):
        embers.spawn(-1, position=(0, 0))
    with pytest.raises(ValueError, match="0 to 255"):
        embers.spawn(1, position=(0, 0), tint=(256, 0, 0, 0))
    assert len(embers) == 4
    # The third had grown the columns: an array from before is no longer them.
    if life.flags.writeable:
        life[0] = 8.0
        assert embers["life"][0] == 8.0


def test_a_value_that_would_be_rounded_is_refused(embers: Table[Ember]) -> None:
    with pytest.raises(TypeError, match="float64"):
        embers["hits"] = 0.5
    with pytest.raises(KeyError, match="did you mean 'life'"):
        embers["lief"] = 0.5
    with pytest.raises(IndexError, match="mask"):
        embers.remove(np.zeros(3, bool))
    with pytest.raises(IndexError):
        embers.remove([4])


def test_a_new_row_starts_where_it_was_put() -> None:
    @dataclass
    class Moving:
        position: Vector2
        previous_position: Vector2 = field(default_factory=Vector2.zero)

    table = Table(Moving)
    table.spawn(2, position=[(1, 2), (3, 4)])
    table.spawn(1, position=(5, 6), previous_position=(0, 6))
    assert table["previous_position"].tolist() == [[1, 2], [3, 4], [0, 6]]


@pytest.mark.parametrize(
    ("annotation", "extra"),
    [("str", ""), ("list[int]", ""), ("float | None", ""), ("float", "init=False")],
)
def test_a_field_that_is_no_column_is_refused(annotation: str, extra: str) -> None:
    names: dict[str, object] = {"dataclass": dataclass, "field": field}
    given = f"= field({extra})" if extra else ""
    exec(  # noqa: S102 - a class for each case
        f"@dataclass\nclass Odd:\n    name: {annotation} {given}\n", names
    )
    with pytest.raises(TypeError, match=r"Odd\.name cannot be a column"):
        Table(names["Odd"])  # type: ignore[arg-type]


def test_what_is_no_row_type_is_refused() -> None:
    @dataclass
    class Empty:
        pass

    @dataclass
    class Unplaced:
        previous_position: Vector2

    with pytest.raises(TypeError, match="dataclass"):
        Table(int)
    with pytest.raises(TypeError, match="no fields"):
        Table(Empty)
    with pytest.raises(TypeError, match="beside a `position`"):
        Table(Unplaced)


def test_it_is_saved_and_restored_through_json(embers: Table[Ember]) -> None:
    embers["position"] /= 3.0
    embers.remove([1])
    saved = json.loads(json.dumps(embers.to_dict()))
    restored = Table(Ember)
    restored.spawn(9, position=(0, 0))
    old = restored["life"]
    restored.restore(saved)
    assert restored.to_dict() == embers.to_dict()
    assert not old.flags.writeable
    assert restored.spawn(1, position=(0, 0)) == embers.spawn(1, position=(0, 0))


def test_a_save_from_another_version_is_read(embers: Table[Ember]) -> None:
    saved = embers.to_dict()
    del saved["columns"]["life"]
    saved["columns"]["smell"] = [1, 2, 3, 4]
    restored = Table(Ember)
    restored.restore(saved)
    assert restored["life"].tolist() == [3.0] * 4
    del saved["columns"]["position"]
    with pytest.raises(TypeError, match="position has no default"):
        restored.restore(saved)


@pytest.mark.parametrize(
    "damage",
    [
        lambda saved: saved.pop("ids"),
        lambda saved: saved.update(ids=[4, 3, 2, 1]),
        lambda saved: saved.update(ids=[1, 1, 2, 3]),
        lambda saved: saved.update(next_id=2),
        lambda saved: saved.update(columns=None),
        lambda saved: saved["columns"].update(life=[1.0]),
        lambda saved: saved["columns"].update(life=["a", "b", "c", "d"]),
        lambda saved: saved["columns"].update(life=["1", "2", "3", "4"]),
        lambda saved: saved["columns"].update(hits=[1.5, 2, 3, 4]),
        lambda saved: saved["columns"].update(wet=[0, 1, 2, 3]),
        lambda saved: saved["columns"].update(tint=[[-1, 0, 0, 0]] * 4),
        lambda saved: saved.update(ids=[1.5, 2, 3, 4]),
        lambda saved: saved["columns"].update(tint=[[999, 0, 0, 0]] * 4),
    ],
)
def test_a_damaged_save_changes_nothing(embers: Table[Ember], damage) -> None:
    before = embers.to_dict()
    saved = copy.deepcopy(before)
    damage(saved)
    with pytest.raises(ValueError):
        embers.restore(saved)
    assert embers.to_dict() == before


def test_a_copy_is_its_own_table(embers: Table[Ember]) -> None:
    embers["life"]  # an array handed out before the copy  # noqa: B018
    other = copy.deepcopy(embers)
    other["life"] = 1.0
    other.remove([0])
    assert embers["life"].tolist() == [3.0] * 4
    assert other["life"].tolist() == [1.0] * 3
    assert repr(other) == "Table(Ember, 3 rows)"


def test_an_empty_table_is_not_false() -> None:
    assert Table(Ember)


def test_random_changes_agree_with_a_list() -> None:
    """Adding and removing at random, held to a plain list of instances."""
    rng = np.random.default_rng(5)
    table, model = Table(Ember), {}
    for _ in range(300):
        count = int(rng.integers(0, 30))
        hits = rng.integers(0, 1000, count)
        ids = table.spawn(count, position=np.stack([hits, -hits], axis=1), hits=hits)
        model.update(zip(ids.tolist(), hits.tolist(), strict=True))
        gone = rng.random(len(table)) < 0.12
        for row_id in table.ids[gone].tolist():
            del model[row_id]
        table.remove(gone)
        assert table.ids.tolist() == list(model)
        assert table["hits"].tolist() == list(model.values())
        assert table["position"][:, 1].tolist() == [-hit for hit in model.values()]


def test_removing_keeps_the_room_there_was(embers: Table[Ember]) -> None:
    embers.spawn(96, position=(0, 0))
    embers.remove([0])
    memory = {id(embers._columns["life"]), id(embers._spare["life"])}
    for _ in range(20):
        embers.remove(range(10))
        embers.spawn(10, position=(0, 0))
        assert {id(embers._columns["life"]), id(embers._spare["life"])} == memory
    assert len(embers) == 99


def test_an_array_from_before_a_removal_still_reads_as_it_was(
    embers: Table[Ember],
) -> None:
    before = embers["hits"]
    embers.remove([1])
    assert before.tolist() == [0, 1, 2, 3]
    assert embers["hits"].tolist() == [0, 2, 3]


@pytest.mark.parametrize("next_id", [0, -5])
def test_a_save_whose_next_id_is_no_id_is_refused(
    embers: Table[Ember], next_id: int
) -> None:
    empty = {**Table(Ember).to_dict(), "next_id": next_id}
    with pytest.raises(ValueError, match="rise from 1"):
        embers.restore(empty)
    assert len(embers) == 4


def test_a_restored_table_shares_nothing_with_what_it_was_given(
    embers: Table[Ember],
) -> None:
    saved = embers.to_dict()
    saved["ids"] = np.array(saved["ids"], dtype=np.int64)
    saved["columns"]["life"] = np.array(saved["columns"]["life"])
    restored = Table(Ember)
    restored.restore(saved)

    saved["ids"][:] = 99
    saved["columns"]["life"][:] = 0.0

    assert restored.ids.tolist() == [1, 2, 3, 4]
    assert restored["life"].tolist() == [3.0] * 4


@pytest.mark.parametrize("duplicate", [copy.copy, copy.deepcopy])
def test_a_copy_can_be_changed(embers: Table[Ember], duplicate) -> None:
    embers.remove([0])
    made = duplicate(embers)
    for _ in range(3):
        made.remove([0])
        made.spawn(2, position=(9, 9))
    assert made["hits"].tolist() == [0] * 6
    assert made.ids.tolist() == [5, 6, 7, 8, 9, 10]
