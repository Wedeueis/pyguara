"""`pyguara studio`: the authoring surface from a terminal.

Three subcommands:

- `instructions` writes or checks the `AGENTS.md` family. It needs no
  engine, so it runs in CI.
- `ops` serves the operation surface as JSON lines on stdio.
- `mcp` serves the same operations over the Model Context Protocol.

`ops` and `mcp` speak on stdout, so nothing else may write to it.
`_protocol_stdout()` hands the real stdout to the server and points
`sys.stdout` at stderr before the engine is imported.
"""

from __future__ import annotations

import importlib
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import IO, TYPE_CHECKING

import click

from pyguara.studio.agent.journal import Actor, Journal
from pyguara.studio.session import ApprovalMode

if TYPE_CHECKING:
    from pyguara.di.container import DIContainer
    from pyguara.studio.agent.harness import StudioHarness

APPROVAL_CHOICES = tuple(mode.value for mode in ApprovalMode)
"""The `--mode` values, taken from the enum so they cannot drift."""


@contextmanager
def _protocol_stdout() -> Iterator[IO[str]]:
    """Reserve stdout for the protocol, and send everything else to stderr.

    Enter it before the engine is imported: pygame prints a banner at
    import, and `EngineLogger` binds its console handler to whatever
    `sys.stdout` is when it is built. `PYGAME_HIDE_SUPPORT_PROMPT` is set
    as well, to keep the banner out of stderr.

    Yields:
        The real stdout, to hand to the server.
    """
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    real_stdout = sys.stdout
    sys.stdout = sys.stderr
    try:
        yield real_stdout
    finally:
        sys.stdout = real_stdout


@click.group()
def studio() -> None:
    """Edit PyGuara content, and let coding agents do the same."""


@studio.command("instructions")
@click.argument(
    "project",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=".",
)
@click.option(
    "--check",
    is_flag=True,
    help="Report drift and exit non-zero instead of writing. For CI.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Print what would be written without writing it.",
)
@click.option(
    "--no-shims",
    is_flag=True,
    help="Write only AGENTS.md, no CLAUDE.md / GEMINI.md / Cursor rule.",
)
@click.option(
    "--summary",
    default=None,
    help=(
        "One or two sentences saying what this project is. The default "
        "describes a game built on the engine, which is wrong for the "
        "engine's own repository and for a library."
    ),
)
def instructions_command(
    project: Path,
    check: bool,
    dry_run: bool,
    no_shims: bool,
    summary: str | None,
) -> None:
    """Generate the instruction files coding agents read.

    Writes a canonical `AGENTS.md` and thin per-tool shims that import it.
    Anything outside the generated markers is preserved, so this is safe
    to run against a file full of hand-written knowledge.

    Args:
        project: The project directory. Defaults to the working directory.
        check: Report drift and exit 1 rather than writing.
        dry_run: Print the intended contents without writing.
        no_shims: Skip the per-tool shim files.
        summary: What this project is, replacing the generic description.

    Raises:
        SystemExit: With status 1 when `--check` finds drift.
    """
    # Imported for its side effect: the component vocabulary in the
    # generated file comes from the registry, which is empty until the
    # engine's own components are registered into it.
    from pyguara.application.bootstrap import _register_core_components
    from pyguara.prefabs.registry import get_component_registry
    from pyguara.studio.agent.instructions import (
        build_instructions,
        check_instructions,
        write_instructions,
    )

    # Resolved up front: the paths `write_instructions` returns are built
    # from this, so a relative `.` produced relative paths that
    # `relative_to(project.resolve())` then refused -- a crash in the
    # success path, reached by the most ordinary invocation there is.
    project = project.resolve()

    registry = get_component_registry()
    _register_core_components(registry)

    from pyguara.studio.agent.instructions import ShimKind, discover_facts

    shims: tuple[ShimKind, ...] = (
        () if no_shims else (ShimKind.CLAUDE, ShimKind.GEMINI, ShimKind.CURSOR)
    )

    facts = None
    if summary:
        # Everything else is still discovered; only the prose is replaced.
        facts = replace(discover_facts(project, registry=registry), summary=summary)

    built = build_instructions(project, registry=registry, shims=shims, facts=facts)

    for warning in built.warnings:
        click.echo(click.style(f"warning: {warning}", fg="yellow"), err=True)

    if check:
        drifts = check_instructions(project, built)
        if not drifts:
            click.echo(click.style("Instruction files are up to date.", fg="green"))
            return
        for drift in drifts:
            click.echo(click.style(f"{drift.path}: {drift.reason}", fg="red"), err=True)
        click.echo("\nRun `pyguara studio instructions` to update them.", err=True)
        raise SystemExit(1)

    if dry_run:
        for file in built.files:
            click.echo(click.style(f"--- {file.path} ---", bold=True))
            click.echo(file.content)
        return

    written = write_instructions(project, built)
    if not written:
        click.echo("Already up to date.")
        return
    for path in written:
        click.echo(f"wrote {path.relative_to(project)}")


def _open_harness(
    project: Path,
    scene: str | None,
    mode: str,
    journal_path: Path | None,
    register: tuple[str, ...],
) -> StudioHarness:
    """Boot the engine with no window, and open a session on a scene of it.

    The process moves into the project first, as the game does when it runs:
    its configuration, saves and asset paths are relative to that folder.

    Args:
        project: The project directory.
        scene: A saved scene to open, by its persistence key. None opens an
            empty one.
        mode: The approval mode name.
        journal_path: Where to append the journal, or None for memory only.
        register: Modules to import, for the components they register.

    Returns:
        The harness. Its `close()` shuts the engine down.

    Raises:
        SystemExit: If a module or the named scene could not be loaded.
            Starting with an empty world after being asked for a specific
            scene would look like an empty project.
    """
    from pyguara.audio.audio_system import IAudioSystem
    from pyguara.audio.types import AudioBusType
    from pyguara.cli.build import _find_assets_folder
    from pyguara.resources.manager import ResourceManager
    from pyguara.studio.agent.harness import DEFAULT_OUT_DIR, open_headless
    from pyguara.studio.agent.saved_scene import SavedScene

    if journal_path is not None:
        journal_path = journal_path.resolve()
    project = project.resolve()
    os.chdir(project)
    if register:
        sys.path.insert(0, str(project))
    for module in register:
        try:
            importlib.import_module(module)
        except ImportError as exc:
            raise SystemExit(f"--register {module}: {exc}") from exc

    harness = open_headless(
        lambda dispatcher: SavedScene(scene or "untitled", dispatcher),
        project_root=project,
        out_dir=project / DEFAULT_OUT_DIR,
        container_factory=_container,
        journal=Journal(journal_path),
        approval_mode=ApprovalMode(mode),
    )
    container = harness.application.container
    # A server has nobody listening to it.
    container.get(IAudioSystem).set_bus_muted(AudioBusType.MASTER, True)
    assets = _find_assets_folder(project)
    if assets is not None:
        # Relative, as the paths in the project's own scene files are.
        container.get(ResourceManager).index_directory(assets.name)

    if scene is not None:
        scene_io = harness.session.scene_io
        if not scene_io.exists(scene) or not scene_io.load(scene):
            harness.close()
            raise SystemExit(
                f"Could not load the scene '{scene}'. It is a persistence "
                f"key, not a file path -- the name it was saved under."
            )
    return harness


def _container() -> DIContainer:
    """Build the engine's container, without graphics where there is no GPU."""
    from pyguara.application.bootstrap import (
        NoGraphicsAdapterError,
        create_container,
        create_headless_container,
    )

    try:
        return create_container()
    except NoGraphicsAdapterError as exc:
        click.echo(
            f"{exc}\nGoing on without graphics: 'capture_frame' has nothing to "
            f"capture, and a component that holds a texture is left out of a "
            f"scene that is opened.",
            err=True,
        )
        return create_headless_container()


def _session_options(function: click.decorators.FC) -> click.decorators.FC:
    """Add the options both servers share.

    Args:
        function: The command to decorate.

    Returns:
        The decorated command.
    """
    function = click.option(
        "--project",
        type=click.Path(exists=True, file_okay=False, path_type=Path),
        default=".",
        help="The project directory. The server runs in it, as the game does.",
    )(function)
    function = click.option(
        "--scene",
        default=None,
        help="A saved scene to open, by its persistence key.",
    )(function)
    function = click.option(
        "--register",
        multiple=True,
        metavar="MODULE",
        help=(
            "Import a module of the project that registers the game's own "
            "components, e.g. game.components. May be repeated. Without it "
            "they are unknown here, and left out of a scene that is opened."
        ),
    )(function)
    function = click.option(
        "--mode",
        type=click.Choice(APPROVAL_CHOICES),
        default=ApprovalMode.AUTO.value,
        help=(
            "auto applies edits; ask queues them, with nobody here to "
            "approve them; plan describes them and changes nothing."
        ),
    )(function)
    return click.option(
        "--journal",
        "journal_path",
        type=click.Path(dir_okay=False, path_type=Path),
        default=None,
        help="Append the action journal to this file.",
    )(function)


@studio.command("ops")
@_session_options
def ops_command(
    project: Path,
    scene: str | None,
    mode: str,
    journal_path: Path | None,
    register: tuple[str, ...],
) -> None:
    """Serve the operation surface as JSON lines on stdin and stdout.

    One JSON object per line in, one per line out:

        {"op": "scene_summary"}
        {"op": "set_field", "args": {"entity_id": "hero", ...}}

    Needs no dependency beyond the engine itself, which is why it is the
    surface's contract and the MCP server is a second transport over it.

    Args:
        project: The project directory.
        scene: A saved scene to open, by its persistence key.
        mode: The approval mode.
        journal_path: Where to append the journal.
        register: Modules to import, for the components they register.
    """
    with _protocol_stdout() as stream:
        from pyguara.studio.ops.stdio import serve

        harness = _open_harness(project, scene, mode, journal_path, register)
        session = harness.session
        click.echo(
            f"pyguara studio ops ready ({len(session.snapshot())} entities, "
            f"mode={mode}). One JSON object per line; "
            f'{{"op": "list_operations"}} to begin.',
            err=True,
        )
        try:
            status = serve(session, stdout=stream)
        finally:
            harness.close()
        raise SystemExit(status)


@studio.command("mcp")
@_session_options
def mcp_command(
    project: Path,
    scene: str | None,
    mode: str,
    journal_path: Path | None,
    register: tuple[str, ...],
) -> None:
    """Serve the operation surface over the Model Context Protocol.

    What an agent is configured to launch as a stdio MCP server. Needs the
    `studio` extra; `pyguara studio ops` offers the same operations with
    no extra dependency.

    Args:
        project: The project directory.
        scene: A saved scene to open, by its persistence key.
        mode: The approval mode.
        journal_path: Where to append the journal.
        register: Modules to import, for the components they register.

    Raises:
        SystemExit: If the MCP SDK is not installed.
    """
    with _protocol_stdout() as stream:
        import anyio

        from pyguara.studio.mcp.availability import MCP_AVAILABLE, require_mcp

        if not MCP_AVAILABLE:
            try:
                require_mcp()
            except RuntimeError as exc:
                raise SystemExit(str(exc)) from exc

        from pyguara.studio.mcp.server import serve_stdio

        harness = _open_harness(project, scene, mode, journal_path, register)
        session = harness.session
        click.echo(
            f"pyguara studio mcp ready ({len(session.snapshot())} entities, "
            f"mode={mode}).",
            err=True,
        )
        try:
            anyio.run(
                lambda: serve_stdio(
                    session, actor=Actor.AGENT, stdout=anyio.wrap_file(stream)
                )
            )
        finally:
            harness.close()


def main() -> int:
    """Run the studio command group standalone.

    Returns:
        A process exit code.
    """
    studio.main(standalone_mode=False)
    return 0


if __name__ == "__main__":  # pragma: no cover - manual entry point
    sys.exit(main())
