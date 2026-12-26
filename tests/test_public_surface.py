"""What a newcomer types first works: the exports, the README, `make run`."""

from __future__ import annotations

import ast
import importlib
import pkgutil
import re
import subprocess
import sys
from pathlib import Path

import pytest

import pyguara
from pyguara.native import native_module

ROOT = Path(__file__).resolve().parent.parent
RUN_THREE_FRAMES = """
import os
os.environ["PYGUARA_WINDOW"] = "offscreen"
import pyguara
from pyguara.application.bootstrap import create_headless_application

def run(scene, **_):
    app = create_headless_application()
    app.begin(scene())
    for _ in range(3):
        app.step()
    app.shutdown()
    print("ran")

pyguara.run = run
"""


@pytest.mark.parametrize("name", pyguara.__all__)
def test_every_export_exists(name: str) -> None:
    assert getattr(pyguara, name) is not None


def _packages() -> list[str]:
    found = pkgutil.walk_packages(pyguara.__path__, "pyguara.")
    # The command line needs an extra that a game does not.
    return [m.name for m in found if m.ispkg and "moderngl" not in m.name]


@pytest.mark.parametrize("name", _packages())
def test_every_package_says_what_it_exports(name: str) -> None:
    package = importlib.import_module(name)

    exported = package.__all__

    assert len(set(exported)) == len(exported)
    assert [n for n in exported if not hasattr(package, n)] == []


def test_no_package_imports_what_another_keeps_private() -> None:
    found = []
    for path in sorted((ROOT / "pyguara").rglob("*.py")):
        own = path.relative_to(ROOT).parts[1]
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ImportFrom) or not node.module:
                continue
            package, *inside = node.module.split(".")
            if package != "pyguara" or not inside or inside[0] == own:
                continue
            found += [
                f"{path.name}: {node.module}.{alias.name}"
                for alias in node.names
                if alias.name.startswith("_")
            ]
    assert found == []


def test_importing_the_package_loads_no_engine() -> None:
    code = (
        "import pyguara, sys; print('pyguara.scene.base' in sys.modules);"
        "pyguara.Scene; print('pyguara.scene.base' in sys.modules)"
    )
    shown = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert shown.stdout.split() == ["False", "True"]


def test_a_name_it_does_not_export_is_an_attribute_error() -> None:
    with pytest.raises(AttributeError, match="Sprit"):
        pyguara.Sprit  # noqa: B018


def _readme_example() -> str:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    (example,) = re.findall(r"## A first scene\n.*?```python\n(.*?)```", text, re.S)
    return example


def test_the_readme_example_runs(tmp_path: Path) -> None:
    script = tmp_path / "first.py"
    script.write_text(RUN_THREE_FRAMES + _readme_example(), encoding="utf-8")
    shown = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        check=False,
    )
    assert "ran" in shown.stdout, shown.stderr


def test_make_run_names_modules_that_exist() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    for module in re.findall(r"python -m ([\w.$()]+)", makefile):
        path = module.replace("$(DEMO)", "guara_falcao").replace(".", "/")
        if path.startswith("examples"):
            assert (ROOT / f"{path}.py").exists(), module
            break
    else:
        pytest.fail("no target runs a demo")


def test_the_stub_is_what_the_rust_source_says() -> None:
    shown = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "native_stubs.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert shown.returncode == 0, shown.stdout + shown.stderr


def test_the_stub_names_everything_the_extension_has() -> None:
    module = native_module()
    if module is None:
        pytest.skip("the extension is not built")
    source = (ROOT / "pyguara" / "pyguara_core_rs.pyi").read_text(encoding="utf-8")
    declared: dict[str, set[str]] = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.ClassDef):
            declared[node.name] = {
                item.name if isinstance(item, ast.FunctionDef) else item.target.id  # type: ignore[union-attr]
                for item in node.body
                if isinstance(item, ast.FunctionDef | ast.AnnAssign)
            }
        elif isinstance(node, ast.FunctionDef):
            declared[node.name] = set()
        elif isinstance(node, ast.AnnAssign):
            declared[node.target.id] = set()  # type: ignore[union-attr]

    declared.pop("__version__")
    exposed = {name: item for name, item in vars(module).items() if name[0] != "_"}
    assert set(exposed) - {"Vector2"} == set(declared)
    for name, item in exposed.items():
        if isinstance(item, type) and name != "Vector2":
            members = {member for member in vars(item) if member[0] != "_"}
            assert members == {m for m in declared[name] if m[0] != "_"}, name
