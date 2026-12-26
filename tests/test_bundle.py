"""What a built game can read about its own build, and its splash."""

from __future__ import annotations

import datetime
import sys
from pathlib import Path
from types import ModuleType

import pytest

import pyguara
from pyguara import crash
from pyguara.application.bootstrap import create_headless_application
from pyguara.bundle import BUILD_INFO_FILE, BuildInfo, bundle_folder, close_splash
from pyguara.scene.base import Scene

COMMIT = "3f2a91c0d1e2f3a4b5c6d7e8f9a0b1c2d3e4f5a6"
INFO = BuildInfo(
    name="Game",
    version="1.4.0",
    commit=COMMIT,
    modified=True,
    built=datetime.datetime(2026, 12, 24, 9, 30, tzinfo=datetime.UTC),
    engine="0.9.0",
)


@pytest.fixture
def frozen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    return tmp_path


def test_a_built_game_reads_what_the_build_wrote(frozen: Path) -> None:
    (frozen / BUILD_INFO_FILE).write_text(INFO.to_json(), encoding="utf-8")
    assert pyguara.build_info() == INFO
    assert bundle_folder() == frozen


def test_a_game_run_from_source_has_none(tmp_path: Path) -> None:
    assert pyguara.build_info() is None
    assert bundle_folder() is None


def test_one_frozen_without_pyguara_build_has_none(frozen: Path) -> None:
    assert pyguara.build_info() is None


@pytest.mark.parametrize("text", ["{", "[]", "{}", '{"name": "x", "built": 3}'])
def test_a_record_that_is_not_one_is_an_error(frozen: Path, text: str) -> None:
    (frozen / BUILD_INFO_FILE).write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="not a build's description"):
        pyguara.build_info()


@pytest.mark.parametrize(
    ("version", "commit", "modified", "shown"),
    [
        ("1.4.0", COMMIT, False, "1.4.0 (3f2a91c)"),
        ("1.4.0", COMMIT, True, "1.4.0 (3f2a91c, modified)"),
        ("1.4.0", None, False, "1.4.0"),
        (None, COMMIT, False, "unversioned (3f2a91c)"),
        (None, None, False, "unversioned"),
    ],
)
def test_it_reads_as_a_version(
    version: str | None, commit: str | None, modified: bool, shown: str
) -> None:
    info = BuildInfo("Game", version, commit, modified, INFO.built, "0.9.0")
    assert str(info) == shown


def test_a_crash_report_names_the_build(
    frozen: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (frozen / BUILD_INFO_FILE).write_text(INFO.to_json(), encoding="utf-8")
    monkeypatch.setattr(sys, "excepthook", lambda *_: None)
    reports = tmp_path / "reports"
    crash.install_crash_reporter("Game", directory=reports, dialog=False)
    try:
        error = ValueError("boom")
        sys.excepthook(ValueError, error, None)
    finally:
        crash.uninstall_crash_reporter()
    (report,) = reports.glob("crash-*.txt")
    text = report.read_text(encoding="utf-8")
    assert "build: 1.4.0 (3f2a91c, modified), 2026-12-24 09:30 UTC" in text


class _Splash(ModuleType):
    """Stands in for the module PyInstaller puts in a bundle with a splash."""

    def __init__(self) -> None:
        super().__init__("pyi_splash")
        self.up = True

    def is_alive(self) -> bool:
        return self.up

    def close(self) -> None:
        assert self.up, "closing it twice is an error there"
        self.up = False


def test_the_splash_goes_once_a_frame_is_drawn(
    frozen: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    splash = _Splash()
    monkeypatch.setitem(sys.modules, "pyi_splash", splash)
    seen: list[bool] = []
    app = create_headless_application()

    class Watching(Scene):
        def update(self, dt: float) -> None:
            seen.append(splash.up)
            if len(seen) == 2:
                app.quit()

    app.run(Watching("watching"))
    assert seen == [True, False]
    close_splash()  # already closed


def test_a_bundle_without_a_splash_closes_nothing(frozen: Path) -> None:
    close_splash()


def test_a_splash_does_not_cover_the_crash_dialog(
    frozen: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    splash = _Splash()
    monkeypatch.setitem(sys.modules, "pyi_splash", splash)
    monkeypatch.setattr(sys, "excepthook", lambda *_: None)
    shown: list[bool] = []
    monkeypatch.setattr(crash, "_show_dialog", lambda *_: shown.append(splash.up))
    crash.install_crash_reporter("Game", directory=tmp_path / "r", dialog=True)
    try:
        sys.excepthook(ValueError, ValueError("boom"), None)
    finally:
        crash.uninstall_crash_reporter()
    assert shown == [False]
