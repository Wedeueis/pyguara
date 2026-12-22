"""Where a named game, a checkout and a frozen build keep their files."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from pyguara.application.paths import AppPaths, app_paths

_GAME = """
import sys
import pyguara
from pyguara.config.types import GameConfig, RenderingBackend
from pyguara.persistence import PersistenceManager
from pyguara.scene.base import Scene

if "frozen" in sys.argv:
    sys.frozen = True
    sys.executable = "/opt/games/Tatu Bola"

class Game(Scene):
    def on_enter(self):
        manager = self.container.get(PersistenceManager)
        print("saved", manager.save_data("slot", {"gold": 1}))
        if "crash" in sys.argv:
            raise RuntimeError("the floor is missing")
    def update(self, dt):
        self.application.quit()

def configure(config: GameConfig):
    config.display.backend = RenderingBackend.PYGAME

name = "Guara Run" if "named" in sys.argv else None
pyguara.run(Game, configure=configure, app_name=name)
"""


def _run(folder: Path, home: Path, *flags: str) -> subprocess.CompletedProcess[str]:
    script = home / "game.py"
    script.write_text(_GAME)
    return subprocess.run(  # noqa: S603 - our own interpreter and script
        [sys.executable, str(script), *flags],
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env={
            **os.environ,
            "HOME": str(home),
            "XDG_DATA_HOME": str(home / "data"),
            "SDL_VIDEODRIVER": "dummy",
            "SDL_AUDIODRIVER": "dummy",
        },
    )


@pytest.fixture
def folders(tmp_path: Path) -> tuple[Path, Path]:
    work, home = tmp_path / "work", tmp_path / "home"
    work.mkdir()
    home.mkdir()
    return work, home


def _files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


linux_only = pytest.mark.skipif(sys.platform != "linux", reason="reads XDG_DATA_HOME")


def test_an_unnamed_game_in_a_checkout_uses_the_working_directory(
    folders: tuple[Path, Path],
) -> None:
    work, home = folders
    done = _run(work, home)

    assert "saved True" in done.stdout, done.stderr
    assert _files(work) == {
        "config/game_config.json",
        "logs/engine.log",
        "saves/slot.save",
    }


@linux_only
@pytest.mark.parametrize(
    ("flag", "name"), [("named", "Guara Run"), ("frozen", "Tatu Bola")]
)
def test_a_shipped_game_writes_only_to_the_players_folder(
    folders: tuple[Path, Path], flag: str, name: str
) -> None:
    work, home = folders
    done = _run(work, home, flag)

    assert "saved True" in done.stdout, done.stderr
    assert _files(work) == set()
    assert _files(home / "data" / name) == {
        "config/game_config.json",
        "logs/engine.log",
        "saves/slot.save",
    }


@linux_only
def test_a_named_game_that_crashes_leaves_a_report(folders: tuple[Path, Path]) -> None:
    work, home = folders
    done = _run(work, home, "named", "crash")

    assert done.returncode != 0
    (report,) = (home / "data" / "Guara Run" / "crashes").iterdir()
    assert "the floor is missing" in report.read_text()


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0, reason="needs a folder to be refused"
)
def test_a_game_in_a_read_only_folder_still_starts(folders: tuple[Path, Path]) -> None:
    work, home = folders
    work.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        done = _run(work, home)
    finally:
        work.chmod(stat.S_IRWXU)

    assert done.returncode == 0, done.stderr
    assert "saved False" in done.stdout
    assert "Not logging to a file" in done.stdout


@pytest.mark.parametrize("name", ["", "..", "a/b", "a\\b"])
def test_a_name_that_is_not_a_folders_name_is_refused(name: str) -> None:
    with pytest.raises(ValueError, match="app_name"):
        app_paths(name)


def test_the_paths_are_the_containers(tmp_path: Path) -> None:
    from pyguara.application.bootstrap import create_headless_application

    app = create_headless_application()
    assert app.container.get(AppPaths) == AppPaths("", Path())
    app.shutdown()
