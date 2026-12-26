"""`pyguara run`: a game from its source, with settings for this one launch.

Each option is a setting given through the environment, so nothing is written
to the game's configuration file and the game needs no code for it.
"""

from __future__ import annotations

import os
import runpy
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

import click

import pyguara
from pyguara import assets
from pyguara.cli.asset_list import add_to_asset_list
from pyguara.cli.entry import EntryPoint, entry_point, find_entry_point
from pyguara.config.manager import ENV_PREFIX
from pyguara.config.types import GameConfig, RenderingBackend
from pyguara.log.types import LogLevel

__all__ = ["run_command"]


def _variable(section: str, setting: str) -> str:
    return f"{ENV_PREFIX}{section}_{setting}".upper()


def _parse_size(
    _ctx: click.Context, _param: click.Parameter, value: str | None
) -> tuple[int, int] | None:
    if value is None:
        return None
    width, _, height = value.lower().partition("x")
    if not (width.isdecimal() and height.isdecimal() and int(width) and int(height)):
        raise click.BadParameter(f"expected a size such as 1280x720, not {value!r}")
    return int(width), int(height)


def _parse_settings(
    _ctx: click.Context, _param: click.Parameter, values: tuple[str, ...]
) -> dict[str, str]:
    """Turn each `section.setting=value` into the variable that sets it."""
    sections = {name: section for name, section in GameConfig().sections()}
    settings = {}
    for value in values:
        name, equals, setting_value = value.partition("=")
        section, dot, setting = name.strip().partition(".")
        if not (equals and dot and section and setting):
            raise click.BadParameter(
                f"expected section.setting=value, such as audio.muted=true, "
                f"not {value!r}"
            )
        if section not in sections:
            click.echo(
                f"Note: {section!r} is no section of the engine's, so {name} counts "
                f"only if the game registers it.",
                err=True,
            )
        elif not hasattr(sections[section], setting):
            raise click.BadParameter(f"{section!r} has no setting {setting!r}")
        settings[_variable(section, setting)] = setting_value
    return settings


@contextmanager
def _as_the_program(
    entry: EntryPoint, arguments: Sequence[str], settings: Mapping[str, str]
) -> Iterator[None]:
    """Make this process look as if Python had been started on the game."""
    before = dict(os.environ), sys.argv, list(sys.path)
    os.environ.update(settings)
    sys.argv = [str(entry.path), *arguments]
    sys.path.insert(0, str(entry.root))
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(before[0])
        sys.argv = before[1]
        sys.path[:] = before[2]


def _report_reads(reads: Mapping[str, bool], destination: Path) -> None:
    """Add what the game read to its asset list, and say what will not ship."""
    engine = Path(pyguara.__file__).parent
    mine = {
        Path(name): relative
        for name, relative in reads.items()
        if not Path(name).is_relative_to(engine)
    }
    listed, new = add_to_asset_list(destination, mine)
    click.echo(f"{destination} names {listed} assets, {new} of them new.")
    relative = sorted(path.name for path, is_relative in mine.items() if is_relative)
    if relative:
        shown = ", ".join(relative[:5]) + (", ..." if len(relative) > 5 else "")
        click.echo(
            click.style("Warning: ", fg="yellow", bold=True)
            + f"the game read {len(relative)} by a path relative to the working "
            f"directory ({shown}). A built game is started from anywhere: build "
            f"the path from Path(__file__) instead."
        )


class _RunCommand(click.Command):
    """A command that leaves what follows `--` to the game."""

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        """Take the game's arguments out before Click reads the rest."""
        if "--" in args:
            end = args.index("--")
            ctx.meta[_GAME_ARGUMENTS] = args[end + 1 :]
            args = args[:end]
        return super().parse_args(ctx, args)

    def collect_usage_pieces(self, ctx: click.Context) -> list[str]:
        """Show them in the usage line."""
        return [*super().collect_usage_pieces(ctx), "[-- ARGUMENTS]"]


_GAME_ARGUMENTS = "pyguara.cli.run.arguments"


@click.command("run", cls=_RunCommand)
@click.argument("target", required=False, type=click.Path(path_type=Path))
@click.option(
    "--backend",
    type=click.Choice([backend.value for backend in RenderingBackend]),
    help="The renderer to draw with",
)
@click.option(
    "--size", callback=_parse_size, metavar="WxH", help="The window's size in pixels"
)
@click.option(
    "--fullscreen/--windowed", default=None, help="Fill the screen, or do not"
)
@click.option("--mute", is_flag=True, help="Start with the sound off")
@click.option("--seed", type=int, help="The seed of every random number")
@click.option(
    "--log-level",
    type=click.Choice([level.name for level in LogLevel], case_sensitive=False),
    help="The least serious messages to show",
)
@click.option("--profile", is_flag=True, help="Show where each frame's time goes")
@click.option(
    "--reload",
    "hot_reload",
    is_flag=True,
    help="Load an asset, or a system's code, again when its file changes",
)
@click.option(
    "--set",
    "settings",
    multiple=True,
    callback=_parse_settings,
    metavar="SECTION.SETTING=VALUE",
    help="Any other setting, as often as needed",
)
@click.option(
    "--record-assets",
    type=click.Path(dir_okay=False, path_type=Path),
    metavar="FILE",
    help="Add the assets the game reads to a list, for build --check-assets",
)
@click.pass_context
def run_command(
    context: click.Context,
    target: Path | None,
    backend: str | None,
    size: tuple[int, int] | None,
    fullscreen: bool | None,
    mute: bool,
    seed: int | None,
    log_level: str | None,
    profile: bool,
    hot_reload: bool,
    settings: dict[str, str],
    record_assets: Path | None,
) -> None:
    """Run a game from its source, with settings for this launch only.

    TARGET is a script or a package's folder. Without one, it is main.py or the
    one package in this folder that can be run. What follows -- goes to the game.

    \b
    Examples:
      pyguara run
      pyguara run my_game --size 960x540 --reload
      pyguara run main.py --set physics.fixed_timestep_hz=30 -- --level 3
      pyguara run --record-assets assets.txt
    """  # noqa: D301  (\b is Click's no-wrap marker; r""" would defeat it)
    try:
        entry = entry_point(target) if target else find_entry_point(Path.cwd())
    except ValueError as error:
        raise click.UsageError(str(error)) from error

    chosen = {
        ("display", "backend"): backend,
        ("display", "screen_width"): size and str(size[0]),
        ("display", "screen_height"): size and str(size[1]),
        ("display", "fullscreen"): None if fullscreen is None else str(fullscreen),
        ("audio", "muted"): "true" if mute else None,
        ("debug", "rng_seed"): None if seed is None else str(seed),
        ("debug", "log_level"): log_level,
        ("debug", "enable_profiler"): "true" if profile else None,
        ("debug", "hot_reload"): "true" if hot_reload else None,
    }
    variables = settings | {
        _variable(*name): value for name, value in chosen.items() if value is not None
    }
    # Absolute now: the game may change the working directory.
    destination = record_assets.absolute() if record_assets else None
    if destination is not None:
        assets.record_reads()
    try:
        arguments = context.meta.get(_GAME_ARGUMENTS, [])
        with _as_the_program(entry, arguments, variables):
            if entry.module is not None:
                runpy.run_module(entry.module, run_name="__main__", alter_sys=True)
            else:
                runpy.run_path(str(entry.path), run_name="__main__")
    finally:
        if destination is not None:
            _report_reads(assets.stop_recording(), destination)
