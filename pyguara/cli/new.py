"""`pyguara new`: a project that runs.

Writes a package with one scene to move around in, an entry point built on `pyguara.run()`,
a `pyproject.toml`, an assets folder and the agent instruction files.
"""

from __future__ import annotations

import keyword
import re
import sys
from pathlib import Path
from typing import Any

import click

import pyguara
from pyguara.cli._pillow import pillow_image
from pyguara.cli.studio import instructions_command

_PYPROJECT = """\
[project]
name = "{distribution}"
version = "0.1.0"
description = "A game built on the PyGuara engine."
requires-python = ">=3.12"
dependencies = ["pyguara>={engine_version}"]

[project.scripts]
{distribution} = "{package}.__main__:main"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["{package}"]
"""

_INIT = '''\
"""{title}, a game built on the PyGuara engine."""
'''

_MAIN = '''\
"""The entry point: `python -m {package}`."""

import pyguara

from {package}.scenes import MainScene


def configure(config: pyguara.GameConfig) -> None:
    """Name the window and size it, before it is created."""
    config.display.title = "{title}"
    config.display.screen_width = 1280
    config.display.screen_height = 720


def main() -> None:
    """Run the game until its window closes."""
    # The name decides the folder that settings, saves, logs and crash reports
    # go to, so keep it once players have saves.
    pyguara.run(MainScene, configure=configure, app_name="{title}")


if __name__ == "__main__":
    main()
'''

_SCENES = '''\
"""The game's scenes."""

from pathlib import Path

from pyguara import (
    ActionType,
    Collider,
    InputDevice,
    RigidBody,
    Scene,
    Sprite,
    Transform,
    Vector2,
    keys,
)

ASSETS = Path(__file__).resolve().parent.parent / "assets"

SPEED = 260.0
MOVES = {{
    "left": (keys.A, keys.LEFT),
    "right": (keys.D, keys.RIGHT),
    "up": (keys.W, keys.UP),
    "down": (keys.S, keys.DOWN),
}}


class MainScene(Scene):
    """A hero to move with WASD or the arrow keys, and a crate to push."""

    def on_enter(self) -> None:
        """Bind the keys and create what is in the scene."""
        # Seen from above, so nothing falls.
        self.use_physics(gravity=Vector2(0, 0))
        for action, codes in MOVES.items():
            self.input_manager.register_action(action, ActionType.HOLD)
            for code in codes:
                self.input_manager.bind_input(InputDevice.KEYBOARD, code, action)

        self._create("hero", Vector2(520, 360), damping=0.0)
        self._create("crate", Vector2(720, 360), damping=6.0)

    def _create(self, name: str, position: Vector2, damping: float) -> None:
        """Create a body that looks like the picture of the same name."""
        entity = self.entity_manager.create_entity(name)
        entity.add_component(Transform(position=position))
        entity.add_component(Sprite(texture=self.load(str(ASSETS / f"{{name}}.png"))))
        entity.add_component(RigidBody(linear_damping=damping, fixed_rotation=True))
        entity.add_component(Collider(dimensions=[48, 48]))

    def fixed_update(self, fixed_dt: float) -> None:
        """Move the hero the way the keys point."""
        hero = self.entity_manager.get_entity("hero")
        if hero is not None:
            body = hero.get_component(RigidBody)
            body.velocity = SPEED * self.input_manager.get_vector(*MOVES)
'''

_README = """\
# {title}

A game built on the [PyGuara](https://pypi.org/project/pyguara/) engine.

```bash
python -m {package}
```

- `{package}/__main__.py` is the entry point: the window's title and size,
  and the first scene.
- `{package}/scenes.py` holds the scenes. Move with WASD or the arrow keys.
- `assets/` is for textures, sounds, fonts and data.
- `AGENTS.md` tells a coding agent how the engine is used. Regenerate it
  with `pyguara studio instructions` after the project changes.
"""

_GITIGNORE = """\
__pycache__/
*.py[cod]
.venv/
dist/
build/
logs/
saves/
"""

_PICTURES = {"hero": (240, 180, 60), "crate": (150, 104, 70)}

_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")


def package_name(name: str) -> str:
    """Turn a project name into the name of its Python package.

    Args:
        name: The project name as typed.

    Returns:
        The name in lower case with hyphens as underscores.

    Raises:
        click.BadParameter: If the result could not be imported, or would
            shadow the engine or a standard library module.
    """
    if not _NAME.fullmatch(name):
        raise click.BadParameter(
            f"{name!r} is not a usable project name. Start with a letter and "
            "use only letters, digits, hyphens and underscores."
        )
    package = name.lower().replace("-", "_")
    if keyword.iskeyword(package):
        raise click.BadParameter(f"{package!r} is a Python keyword.")
    if package == "pyguara" or package in sys.stdlib_module_names:
        raise click.BadParameter(
            f"A package named {package!r} would shadow the module of the same "
            "name, and nothing that imports it would work."
        )
    return package


def scaffold(directory: Path, name: str) -> list[Path]:
    """Write a new project's files into `directory`.

    Args:
        directory: Where the project goes. Created if missing.
        name: The project name; see `package_name`.

    Returns:
        The files written, in the order they were written.

    Raises:
        click.BadParameter: If `name` is not usable.
        click.ClickException: If `directory` exists and is not empty.
    """
    package = package_name(name)
    if directory.exists() and any(directory.iterdir()):
        raise click.ClickException(
            f"{directory} exists and is not empty. Choose another name, or "
            "remove it first."
        )

    values = {
        "package": package,
        "distribution": package.replace("_", "-"),
        "title": name.replace("-", " ").replace("_", " ").title(),
        "engine_version": pyguara.__version__,
    }
    files = {
        "pyproject.toml": _PYPROJECT,
        "README.md": _README,
        ".gitignore": _GITIGNORE,
        f"{package}/__init__.py": _INIT,
        f"{package}/__main__.py": _MAIN,
        f"{package}/scenes.py": _SCENES,
    }

    written: list[Path] = []
    for relative, template in files.items():
        path = directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(template.format(**values), encoding="utf-8")
        written.append(path)
    for picture, color in _PICTURES.items():
        path = directory / "assets" / f"{picture}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        _picture(color).save(path)
        written.append(path)
    return written


def _picture(color: tuple[int, int, int]) -> Any:
    """Draw a square of a colour, with a darker rim, to start from."""
    image = pillow_image().new("RGB", (48, 48), color)
    from PIL import ImageDraw

    rim = tuple(channel * 5 // 8 for channel in color)
    ImageDraw.Draw(image).rectangle((0, 0, 47, 47), outline=rim, width=4)
    return image


@click.command("new")
@click.argument("name")
@click.option(
    "--directory",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="Where to create the project. Defaults to ./NAME.",
)
@click.option(
    "--no-instructions",
    is_flag=True,
    help="Skip AGENTS.md and the per-tool files that import it.",
)
@click.pass_context
def new(
    context: click.Context, name: str, directory: Path | None, no_instructions: bool
) -> None:
    """Create a project that runs: one scene, an entry point, an assets folder.

    Args:
        context: The Click context, used to run `studio instructions`.
        name: The project name. Its package is the name in lower case with
            hyphens as underscores.
        directory: Where to create it. Defaults to a folder named `name`.
        no_instructions: Skip the agent instruction files.
    """
    target = (directory if directory is not None else Path(name)).resolve()
    package = package_name(name)

    for path in scaffold(target, name):
        click.echo(f"wrote {path.relative_to(target)}")

    if not no_instructions:
        context.invoke(
            instructions_command,
            project=target,
            check=False,
            dry_run=False,
            no_shims=False,
            summary=None,
        )

    click.echo(f"\nCreated {name} in {target}. Run it with:")
    click.echo(f"\n    cd {target}\n    python -m {package}")
