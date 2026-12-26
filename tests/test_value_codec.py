"""One codec for scene files, prefabs, the configuration and the editor."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Any, Literal, NewType, Protocol

import pytest

from pyguara.common.codec import ValueCodec, decode, encode
from pyguara.common.modifiers import ModifiableValue, Modifier, ModifierType
from pyguara.common.types import Color, Rect, Vector2


class Mood(Enum):
    CALM = "calm"
    ANGRY = "angry"


class Level(IntEnum):
    LOW = 1
    HIGH = 2


class Corner(Enum):
    TOP = (0, 1)


class Named(Protocol):
    name: str


@dataclass
class Part:
    at: Vector2 = field(default_factory=lambda: Vector2(0, 0))
    mood: Mood = Mood.CALM


@dataclass
class Machine:
    parts: list[Part] = field(default_factory=list)
    prices: dict[int, float] = field(default_factory=dict)
    moods: dict[Mood, int] = field(default_factory=dict)
    cells: set[tuple[int, int]] = field(default_factory=set)
    area: Rect | None = None
    tint: Color = field(default_factory=lambda: Color(1, 2, 3))
    power: ModifiableValue | float = 1.0
    corner: Corner = Corner.TOP
    running: bool = field(default=False, init=False)
    _handle: Any = None


UserId = NewType("UserId", str)


def test_a_dataclass_comes_back_from_json_as_it_was() -> None:
    machine = Machine(
        parts=[Part(Vector2(1, 2), Mood.ANGRY), Part()],
        prices={3: 1.5},
        moods={Mood.ANGRY: 2},
        cells={(1, 2), (0, 5)},
        area=Rect(1, 2, 3, 4),
    )

    stored = json.loads(json.dumps(encode(machine)))

    assert ValueCodec().build(Machine, stored) == machine
    assert "running" not in stored
    assert "_handle" not in stored


def test_a_modifiable_value_is_stored_as_its_base() -> None:
    power = ModifiableValue(10.0)
    power.add_modifier(Modifier(5.0, ModifierType.FLAT, source="ring"))

    assert encode(power) == 10.0
    assert decode(10, ModifiableValue).value == 10.0


@pytest.mark.parametrize(
    ("value", "declared", "read"),
    [
        (3.0, int, 3),
        (None, int | None, None),
        ([1, 2], Vector2 | None, Vector2(1, 2)),
        ("7", int | str, "7"),
        (7, int | str, 7),
        ([1, 2], float | Vector2, Vector2(1, 2)),
        ("#ff0000", Color, Color(255, 0, 0)),
        (2, Level, Level.HIGH),
        ("high", Level, Level.HIGH),
        ([0, 1], Corner, Corner.TOP),
        ([[1, 2]], tuple[Vector2, ...], (Vector2(1, 2),)),
        ([1, "a"], tuple[int, str], (1, "a")),
        ({"1": "calm"}, dict[int, Mood], {1: Mood.CALM}),
        ("easy", Literal["easy", "hard"], "easy"),
        ("ana", UserId, "ana"),
        ({"free": "form"}, Any, {"free": "form"}),
        (3, Named, 3),
    ],
)
def test_a_value_is_read_as_its_declared_type(
    value: Any, declared: Any, read: Any
) -> None:
    result = decode(value, declared)

    assert result == read
    assert type(result) is type(read)


@pytest.mark.parametrize(
    ("value", "declared"),
    [
        ("5", int),
        (True, int),
        (1, bool),
        (True, Level),
        (None, float),
        (None, list[int]),
        ("ab", list[str]),
        (["x"], list[int]),
        ([1, 2, 3], tuple[int, int]),
        ({"a": 1}, dict[int, int]),
        ("medium", Literal["easy", "hard"]),
        ("x", int | float),
        ({"x": 1}, Vector2),
        ({"x": 1, "y": "2"}, Vector2),
        ([0, 0, float("nan"), 1], Rect),
        ("furious", Mood),
    ],
)
def test_what_is_not_that_type_is_refused(value: Any, declared: Any) -> None:
    with pytest.raises(ValueError, match="expected"):
        decode(value, declared)


def test_a_lenient_codec_takes_a_plain_value_as_it_is() -> None:
    codec = ValueCodec(strict=False)

    assert codec.decode("5", int) == "5"
    assert codec.decode(2.5, int) == 2.5
    assert codec.decode(None, float) is None
    # What the engine would have to make still has to be makeable.
    with pytest.raises(ValueError, match="a Vector2"):
        codec.decode("there", Vector2 | None)


def test_an_error_says_where_it_is() -> None:
    with pytest.raises(
        ValueError, match=r"Machine\.parts: Part\.at: expected a Vector"
    ):
        ValueCodec().build(Machine, {"parts": [{"at": "here"}]})


def test_it_shares_nothing_with_the_data() -> None:
    data = {"free": [1]}

    made = decode(data, dict)
    made["free"].append(2)

    assert data == {"free": [1]}


def test_a_child_knows_what_its_parent_learns_and_not_the_reverse() -> None:
    parent = ValueCodec(strict=False)
    child = parent.child()
    parent.register(Named, lambda value: f"parent:{value}")
    child.register(Part, lambda value: f"child:{value}")

    assert child.decode("a", Named) == "parent:a"
    assert child.decode("a", Part) == "child:a"
    assert child.decode("a", Part | Mood) == "child:a"
    assert parent.decode("a", Part) == "a"


def test_a_strict_child_knows_its_parents_types() -> None:
    parent = ValueCodec()
    child = parent.child()
    parent.register(Named, lambda value: f"parent:{value}")

    assert child.decode("a", Named) == "parent:a"
    assert child.child().decode([1, 2], Vector2) == Vector2(1, 2)
    with pytest.raises(ValueError):
        child.decode("a", int)


def test_a_union_is_decided_without_making_the_codec_strict() -> None:
    """A converter runs in the middle of it, and may use the same codec."""
    codec = ValueCodec(strict=False)
    inside: list[Any] = []

    def make(value: Any) -> str:
        inside.append(codec.decode("not a number", int))
        return f"named:{value}"

    codec.register(Named, make)

    assert codec.decode("a", Named | int) == "named:a"
    assert inside == ["not a number"]
