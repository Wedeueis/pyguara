"""`pyguara doctor` tells what is missing apart from what stops every game."""

from __future__ import annotations

import importlib.util
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

import pyguara
from pyguara import native
from pyguara.cli import doctor as module_attribute
from pyguara.cli import main

doctor = importlib.import_module("pyguara.cli.doctor")
State = doctor.State


def _find(what: str) -> object:
    return next(f for f in doctor.examine() if f.what == what)


class _Machine:
    """An extension on a machine with, or without, a GPU and a sound card."""

    __version__ = pyguara.__version__

    def __init__(self, gpu: bool = True, output: str = "device: Speakers") -> None:
        self._gpu, self._output = gpu, output
        self.closed = 0

    def NativeGpu(self, width: int, height: int) -> object:
        if not self._gpu:
            raise RuntimeError("no graphics adapter")
        return SimpleNamespace(adapter="Vulkan: Test Card")

    def NativeMixer(self, rate: int, output: str) -> object:
        def close() -> None:
            self.closed += 1

        return SimpleNamespace(output=self._output, close=close)


@pytest.fixture
def machine(monkeypatch: pytest.MonkeyPatch):
    def become(**about: object) -> _Machine:
        made = _Machine(**about)  # type: ignore[arg-type]
        monkeypatch.setattr(native, "native_module", lambda: made)
        status = {"loaded": True, "source": "here", "version": pyguara.__version__}
        monkeypatch.setattr(native, "status", lambda: status)
        monkeypatch.setenv("DISPLAY", ":0")
        return made

    return become


def test_the_command_is_not_lost_behind_its_module() -> None:
    assert module_attribute is doctor
    assert "doctor" in main.commands


def test_a_machine_with_everything_passes(machine) -> None:
    made = machine()
    result = CliRunner().invoke(main, ["doctor"])
    assert result.exit_code == 0, result.output
    assert "Vulkan: Test Card" in result.output
    assert "Speakers" in result.output
    assert "A game can run here." in result.output
    assert made.closed == 1


def test_no_sound_card_stops_nothing(machine) -> None:
    machine(output="silent: no device")
    assert _find("Sound").state is State.MISSING
    assert CliRunner().invoke(main, ["doctor"]).exit_code == 0


def test_no_gpu_fails_and_says_what_to_do(machine) -> None:
    machine(gpu=False)
    result = CliRunner().invoke(main, ["doctor"])
    assert result.exit_code == 1
    assert "no graphics adapter" in result.output
    assert "software_fallback" in result.output
    assert "no game can run here yet: Graphics adapter" in result.output


def test_no_extension_fails_once_with_where_it_looked(monkeypatch) -> None:
    monkeypatch.setattr(native, "native_module", lambda: None)
    monkeypatch.setattr(
        native, "status", lambda: {"loaded": False, "source": None, "version": None}
    )
    result = CliRunner().invoke(main, ["doctor"])
    assert result.exit_code == 1
    assert "Looked for an importable" in result.output


def test_an_extension_of_another_version_fails(monkeypatch) -> None:
    monkeypatch.setattr(
        native,
        "status",
        lambda: {"loaded": True, "source": "somewhere", "version": "0.0.1"},
    )
    found = _find("Native extension")
    assert found.state is State.FAILED
    assert "built for 0.0.1" in found.detail


def test_an_extra_that_is_not_there_names_its_install(machine, monkeypatch) -> None:
    machine()
    find_spec = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, *rest: None if name == "PyInstaller" else find_spec(name, *rest),
    )
    found = _find("PyInstaller")
    assert found.state is State.MISSING
    assert found.remedy == 'pip install "pyguara[build]"'


def test_no_desktop_fails_on_linux(machine, monkeypatch) -> None:
    machine()
    monkeypatch.setattr(doctor.sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert _find("Desktop").state is State.FAILED


def test_the_toolchain_matters_only_in_a_checkout(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(doctor.pyguara, "__file__", str(tmp_path / "a" / "__init__.py"))
    assert doctor._toolchain() == []
