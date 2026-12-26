"""A component is a dataclass and nothing more."""

from __future__ import annotations

import ast
import copy
import subprocess
from dataclasses import dataclass, fields
from pathlib import Path

import pytest

from pyguara.ecs import BaseComponent, Entity, StrictComponent

ROOT = Path(__file__).resolve().parent.parent


@dataclass(slots=True)
class Plain(BaseComponent):
    amount: int = 1


@dataclass(slots=True)
class Checked(BaseComponent):
    amount: int = 1

    def __post_init__(self) -> None:
        if self.amount < 0:
            raise ValueError("negative")


@dataclass
class WithDict(BaseComponent):
    amount: int = 1


@pytest.mark.parametrize("kind", [Plain, Checked, WithDict])
def test_a_dataclass_component_knows_its_entity(kind: type) -> None:
    component = kind(3)
    assert component.entity is None

    entity = Entity("hero")
    entity.add_component(component)
    assert component.entity is entity

    entity.remove_component(kind)
    assert component.entity is None


def test_a_copy_is_attached_to_nothing() -> None:
    assert copy.deepcopy(Plain(2)).entity is None


def test_the_owner_is_no_field() -> None:
    assert [f.name for f in fields(Plain)] == ["amount"]
    assert Plain(1) == Plain(1)


def test_a_classmethod_may_make_one() -> None:
    @dataclass(slots=True)
    class Size(BaseComponent):
        side: float = 1.0

        @classmethod
        def half(cls) -> Size:
            return cls(0.5)

    assert Size.half().side == 0.5


def test_the_old_name_warns() -> None:
    with pytest.warns(DeprecationWarning, match="Old derives from StrictComponent"):

        @dataclass(slots=True)
        class Old(StrictComponent):
            amount: int = 1

    assert Old().entity is None


def test_nothing_calls_the_base_from_post_init() -> None:
    """The workaround the base class once needed does not come back."""
    listed = subprocess.run(
        ["git", "ls-files", "pyguara", "examples"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    found = [
        path
        for path in listed
        if path.endswith(".py") and _calls_base((ROOT / path).read_text("utf-8"))
    ]
    assert found == []


def _calls_base(source: str) -> bool:
    if "Component.__init__(self)" not in source:
        return False
    return any(
        isinstance(node, ast.Call)
        and ast.unparse(node.func).endswith("Component.__init__")
        for node in ast.walk(ast.parse(source))
    )
