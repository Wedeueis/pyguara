"""`pyguara run`: finding the game, one launch's settings, and what it read."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from pyguara import assets
from pyguara.application.bootstrap import create_headless_application
from pyguara.cli import main
from pyguara.cli.asset_list import add_to_asset_list, left_out, read_asset_list
from pyguara.cli.entry import entry_point, find_entry_point
from pyguara.cli.pack import bake_pack
from pyguara.config.manager import ConfigManager
from pyguara.scene.base import Scene

TELL = """\
import json, os, sys
from pathlib import Path
Path({out!r}).write_text(json.dumps({{
    "name": __name__, "file": __file__, "argv": sys.argv,
    "env": {{k: v for k, v in os.environ.items() if k.startswith("PYGUARA_")}},
}}))
"""


def _package(folder: Path, name: str, source: str = "") -> Path:
    package = folder / name
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    (package / "__main__.py").write_text(source, encoding="utf-8")
    return package


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in list(os.environ):
        if name.startswith("PYGUARA_"):
            monkeypatch.delenv(name)
    folder = tmp_path / "project"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder


def _run(*arguments: str) -> Result:
    return CliRunner().invoke(main, ["run", *arguments], catch_exceptions=False)


def _told(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class TestTheEntryPoint:
    def test_a_script_is_run_beside_its_modules(self, project: Path) -> None:
        script = project / "game.py"
        script.touch()
        entry = entry_point(script)
        assert (entry.path, entry.root) == (script, project)
        assert (entry.module, entry.name) == (None, "game")

    def test_a_package_is_run_from_the_folder_it_is_in(self, project: Path) -> None:
        package = _package(project, "my_game")
        for named in (package, package / "__main__.py"):
            entry = entry_point(named)
            assert (entry.path, entry.root) == (package / "__main__.py", project)
            assert (entry.module, entry.name) == ("my_game", "my_game")

    def test_a_package_in_a_package_keeps_its_whole_name(self, project: Path) -> None:
        _package(project, "studio")
        inner = _package(project, "studio/game")
        entry = entry_point(inner)
        assert (entry.root, entry.module, entry.name) == (
            project,
            "studio.game",
            "game",
        )

    def test_a_folder_that_is_no_package_is_a_script(self, project: Path) -> None:
        (project / "loose").mkdir()
        script = project / "loose" / "__main__.py"
        script.touch()
        entry = entry_point(project / "loose")
        assert (entry.path, entry.root, entry.module) == (script, script.parent, None)

    def test_what_cannot_be_run_is_refused(self, project: Path) -> None:
        with pytest.raises(ValueError, match="no __main__.py"):
            entry_point(project)
        with pytest.raises(ValueError, match="does not exist"):
            entry_point(project / "gone.py")

    def test_a_project_is_searched_for_the_one_there_is(self, project: Path) -> None:
        with pytest.raises(ValueError, match="no main.py and no package"):
            find_entry_point(project)
        _package(project, "one")
        assert find_entry_point(project).module == "one"
        _package(project, "two")
        with pytest.raises(ValueError, match=r"several.*one, two"):
            find_entry_point(project)
        (project / "main.py").touch()
        assert find_entry_point(project).name == "main"


class TestALaunch:
    def test_it_is_the_program_python_would_start(self, project: Path) -> None:
        out = project / "told.json"
        source = "from .helper import TELLS\n" + TELL.format(out=str(out))
        package = _package(project, "launched_game", source)
        (package / "helper.py").write_text("TELLS = True\n")
        before = dict(os.environ), sys.argv, list(sys.path)

        result = _run("launched_game", "--", "--level", "3")

        assert result.exit_code == 0, result.output
        told = _told(out)
        assert told["name"] == "__main__"
        assert Path(told["file"]) == package / "__main__.py"
        assert told["argv"][1:] == ["--level", "3"]
        assert told["env"] == {}
        assert (dict(os.environ), sys.argv, list(sys.path)) == before

    def test_its_options_are_settings_for_the_launch(self, project: Path) -> None:
        out = project / "told.json"
        (project / "main.py").write_text(TELL.format(out=str(out)))
        result = _run(
            *("--backend", "pygame", "--size", "960x540", "--windowed", "--mute"),
            *("--seed", "7", "--log-level", "debug", "--profile", "--reload"),
            *("--set", "physics.fixed_timestep_hz=30"),
        )
        assert result.exit_code == 0, result.output
        assert _told(out)["env"] == {
            "PYGUARA_DISPLAY_BACKEND": "pygame",
            "PYGUARA_DISPLAY_SCREEN_WIDTH": "960",
            "PYGUARA_DISPLAY_SCREEN_HEIGHT": "540",
            "PYGUARA_DISPLAY_FULLSCREEN": "False",
            "PYGUARA_AUDIO_MUTED": "true",
            "PYGUARA_DEBUG_RNG_SEED": "7",
            "PYGUARA_DEBUG_LOG_LEVEL": "DEBUG",
            "PYGUARA_DEBUG_ENABLE_PROFILER": "true",
            "PYGUARA_DEBUG_HOT_RELOAD": "true",
            "PYGUARA_PHYSICS_FIXED_TIMESTEP_HZ": "30",
        }

    def test_the_engine_understands_every_one(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = (
            "from pyguara.config.manager import ConfigManager\n"
            "m = ConfigManager(file_path='c.json'); m.load(); c = m.config\n"
            "print(c.display.backend.value, c.display.screen_width,"
            " c.display.fullscreen, c.audio.muted, c.debug.rng_seed,"
            " c.debug.log_level.name, c.debug.enable_profiler, c.debug.hot_reload)\n"
        )
        (project / "main.py").write_text(source)
        result = _run(
            *("--backend", "pygame", "--size", "960x540", "--fullscreen", "--mute"),
            *("--seed", "7", "--log-level", "ERROR", "--profile", "--reload"),
        )
        assert "pygame 960 True True 7 ERROR True True" in result.output

    @pytest.mark.parametrize(
        ("arguments", "said"),
        [
            (("--size", "wide"), "1280x720"),
            (("--size", "0x5"), "1280x720"),
            (("--set", "audio.muted"), "section.setting=value"),
            (("--set", "muted=1"), "section.setting=value"),
            (("--set", "audio.loudness=1"), "no setting 'loudness'"),
            (("nowhere.py",), "does not exist"),
            ((), "no main.py"),
        ],
    )
    def test_what_it_cannot_do_it_says(
        self, project: Path, arguments: tuple[str, ...], said: str
    ) -> None:
        result = _run(*arguments)
        assert result.exit_code == 2
        assert said in " ".join(result.output.split())

    def test_a_section_of_the_games_own_is_taken_and_said(self, project: Path) -> None:
        out = project / "told.json"
        (project / "main.py").write_text(TELL.format(out=str(out)))
        result = _run("--set", "balance.drop_rate=0.5")
        assert "'balance' is no section of the engine's" in result.output
        assert _told(out)["env"] == {"PYGUARA_BALANCE_DROP_RATE": "0.5"}

    def test_the_games_own_failure_comes_out(self, project: Path) -> None:
        (project / "main.py").write_text("raise RuntimeError('mine')\n")
        with pytest.raises(RuntimeError, match="mine"):
            _run()
        assert "PYGUARA_AUDIO_MUTED" not in os.environ


def test_hot_reload_is_a_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_headless_application()
    app.container.get(ConfigManager).config.debug.hot_reload = True
    app.begin(Scene("s"))
    try:
        assert app._asset_reload_watcher is not None
        assert app._code_reloader is not None
    finally:
        app.shutdown()


def test_a_built_game_reloads_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_headless_application()
    app.container.get(ConfigManager).config.debug.hot_reload = True
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    app.begin(Scene("s"))
    try:
        assert app._asset_reload_watcher is None
        assert app._code_reloader is None
    finally:
        app.shutdown()


class TestWhatAGameReads:
    @pytest.fixture(autouse=True)
    def _no_packs(self) -> object:
        yield
        assets.stop_recording()
        assets.unmount_all()

    def test_every_way_of_reading_counts_and_looking_does_not(
        self, project: Path
    ) -> None:
        for name in ("a", "b", "c", "d", "e"):
            (project / name).write_text(name)
        assets.record_reads()
        assets.read_bytes(project / "a")
        assets.read_text("b")
        assets.open(project / "c")
        assets.region(project / "d")
        assets.is_file(project / "e")
        assets.stamp(project / "e")
        with pytest.raises(FileNotFoundError):
            assets.read_bytes(project / "gone")
        reads = assets.stop_recording()
        assert reads == {
            str(project / "a"): False,
            str(project / "b"): True,
            str(project / "c"): False,
            str(project / "d"): False,
        }
        assets.read_bytes(project / "e")
        assert assets.stop_recording() == {}

    def test_a_packed_file_counts_where_it_would_be(self, project: Path) -> None:
        (project / "assets").mkdir()
        (project / "assets" / "a.txt").write_text("a")
        bake_pack([project / "assets"], project / "g.pak")
        assets.mount_pack(project / "g.pak", root=project)
        assets.record_reads()
        assets.read_bytes(project / "assets" / "a.txt")
        assert list(assets.stop_recording()) == [str(project / "assets" / "a.txt")]

    def test_runs_add_to_the_list_and_what_is_gone_leaves_it(
        self, project: Path
    ) -> None:
        source = (
            "import sys\nfrom pathlib import Path\nfrom pyguara import assets\n"
            "here = Path(__file__).parent\n"
            "for name in sys.argv[1:]: assets.read_bytes(here / 'assets' / name)\n"
        )
        (project / "main.py").write_text(source)
        (project / "assets").mkdir()
        for name in ("a", "b", "c"):
            (project / "assets" / name).write_text(name)

        first = _run("--record-assets", "assets.txt", "--", "b", "a")
        assert "names 2 assets, 2 of them new" in first.output
        assert "Warning" not in first.output
        (project / "assets" / "a").unlink()
        _run("--record-assets", "assets.txt", "--", "c")

        lines = (project / "assets.txt").read_text().splitlines()
        assert [line for line in lines if not line.startswith("#")] == [
            "assets/b",
            "assets/c",
        ]
        assert read_asset_list(project / "assets.txt") == [
            project / "assets" / "b",
            project / "assets" / "c",
        ]

    def test_a_path_from_the_working_directory_is_warned_of(
        self, project: Path
    ) -> None:
        (project / "main.py").write_text(
            "from pyguara import assets\nassets.read_bytes('hero.png')\n"
        )
        (project / "hero.png").write_text("x")
        result = _run("--record-assets", "assets.txt")
        assert "relative to the working directory (hero.png)" in " ".join(
            result.output.split()
        )

    def test_the_engines_own_files_are_not_the_games(self, project: Path) -> None:
        import pyguara

        own = Path(pyguara.__file__)
        (project / "main.py").write_text(
            f"from pyguara import assets\nassets.read_bytes({str(own)!r})\n"
        )
        assert "names 0 assets" in _run("--record-assets", "assets.txt").output

    def test_what_a_build_leaves_out_is_said_with_why(
        self, project: Path, tmp_path: Path
    ) -> None:
        inside, outside = project / "fonts" / "a.ttf", tmp_path / "b.ttf"
        inside.parent.mkdir()
        for path in (inside, outside):
            path.touch()
        listed = [inside, outside, project / "gone.png", project / "assets" / "ok.png"]
        missing = left_out(listed, project, {"assets/ok.png", "b.ttf"})
        assert len(missing) == 3
        assert missing[0].startswith("../b.ttf: it is outside")
        assert missing[1].startswith("fonts/a.ttf: it is not in the bundle")
        assert missing[2].startswith("gone.png: there is no such file")

    def test_a_list_keeps_its_place_beside_what_it_names(self, project: Path) -> None:
        (project / "a").touch()
        add_to_asset_list(project / "build" / "list.txt", [project / "a"])
        assert (project / "build" / "list.txt").read_text().endswith("\n../a\n")
        assert read_asset_list(project / "build" / "list.txt") == [project / "a"]
