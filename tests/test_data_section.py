"""Reading data files strictly: every mistake names its file and field."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from pyguara import assets
from pyguara.common.types import Color
from pyguara.resources import DataError, DataSection


def _of(**raw: Any) -> DataSection:
    return DataSection(raw, "sword.json")


def test_every_kind_of_value_is_read() -> None:
    raw = {
        "power": 4,
        "weight": 1.5,
        "luck": 0.25,
        "cursed": False,
        "kind": "blade",
        "tint": "#10203040",
        "range": [1, 2.5],
        "tags": ["old", "rare"],
        "tints": ["#FFFFFF"],
        "maker": {"name": "Ana"},
        "gems": [{"name": "ruby"}, {"name": "opal"}],
        "bonus": {"fire": {"add": 1}, "ice": {"add": 2}},
    }
    with DataSection(raw, "sword.json") as section:
        assert section.fields() == tuple(raw)
        assert section.whole("power", 1) == 4
        assert section.number("weight") == 1.5
        assert section.fraction("luck") == 0.25
        assert section.flag("cursed") is False
        assert section.text("kind", {"blade", "blunt"}) == "blade"
        assert section.color("tint") == Color(16, 32, 48, 64)
        assert section.numbers("range", count=2) == (1.0, 2.5)
        assert section.texts("tags") == ("old", "rare")
        assert section.colors("tints") == (Color(255, 255, 255),)
        assert section.section("maker").text("name") == "Ana"
        assert [gem.text("name") for gem in section.sections("gems")] == [
            "ruby",
            "opal",
        ]
        bonus = section.section("bonus")
        assert {name: inner.whole("add") for name, inner in bonus.named_sections()} == {
            "fire": 1,
            "ice": 2,
        }
        assert not section.has("owner")
        assert section.optional_section("owner") is None


@pytest.mark.parametrize(
    ("raw", "read", "says"),
    [
        ({}, lambda s: s.number("a"), "a is missing"),
        ({"a": True}, lambda s: s.number("a"), "a must be a number, not True"),
        ({"a": float("nan")}, lambda s: s.number("a"), "a must be a number, not nan"),
        ({"a": 0}, lambda s: s.whole("a", 1), "a must be at least 1, not 0"),
        ({"a": 2}, lambda s: s.fraction("a"), "a must be at most 1.0, not 2"),
        ({"a": 1.5}, lambda s: s.whole("a"), "a must be a whole number, not 1.5"),
        ({"a": 1}, lambda s: s.flag("a"), "a must be true or false, not 1"),
        ({"a": 1}, lambda s: s.text("a"), "a must be text, not 1"),
        (
            {"a": "blad"},
            lambda s: s.text("a", {"blunt", "blade"}),
            "a is 'blad', but can only be: blade, blunt; did you mean 'blade'?",
        ),
        ({"a": "red"}, lambda s: s.color("a"), "a must be a colour like #RRGGBB"),
        ({"a": []}, lambda s: s.colors("a"), "a needs at least one colour"),
        ({"a": ["#FFFFFF", "x"]}, lambda s: s.colors("a"), "a[1] must be a colour"),
        ({"a": 1}, lambda s: s.texts("a"), "a must be a list"),
        ({"a": ["x", "x"]}, lambda s: s.texts("a"), "a says the same thing twice"),
        ({"a": [1]}, lambda s: s.numbers("a", count=2), "a must be a list of 2 num"),
        ({"a": [1, "x"]}, lambda s: s.numbers("a"), "a[1] must be a number, not 'x'"),
        ({"a": 1}, lambda s: s.section("a"), "a must be an object"),
        ({"a": [{}, 1]}, lambda s: list(s.sections("a")), "a[1] must be an object"),
        (
            {"power": 1, "lcuk": 2},
            lambda s: s.fields({"power", "luck"}),
            "lcuk is 'lcuk', but can only be: luck, power; did you mean 'luck'?",
        ),
        (
            {"a": {"fier": {}}},
            lambda s: list(s.section("a").named_sections({"fire"})),
            "a.fier is 'fier', but can only be: fire; did you mean 'fire'?",
        ),
    ],
)
def test_a_mistake_names_the_file_and_the_field(raw: Any, read: Any, says: str) -> None:
    with pytest.raises(DataError) as caught:
        read(DataSection(raw, "sword.json"))
    assert str(caught.value).startswith(f"sword.json: {says}")


def test_a_field_nothing_read_is_a_mistake() -> None:
    with (
        pytest.raises(
            DataError, match="powr isn't a known field.*did you mean 'power'"
        ),
        _of(powr=1) as section,
    ):
        section.has("power")


def test_another_error_is_not_hidden_by_unread_fields() -> None:
    with pytest.raises(KeyError), _of(power=1):
        raise KeyError("something else")


def test_a_nested_mistake_gives_the_whole_path() -> None:
    section = DataSection({"gems": [{}, {"cut": {"size": "x"}}]}, "sword.json")
    _, gem = section.sections("gems")
    with pytest.raises(DataError, match=r"gems\[1\]\.cut\.size must be a number"):
        gem.section("cut").number("size")


def test_a_subclass_reaches_the_sections_inside() -> None:
    class Cells(DataSection):
        def cell(self, key: str) -> tuple[int, int]:
            x, y = self.numbers(key, 0, count=2)
            return int(x), int(y)

    raw = {"a": {"at": [1, 2]}, "b": [{"at": [3, 4]}]}
    section = Cells(raw, "map.json")
    assert section.section("a").cell("at") == (1, 2)
    assert [inner.cell("at") for inner in section.sections("b")] == [(3, 4)]


def test_files_that_cannot_be_read_say_why(tmp_path: Path) -> None:
    broken, latin = tmp_path / "broken.json", tmp_path / "latin.json"
    broken.write_text('{\n"a": }', encoding="utf-8")
    latin.write_bytes(b'{"a": "\xe9"}')
    with pytest.raises(DataError, match="there's no such file"):
        DataSection.open(tmp_path / "none.json")
    with pytest.raises(DataError, match=r"^data/b\.json: isn't valid JSON, line 2"):
        DataSection.open(broken, "data/b.json")
    with pytest.raises(DataError, match="isn't UTF-8 text"):
        DataSection.open(latin)


def test_a_file_is_read_from_a_mounted_pack(tmp_path: Path) -> None:
    game = tmp_path / "game"
    game.mkdir()
    with zipfile.ZipFile(tmp_path / "game.pak", "w") as archive:
        archive.writestr("data/sword.json", json.dumps({"power": 3}))
    assets.mount_pack(tmp_path / "game.pak", root=game)
    try:
        with DataSection.open(game / "data" / "sword.json") as section:
            assert section.whole("power") == 3
    finally:
        assets.unmount_all()


@pytest.mark.parametrize(
    "read",
    [
        lambda section: section.section("maker").text("name"),
        lambda section: section.optional_section("maker").text("name"),
        lambda section: [s.text("name") for s in section.sections("gems")],
        lambda section: [
            s.whole("add") for _, s in section.section("b").named_sections()
        ],
    ],
)
def test_an_unread_field_of_a_section_inside_is_a_mistake(read: Any) -> None:
    """Whether or not the section was read in a `with` of its own."""
    raw = {
        "maker": {"name": "Ana", "nmae": 1},
        "gems": [{"name": "ruby"}, {"name": "opal", "nmae": 1}],
        "b": {"fire": {"add": 1, "nmae": 1}},
    }
    with (
        pytest.raises(DataError, match=r"\.nmae isn't a known field"),
        DataSection(raw, "sword.json") as section,
    ):
        for key in raw:
            section.raw(key)
        read(section)


def test_a_section_may_be_asked_for_a_field_at_a_time() -> None:
    with _of(size={"width": 3, "height": 4}) as section:
        assert section.section("size").whole("width") == 3
        assert section.section("size").whole("height") == 4


def test_a_section_with_a_with_of_its_own_answers_for_itself() -> None:
    with (
        _of(size={"width": 3, "extra": 4}) as section,
        pytest.raises(DataError, match="size.extra"),
        section.section("size") as size,
    ):
        size.whole("width")
