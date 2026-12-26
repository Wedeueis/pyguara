"""No two packages of the engine import each other.

A package that both uses another and is used by it cannot be read, tested or
replaced alone, and which of the two is imported first starts to matter.
"""

import ast
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

import pyguara

ROOT = Path(pyguara.__file__).parent

DEFERRED = {
    # `Scene.application` hands a scene the application that runs it.
    ("scene", "application"),
    # A dispatcher made without a logger asks for the default one.
    ("events", "log"),
}
"""Imports inside a function that close a cycle, each with its reason."""


def _imports(body: list[ast.stmt], deferred: bool) -> Iterator[tuple[str, bool]]:
    """Yield each module imported while running, and whether by a function."""
    for node in body:
        if isinstance(node, ast.Import):
            yield from ((name.name, deferred) for name in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                yield node.module, deferred
        elif isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test):
            yield from _imports(node.orelse, deferred)
        else:
            inside = deferred or isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef)
            )
            for name in ("body", "orelse", "finalbody"):
                yield from _imports(getattr(node, name, []), inside)
            for handler in getattr(node, "handlers", []):
                yield from _imports(handler.body, inside)


def _package_imports() -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Which packages each package imports: at once, and at all."""
    at_once: dict[str, set[str]] = defaultdict(set)
    at_all: dict[str, set[str]] = defaultdict(set)
    for file in ROOT.rglob("*.py"):
        source = file.relative_to(ROOT).parts[0].removesuffix(".py")
        if source == "__init__":
            continue
        tree = ast.parse(file.read_text(encoding="utf-8"))
        for module, deferred in _imports(tree.body, False):
            head, _, rest = module.partition(".")
            target = rest.partition(".")[0]
            if head != "pyguara" or not target or target == source:
                continue
            at_all[source].add(target)
            if not deferred:
                at_once[source].add(target)
    return at_once, at_all


def _reaches(graph: dict[str, set[str]], start: str) -> set[str]:
    """Every package `start` imports, through others too."""
    seen: set[str] = set()
    left = list(graph.get(start, ()))
    while left:
        package = left.pop()
        if package not in seen:
            seen.add(package)
            left.extend(graph.get(package, ()))
    return seen


def test_no_package_reaches_itself_through_its_imports() -> None:
    at_once, _ = _package_imports()
    assert len(at_once) > 20, "the walk found no packages, so it proves nothing"
    assert [p for p in at_once if p in _reaches(at_once, p)] == []


def test_the_only_mutual_imports_left_are_deferred_and_named() -> None:
    _, at_all = _package_imports()
    mutual = {(a, b) for a in at_all for b in at_all[a] if a in at_all.get(b, ())}
    assert mutual == DEFERRED | {(b, a) for a, b in DEFERRED}
