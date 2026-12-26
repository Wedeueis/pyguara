"""Every component reports `entity` as None before it is attached.

A `@dataclass` component's generated `__init__` does not call the base's, so
`BaseComponent.entity` has to answer for one that nothing has set. This finds
every component by reflection, whatever its constructor does.
"""

import dataclasses
import importlib
import inspect
import pkgutil
from unittest.mock import MagicMock

import pytest

import pyguara
from pyguara.columnar import Table, TableView
from pyguara.common.types import Vector2
from pyguara.ecs.component import BaseComponent


def _every_component() -> list[type]:
    """Import the whole package, then collect `BaseComponent`'s subclasses.

    The import walk is what makes this exhaustive: a component in a module
    no test imports is still a component, and is exactly the one likely to
    be missed.
    """
    for module in pkgutil.walk_packages(pyguara.__path__, "pyguara."):
        try:
            importlib.import_module(module.name)
        except Exception:  # noqa: BLE001 - an optional backend, not our concern
            continue

    found: list[type] = []

    def walk(cls: type) -> None:
        for sub in cls.__subclasses__():
            found.append(sub)
            walk(sub)

    walk(BaseComponent)

    # Engine components only. `__subclasses__()` also sees components that
    # other test modules define, and which of those exist depends on what
    # the session has imported -- so including them makes this test
    # order-dependent, and makes it police fixtures rather than the engine.
    #
    # By name, and the last of a name wins: `@dataclass(slots=True)` makes a
    # second class, and the first is listed until the garbage collector runs.
    engine = {
        f"{c.__module__}.{c.__qualname__}": c
        for c in found
        if c.__module__.startswith("pyguara.")
    }
    return [engine[name] for name in sorted(engine)]


@dataclasses.dataclass
class _Row:
    position: Vector2


def _construct(cls: type) -> object:
    """Build `cls`, mocking whatever its constructor insists on.

    Three shapes to cover: a component that takes nothing, a dataclass
    with required fields, and a component with a hand-written `__init__`
    (`Animator`, `AnimationStateMachine`, `DirectionalAnimator`). Raises
    if none works, so a component is never skipped quietly -- a skip here
    would read as a pass.
    """
    if cls is TableView:  # which reads the table it is given
        return TableView(Table(_Row), [MagicMock()])

    try:
        return cls()
    except TypeError:
        pass

    if dataclasses.is_dataclass(cls):
        required = {
            f.name: MagicMock()
            for f in dataclasses.fields(cls)
            if f.default is dataclasses.MISSING
            and f.default_factory is dataclasses.MISSING
        }
        return cls(**required)

    parameters = inspect.signature(cls.__init__).parameters
    required = {
        name: MagicMock()
        for name, p in parameters.items()
        if name != "self"
        and p.default is inspect.Parameter.empty
        and p.kind
        not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
    }
    return cls(**required)


COMPONENTS = _every_component()


def test_reflection_found_the_components():
    """A guard on the guard: if the import walk silently found nothing, the
    parametrised test below would vacuously pass."""
    assert len(COMPONENTS) > 30, f"only found {len(COMPONENTS)} components"


@pytest.mark.parametrize(
    "component", COMPONENTS, ids=lambda c: f"{c.__module__}.{c.__name__}"
)
def test_entity_reads_as_none_before_attach(component):
    assert _construct(component).entity is None
