"""`pyguara doctor`: whether this machine can run, build and develop a game."""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import click

import pyguara
from pyguara import native

__all__ = ["Finding", "State", "doctor", "examine"]


class State(Enum):
    """How a check came out."""

    OK = "ok"
    MISSING = "--"
    """Not here, and only some games or commands want it."""
    FAILED = "!!"
    """Not here, and no game runs without it."""


@dataclass(frozen=True)
class Finding:
    """What one check found.

    Attributes:
        what: The thing looked for.
        state: How it came out.
        detail: What was found, or what goes without it.
        remedy: What to do about it, or None.
    """

    what: str
    state: State
    detail: str
    remedy: str | None = None


_EXTRAS = (
    # (what, the module that shows it is there, the extra, what wants it)
    ("Software renderer", "pygame", "pygame", "display.backend = pygame"),
    ("PyInstaller", "PyInstaller", "build", "pyguara build"),
    ("MCP server", "mcp", "studio", "pyguara studio mcp"),
    ("Studio editor", "imgui_bundle", "dev", "the editor's window"),
)


def _python() -> Finding:
    return Finding(
        "Python", State.OK, f"{platform.python_version()} on {platform.platform()}"
    )


def _engine() -> Finding:
    folder = Path(pyguara.__file__).parent
    return Finding("PyGuara", State.OK, f"{pyguara.__version__} in {folder}")


def _extension() -> Finding:
    status = native.status()
    what = "Native extension"
    if not status["loaded"]:
        try:
            native.require_extension("Every game")
        except RuntimeError as error:
            return Finding(
                what,
                State.FAILED,
                str(error),
                "Install pyguara again, or build it with `make native` in a checkout.",
            )
    if status["version"] != pyguara.__version__:
        return Finding(
            what,
            State.FAILED,
            f"built for {status['version']}, and this is {pyguara.__version__}",
            "Install pyguara again, or build it with `make native` in a checkout.",
        )
    return Finding(what, State.OK, str(status["source"]))


def _gpu() -> Finding:
    what = "Graphics adapter"
    extension = native.native_module()
    if extension is None:
        return Finding(what, State.FAILED, "not looked for without the extension")
    try:
        adapter = extension.NativeGpu(8, 8).adapter
    except RuntimeError as error:
        return Finding(
            what,
            State.FAILED,
            str(error),
            "Install or update the graphics driver. A game can also turn on "
            "display.software_fallback, or be run with --backend pygame.",
        )
    return Finding(what, State.OK, adapter)


def _screen() -> Finding | None:
    """Whether there is a desktop to open a window on, where that can be told."""
    if not sys.platform.startswith("linux"):
        return None
    for variable in ("WAYLAND_DISPLAY", "DISPLAY"):
        if os.environ.get(variable):
            return Finding("Desktop", State.OK, f"{variable}={os.environ[variable]}")
    return Finding(
        "Desktop",
        State.FAILED,
        "neither WAYLAND_DISPLAY nor DISPLAY is set, so no window can open",
        "Run it in a desktop session.",
    )


def _sound() -> Finding:
    what = "Sound"
    extension = native.native_module()
    if extension is None:
        return Finding(what, State.FAILED, "not looked for without the extension")
    mixer = extension.NativeMixer(48_000, "device")
    try:
        output = str(mixer.output)
    finally:
        mixer.close()
    kind, _, detail = output.partition(": ")
    if kind == "device":
        return Finding(what, State.OK, detail)
    return Finding(what, State.MISSING, f"games run silent: {detail}")


def _extra(what: str, module: str, extra: str, wanted_by: str) -> Finding:
    if importlib.util.find_spec(module) is not None:
        return Finding(what, State.OK, f"for {wanted_by}")
    return Finding(
        what,
        State.MISSING,
        f"for {wanted_by}",
        f'pip install "pyguara[{extra}]"',
    )


def _toolchain() -> list[Finding]:
    """What building the extension takes. Only a checkout of the engine does."""
    if not (Path(pyguara.__file__).parents[1] / "Cargo.toml").is_file():
        return []
    cargo = shutil.which("cargo")
    findings = [
        Finding("Rust", State.OK, _first_line([cargo, "--version"]) or cargo)
        if cargo
        else Finding(
            "Rust", State.MISSING, "for `make native`", "Install it from rustup.rs."
        )
    ]
    if sys.platform.startswith("linux"):
        found = _first_line(["pkg-config", "--modversion", "libudev"])
        findings.append(
            Finding("libudev headers", State.OK, found)
            if found
            else Finding(
                "libudev headers",
                State.MISSING,
                "for `make native` with gamepads",
                "sudo apt install libudev-dev pkg-config",
            )
        )
    return findings


def _first_line(command: list[str]) -> str | None:
    try:
        done = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError:
        return None
    lines = done.stdout.splitlines()
    return lines[0].strip() if done.returncode == 0 and lines else None


def examine() -> list[Finding]:
    """Check everything, in the order a game would need it."""
    checks: list[Callable[[], Finding | None]] = [
        _python,
        _engine,
        _extension,
        _gpu,
        _screen,
        _sound,
    ]
    findings = [finding for check in checks if (finding := check()) is not None]
    findings += [_extra(*extra) for extra in _EXTRAS]
    return findings + _toolchain()


_COLORS = {State.OK: "green", State.MISSING: "yellow", State.FAILED: "red"}


@click.command()
def doctor() -> None:
    """Check that this machine can run, build and develop a game.

    Opens the graphics adapter and the sound card, and looks for what the other
    commands want. Fails only if a game could not run at all.
    """
    findings = examine()
    width = max(len(finding.what) for finding in findings)
    for finding in findings:
        mark = click.style(finding.state.value, fg=_COLORS[finding.state], bold=True)
        first, *rest = finding.detail.splitlines() or [""]
        click.echo(f"{mark}  {finding.what:<{width}}  {first}")
        for line in rest:
            click.echo(" " * (width + 6) + line)
        if finding.remedy is not None:
            click.echo(" " * (width + 6) + f"-> {finding.remedy}")
    failed = [finding.what for finding in findings if finding.state is State.FAILED]
    if failed:
        raise click.ClickException(f"no game can run here yet: {', '.join(failed)}")
    click.echo("\nA game can run here.")
