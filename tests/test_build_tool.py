"""Tests for the standalone game compiler tool."""

import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
from click.testing import CliRunner
from PIL import Image

import pyguara
from pyguara import native
from pyguara.cli.build import (
    _build_pyinstaller_args,
    _describe_build,
    _icon_for_host,
    _path_separator,
    build,
    find_assets_folder,
)


def test_path_separator():
    """Assert path separator returns correct separator for the active OS."""
    sep = _path_separator()
    if sys.platform == "win32":
        assert sep == ";"
    else:
        assert sep == ":"


def test_find_assets_folder(tmp_path):
    """Test auto-detection of asset folder candidates."""
    # Create temp project structure
    project_file = tmp_path / "main.py"
    project_file.touch()

    # Case 1: No asset directory exists
    assert find_assets_folder(project_file) is None

    # Case 2: One of the candidates exists
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    found = find_assets_folder(project_file)
    assert found == assets_dir

    # Cleanup and check another candidate
    assets_dir.rmdir()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    found = find_assets_folder(project_file)
    assert found == data_dir


def test_build_pyinstaller_args(tmp_path):
    """Verify PyInstaller CLI argument builder."""
    entry_point = tmp_path / "main.py"
    output_dir = tmp_path / "dist"
    icon_path = tmp_path / "icon.png"
    icon_path.touch()

    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()

    # 1. Test basic arguments
    args = _build_pyinstaller_args(
        entry_point=entry_point,
        output_dir=output_dir,
        name="TestGame",
        onefile=True,
        windowed=True,
        icon=icon_path,
        assets_dirs=[assets_dir],
        extra_data=["extra_src:extra_dst"],
        hidden_imports=["some_hidden"],
        clean=True,
        debug=True,
    )

    # Launched through the running interpreter, not a bare `pyinstaller` script.
    assert args[:3] == [sys.executable, "-m", "PyInstaller"]
    assert str(entry_point) in args
    assert "--onefile" in args
    assert "--windowed" in args
    assert "--clean" in args
    assert "--debug=all" in args
    assert "--noconfirm" in args

    # Check paths and names
    assert "--name" in args
    assert "TestGame" in args
    assert "--distpath" in args
    assert str(output_dir) in args

    # Check assets mapping
    sep = _path_separator()
    expected_data = f"{assets_dir}{sep}assets"
    assert any(expected_data in arg for arg in args)

    # Check extra data and hidden imports
    assert any("extra_src:extra_dst" in arg for arg in args)
    assert any("some_hidden" in arg for arg in args)

    # And the native extension, which is the one hidden import that is
    # invisible to PyInstaller *and* silent when missing: a game frozen
    # without it runs the pure-Python stores and is only slower.
    assert native.MODULE_NAME in args


class TestTheHostIcon:
    """PyInstaller converts nothing, and cannot cross-compile.

    So the icon must already be in the host's format, and the host cases
    worth testing are the two this suite never runs on -- `platform=` is
    there for exactly that. Windows *fails the build* on a `.png`, which
    is the one that would otherwise be found by a Windows contributor
    rather than by CI.
    """

    @pytest.fixture
    def logo(self, tmp_path):
        path = tmp_path / "logo.png"
        Image.new("RGBA", (512, 512), (10, 120, 200, 255)).save(path)
        return path

    @pytest.mark.parametrize(
        ("platform", "suffix"),
        [("win32", ".ico"), ("darwin", ".icns"), ("linux", ".png")],
    )
    def test_a_png_becomes_what_the_host_needs(self, logo, tmp_path, platform, suffix):
        converted = _icon_for_host(logo, tmp_path / "work", platform=platform)

        assert converted.suffix == suffix
        assert converted.is_file()

    def test_an_icon_already_in_the_right_format_is_untouched(self, logo, tmp_path):
        """No copy, no conversion, and no work directory created."""
        workdir = tmp_path / "work"

        assert _icon_for_host(logo, workdir, platform="linux") == logo
        assert not workdir.exists()

    def test_the_converted_icon_lands_in_the_work_directory(self, logo, tmp_path):
        """Build scratch, not the shipped bundle."""
        workdir = tmp_path / "work"

        converted = _icon_for_host(logo, workdir, platform="win32")

        assert converted.parent == workdir


def test_the_macos_bundle_identifier_is_passed_through(tmp_path):
    """Not host-gated on purpose: PyInstaller ignores it off macOS.

    Gating it would mean a spec file generated on Linux differed from the
    one generated on macOS for the same command, which is a difference
    nobody would look for.
    """
    args = _build_pyinstaller_args(
        entry_point=tmp_path / "main.py",
        output_dir=tmp_path / "dist",
        name=None,
        onefile=False,
        windowed=True,
        icon=None,
        assets_dirs=[],
        extra_data=[],
        hidden_imports=[],
        clean=False,
        debug=False,
        bundle_id="com.studio.mygame",
    )

    assert "--osx-bundle-identifier" in args
    assert "com.studio.mygame" in args


def test_cli_build_dry_run(tmp_path):
    """Test Click build command CLI wrapper using CliRunner in dry-run mode."""
    entry_point = tmp_path / "game_main.py"
    entry_point.touch()

    runner = CliRunner()
    result = runner.invoke(
        build,
        [
            str(entry_point),
            "--output",
            str(tmp_path / "dist"),
            "--name",
            "CLI_Test_Game",
            "--onefile",
            "--dry-run",
        ],
    )

    assert result.exit_code == 0
    assert "Dry run - would execute:" in result.output
    assert "-m PyInstaller" in result.output
    assert "CLI_Test_Game" in result.output
    assert "--onefile" in result.output


def test_build_pyinstaller_args_onedir(tmp_path):
    """onedir mode should pass --onedir and never --onefile."""
    args = _build_pyinstaller_args(
        entry_point=tmp_path / "main.py",
        output_dir=tmp_path / "dist",
        name=None,
        onefile=False,
        windowed=True,
        icon=None,
        assets_dirs=[],
        extra_data=[],
        hidden_imports=[],
        clean=False,
        debug=False,
    )
    assert "--onedir" in args
    assert "--onefile" not in args


def test_cli_build_reports_missing_pyinstaller(tmp_path, monkeypatch):
    """A real (non-dry-run) build with PyInstaller absent exits 1 with a hint."""
    monkeypatch.setattr("pyguara.cli.build._check_pyinstaller", lambda: False)

    entry_point = tmp_path / "game_main.py"
    entry_point.touch()

    result = CliRunner().invoke(build, [str(entry_point)])

    assert result.exit_code == 1
    assert "not installed" in result.output


def test_cli_build_dry_run_auto_detects_assets(tmp_path):
    """Without -a, an adjacent assets/ folder is auto-added as --add-data."""
    entry_point = tmp_path / "main.py"
    entry_point.touch()
    (tmp_path / "assets").mkdir()

    result = CliRunner().invoke(build, [str(entry_point), "--dry-run"])

    assert result.exit_code == 0
    assert "Auto-detected assets folder" in result.output
    assert "--add-data" in result.output
    assert str((tmp_path / "assets").resolve()) in result.output


def _default_args(tmp_path, **overrides):
    kwargs = dict(
        entry_point=tmp_path / "main.py",
        output_dir=tmp_path / "dist",
        name=None,
        onefile=False,
        windowed=True,
        icon=None,
        assets_dirs=[],
        extra_data=[],
        hidden_imports=[],
        clean=False,
        debug=False,
    )
    kwargs.update(overrides)
    return _build_pyinstaller_args(**kwargs)


def test_studio_is_excluded_by_default(tmp_path):
    """A shipped game does not carry the editor."""
    args = _default_args(tmp_path)
    i = args.index("--exclude-module")
    assert args[i + 1] == "pyguara.studio"


def test_studio_is_kept_when_asked(tmp_path):
    """A build that wants the editor in it can keep it."""
    args = _default_args(tmp_path, include_studio=True)
    assert "pyguara.studio" not in args


def _dry(*arguments: object) -> list[str]:
    """The PyInstaller command of a dry run, one argument an item."""
    result = CliRunner().invoke(build, [*map(str, arguments), "--dry-run"])
    assert result.exit_code == 0, result.output
    return result.output.splitlines()[-1].split(" ")


def _package(root: Path) -> Path:
    package = root / "my_game"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "__main__.py").touch()
    return package


def test_a_package_is_named_and_found_as_one(tmp_path):
    """What `pyguara new` makes: assets beside the package, not in it."""
    package = _package(tmp_path)
    for folder in ("assets", "locales"):
        (tmp_path / folder).mkdir()
    out = tmp_path / "dist"
    for target in (package, package / "__main__.py"):
        args = _dry(target, "-o", out)
        assert args[args.index("--name") + 1] == "my_game"
        assert args[args.index("--paths") + 1] == str(tmp_path)
        assert args[3] == str(out / ".pyguara-build" / "launcher.py")
        assert "my_game.__main__" in args
        sep = _path_separator()
        assert f"{tmp_path / 'assets'}{sep}assets" in args
        assert f"{tmp_path / 'locales'}{sep}locales" in args


def test_a_folder_in_the_project_keeps_its_place(tmp_path):
    """So a path the code builds from its own is right in the bundle too."""
    script = tmp_path / "game" / "main.py"
    script.parent.mkdir()
    script.touch()
    inside, outside = script.parent / "data" / "levels", tmp_path / "art"
    for folder in (inside, outside):
        folder.mkdir(parents=True)
    args = _dry(script, "-a", inside, "-a", outside)
    sep = _path_separator()
    assert f"{inside}{sep}data/levels" in args
    assert f"{outside}{sep}art" in args


class TestWhatTheBuildRecords:
    @pytest.fixture(autouse=True)
    def _no_repository_above(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
        monkeypatch.delenv("SOURCE_DATE_EPOCH", raising=False)

    def test_the_commit_and_whether_it_was_changed(self, tmp_path):
        def git(*arguments: str) -> str:
            identity = ("-c", "user.name=t", "-c", "user.email=t@example.com")
            done = subprocess.run(
                ["git", "-C", str(tmp_path), *identity, *arguments],
                check=True,
                capture_output=True,
                text=True,
            )
            return done.stdout.strip()

        git("init", "-q")
        (tmp_path / "main.py").write_text("1\n")
        git("add", "-A")
        git("commit", "-qm", "one")
        head = git("rev-parse", "HEAD")

        (tmp_path / "dist").mkdir()
        (tmp_path / "dist" / "untracked").touch()
        clean = _describe_build("Game", "1.2.0", tmp_path)
        assert (clean.commit, clean.modified) == (head, False)
        (tmp_path / "main.py").write_text("2\n")
        assert _describe_build("Game", "1.2.0", tmp_path).modified

    def test_outside_a_repository_there_is_no_commit(self, tmp_path):
        info = _describe_build("Game", None, tmp_path)
        assert (info.version, info.commit, info.modified) == (None, None, False)
        assert info.engine == pyguara.__version__

    def test_the_time_can_be_fixed(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SOURCE_DATE_EPOCH", "1766568600")
        built = _describe_build("Game", None, tmp_path).built
        assert built.isoformat() == "2025-12-24T09:30:00+00:00"


class TestTheAssetCheck:
    @pytest.fixture
    def game(self, tmp_path):
        for name in ("main.py", "assets/a.png", "assets/.keep", "fonts/f.ttf"):
            path = tmp_path / name
            path.parent.mkdir(exist_ok=True)
            path.touch()
        return tmp_path

    def _check(self, game: Path, *names: str, options: tuple[str, ...] = ()):
        listed = game / "assets.txt"
        listed.write_text("# the list\n" + "".join(f"{name}\n" for name in names))
        arguments = [str(game / "main.py"), "--check-assets", str(listed), "--dry-run"]
        return CliRunner().invoke(build, [*arguments, *options])

    def test_a_build_with_all_of_them_goes_ahead(self, game):
        result = self._check(game, "assets/a.png")
        assert result.exit_code == 0, result.output
        assert "All 1 assets" in result.output

    def test_one_without_stops_before_it_starts(self, game):
        result = self._check(game, "assets/a.png", "fonts/f.ttf")
        assert result.exit_code == 1
        assert "1 of the 2 assets" in result.output
        assert "fonts/f.ttf: it is not in the bundle" in result.output
        assert "PyInstaller" not in result.output

    def test_a_folder_or_a_file_given_by_hand_counts(self, game):
        sep = _path_separator()
        both = ("-a", str(game / "assets"), "-a", str(game / "fonts"))
        assert self._check(game, "fonts/f.ttf", options=both).exit_code == 0
        for source in ("fonts", "fonts/f.ttf", "fonts/*.ttf"):
            data = ("--add-data", f"{game / source}{sep}fonts")
            result = self._check(game, "fonts/f.ttf", options=data)
            assert result.exit_code == 0, result.output
        astray = ("--add-data", f"{game / 'fonts'}{sep}elsewhere")
        assert self._check(game, "fonts/f.ttf", options=astray).exit_code == 1

    def test_a_pack_leaves_hidden_files_out(self, game):
        assert self._check(game, "assets/.keep").exit_code == 0
        assert self._check(game, "assets/.keep", options=("--pack",)).exit_code == 1

    def test_the_spelling_counts(self, game):
        assert self._check(game, "assets/A.png").exit_code == 1


class TestTheSplash:
    def test_it_is_handed_on_with_what_closes_it(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sys, "platform", "linux")
        (tmp_path / "main.py").touch()
        picture = tmp_path / "s.png"
        picture.touch()
        args = _dry(tmp_path / "main.py", "--splash", picture)
        assert args[args.index("--splash") + 1] == str(picture)
        assert "pyi_splash" in args

    def test_macos_has_none(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sys, "platform", "darwin")
        (tmp_path / "main.py").touch()
        picture = tmp_path / "s.png"
        picture.touch()
        assert "--splash" not in _dry(tmp_path / "main.py", "--splash", picture)

    @pytest.mark.parametrize("tk", [None, ModuleType("_tkinter")])
    def test_a_python_without_tk_is_told_before_the_build(
        self, tmp_path, monkeypatch, tk
    ):
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr("pyguara.cli.build._check_pyinstaller", lambda: True)
        monkeypatch.setitem(sys.modules, "_tkinter", tk)
        (tmp_path / "main.py").touch()
        picture = tmp_path / "s.png"
        picture.touch()
        arguments = [str(tmp_path / "main.py"), "--splash", str(picture)]
        result = CliRunner().invoke(build, [*arguments, "-o", str(tmp_path / "out")])
        assert result.exit_code == 1
        assert "--splash needs Tk" in result.output
        assert not (tmp_path / "out").exists()


GAME = """\
from pathlib import Path

import pyguara
from pyguara import assets
from pyguara.application.bootstrap import create_headless_application

from .where import ASSETS

create_headless_application().shutdown()
print("asset:", assets.read_text(ASSETS / "level.txt"))
print("own:", Path(__file__).parent.name, __name__)
print("build:", pyguara.build_info(), "engine", pyguara.__version__)
"""


@pytest.mark.slow
def test_a_built_package_runs_from_anywhere(tmp_path):
    """The one test that builds a program, and starts it."""
    pytest.importorskip("PyInstaller")
    project, elsewhere = tmp_path / "project", tmp_path / "elsewhere"
    for folder in (project, elsewhere):
        folder.mkdir()
    package = _package(project)
    (package / "__main__.py").write_text(GAME)
    (package / "where.py").write_text(
        "from pathlib import Path\n"
        "ASSETS = Path(__file__).resolve().parent.parent / 'assets'\n"
    )
    (project / "assets").mkdir()
    (project / "assets" / "level.txt").write_text("one")
    (project / "pyproject.toml").write_text('[project]\nversion = "1.2.0"\n')

    out = tmp_path / "out"
    command = [sys.executable, "-m", "pyguara.cli", "build", "my_game", "--console"]
    environment = os.environ | {"GIT_CEILING_DIRECTORIES": str(tmp_path)}
    built = subprocess.run(
        [*command, "--pack", "-o", str(out)],
        cwd=project,
        env=environment,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stdout[-2000:] + built.stderr[-2000:]

    program = (
        out / "my_game" / ("my_game.exe" if sys.platform == "win32" else "my_game")
    )
    ran = subprocess.run([str(program)], cwd=elsewhere, capture_output=True, text=True)
    assert ran.returncode == 0, ran.stdout[-2000:] + ran.stderr[-2000:]
    assert "asset: one" in ran.stdout
    assert "own: my_game __main__" in ran.stdout
    assert f"build: 1.2.0 engine {pyguara.__version__}" in ran.stdout
