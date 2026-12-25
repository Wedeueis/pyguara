"""Build command for creating standalone executables.

Wraps PyInstaller to package PyGuara games into distributable executables,
automatically bundling assets and engine runtime.

Usage:
    pyguara build game.py --output dist/
    pyguara build game.py --name MyGame --onefile
    pyguara build game.py --assets assets/ --icon icon.ico
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import click

from pyguara.cli import version_resource
from pyguara.cli.pack import bake_pack
from pyguara.log import get_logger
from pyguara.native import _MODULE_NAME

logger = get_logger(__name__)


def _check_pyinstaller() -> bool:
    """Check if PyInstaller is available."""
    try:
        import PyInstaller  # noqa: F401

        return True
    except ImportError:
        return False


# PyInstaller converts nothing and cannot cross-compile, so an icon has to
# already be in the format the *host* toolchain wants: Windows refuses
# anything but `.ico`, macOS wants `.icns` for the bundle, and Linux has no
# icon resource in the binary at all -- the `.png` is for the `.desktop`
# entry beside it.
_ICON_SUFFIX_BY_PLATFORM = {"win32": ".ico", "darwin": ".icns"}
_WORK_FOLDER = ".pyguara-build"
"""What a build keeps in the output folder while it runs, and then deletes.

Named so that nothing of the game's is ever inside it."""

_ICON_KIND_BY_PLATFORM = {"win32": "windows", "darwin": "macos"}


def _icon_suffix_for(platform: str) -> str:
    """Return the icon extension PyInstaller needs on `platform`."""
    return _ICON_SUFFIX_BY_PLATFORM.get(platform, ".png")


def _icon_for_host(icon: Path, workdir: Path, *, platform: str | None = None) -> Path:
    """Return `icon` in the format this host needs, converting if it is not.

    A project has one `logo.png`, and on Windows that is simply not a
    buildable icon -- PyInstaller fails rather than converting. Doing it
    here means `pyguara build --icon logo.png` works on all three hosts
    from the same source image, which is the whole point of
    `pyguara dist icons` being available as a library function.

    Args:
        icon: The source image, in any format Pillow reads.
        workdir: Where a converted icon is written. PyInstaller's own
            work directory, so it lands with the other build scratch
            rather than in the shipped bundle.
        platform: `sys.platform` to target. Defaults to the running one;
            passed explicitly by the tests, since the interesting cases
            are the hosts the suite does not run on.

    Returns:
        The icon to hand PyInstaller -- `icon` itself when it already
        has the right extension.
    """
    target = platform if platform is not None else sys.platform
    if icon.suffix.lower() == _icon_suffix_for(target):
        return icon

    from pyguara.cli.dist import write_icons

    converted = write_icons(icon, workdir)[_ICON_KIND_BY_PLATFORM.get(target, "linux")]
    logger.info("converted %s to %s for this host", icon, converted)
    return converted


def _find_assets_folder(project_path: Path) -> Path | None:
    """Find the assets folder relative to the project."""
    candidates = ["assets", "Assets", "resources", "Resources", "data", "Data"]
    project_dir = project_path.parent if project_path.is_file() else project_path

    for candidate in candidates:
        assets_path = project_dir / candidate
        if assets_path.exists() and assets_path.is_dir():
            return assets_path

    return None


def _build_pyinstaller_args(
    entry_point: Path,
    output_dir: Path,
    name: str | None,
    onefile: bool,
    windowed: bool,
    icon: Path | None,
    assets_dirs: list[Path],
    extra_data: list[str],
    hidden_imports: list[str],
    clean: bool,
    debug: bool,
    bundle_id: str | None = None,
    include_studio: bool = False,
    version_file: Path | None = None,
) -> list[str]:
    """Build the PyInstaller command arguments."""
    # Invoke via the running interpreter rather than a bare ``pyinstaller``
    # entry script: ``import PyInstaller`` succeeding (see _check_pyinstaller)
    # does not guarantee a console script on PATH, especially inside a venv.
    args = [sys.executable, "-m", "PyInstaller"]

    # Entry point
    args.append(str(entry_point))

    # Output directory. The generated .spec goes with the scratch files: a
    # game may keep a spec of its own beside the output.
    args.extend(["--distpath", str(output_dir)])
    args.extend(["--workpath", str(output_dir / _WORK_FOLDER)])
    args.extend(["--specpath", str(output_dir / _WORK_FOLDER)])

    # Name
    if name:
        args.extend(["--name", name])

    # Package type
    if onefile:
        args.append("--onefile")
    else:
        args.append("--onedir")

    # Windowed mode (no console)
    if windowed:
        args.append("--windowed")

    # Icon
    if icon:
        args.extend(["--icon", str(icon)])

    # macOS bundle identifier. Not host-gated: PyInstaller ignores it when
    # it is not building a `.app`, and gating it here would mean a spec
    # file generated on Linux quietly differed from the one on macOS.
    if bundle_id:
        args.extend(["--osx-bundle-identifier", bundle_id])

    # The Windows version resource. Not host-gated either, for the same
    # reason; PyInstaller warns and ignores it off Windows.
    if version_file is not None:
        args.extend(["--version-file", str(version_file)])

    # Assets directories
    for assets_dir in assets_dirs:
        if assets_dir.exists():
            # PyInstaller data format: source:destination
            dest_name = assets_dir.name
            args.extend(["--add-data", f"{assets_dir}{_path_separator()}{dest_name}"])

    # Extra data files
    for data_spec in extra_data:
        args.extend(["--add-data", data_spec])

    # Hidden imports for PyGuara dependencies
    default_hidden_imports = [
        # The native accelerator, which PyInstaller cannot find by itself:
        # `pyguara.native` imports it through `importlib.import_module`, so
        # static analysis sees no import at all and a frozen game would
        # ship without it -- installing, importing, running every scene,
        # and merely being slower, with a 1000-agent flock back to 16 ms a
        # tick. Taken from `native.py`'s own constant rather than spelled
        # again, because a third spelling is a third thing to keep in step.
        _MODULE_NAME,
        "numpy",
        "PIL",
        "PIL.Image",
        "dataclasses_json",
        "msgpack",
    ]

    # Only when the game's environment has it: pygame is an extra, and a
    # hidden import PyInstaller cannot find is a warning on every build.
    if importlib.util.find_spec("pygame") is not None:
        default_hidden_imports += ["pygame", "pygame.locals"]

    for hidden in default_hidden_imports + hidden_imports:
        args.extend(["--hidden-import", hidden])

    # The editor and the agent operation surface stay out of a shipped
    # game. The application looks Studio up through a lazy import, which
    # PyInstaller follows, so without this every build carries the package.
    if not include_studio:
        args.extend(["--exclude-module", "pyguara.studio"])

    # Clean build
    if clean:
        args.append("--clean")

    # Debug mode
    if debug:
        args.append("--debug=all")

    # Suppress confirmation
    args.append("--noconfirm")

    return args


def _version_text(
    entry_point: Path,
    product: str,
    version: str | None,
    company: str | None,
    copyright_line: str | None,
) -> str | None:
    """Return the Windows version resource, or None with no version.

    The version is `--game-version`, else the game's `pyproject.toml`.

    Raises:
        click.UsageError: If a company or copyright is given with no
            version to carry it, or the version is not one Windows stores.
    """
    version = version or version_resource.project_version(entry_point.parent)
    if version is None:
        if company or copyright_line:
            raise click.UsageError(
                "--company and --copyright go in the Windows file details, "
                "which need a version: pass --game-version, or set "
                "[project].version in the game's pyproject.toml."
            )
        click.echo(
            "No version found (--game-version or pyproject.toml), so a "
            "Windows build will have no file details."
        )
        return None
    try:
        return version_resource.render(
            version_resource.VersionInfo(product, version, company, copyright_line)
        )
    except ValueError as error:
        raise click.UsageError(f"--game-version: {error}") from error


def _absolute_data(spec: str) -> str:
    """Return an `--add-data` spec whose source is absolute.

    PyInstaller reads a relative source from the .spec file's folder; whoever
    typed it meant the folder they typed it in.
    """
    source, separator, destination = spec.rpartition(_path_separator())
    if not separator:
        return spec
    return f"{Path(source).absolute()}{separator}{destination}"


def _path_separator() -> str:
    """Return the path separator for PyInstaller --add-data."""
    return ";" if sys.platform == "win32" else ":"


@click.command()
@click.argument(
    "entry_point",
    type=click.Path(exists=True, file_okay=True, dir_okay=False, path_type=Path),
)
@click.option(
    "-o",
    "--output",
    type=click.Path(file_okay=False, dir_okay=True, path_type=Path),
    default=Path("dist"),
    help="Output directory for the build (default: dist/)",
)
@click.option(
    "-n",
    "--name",
    type=str,
    default=None,
    help="Name of the executable (default: entry point filename)",
)
@click.option(
    "--onefile/--onedir",
    default=False,
    help="Create a single executable file or a directory (default: onedir)",
)
@click.option(
    "--windowed/--console",
    default=True,
    help="Hide console window (default: windowed)",
)
@click.option(
    "--icon",
    type=click.Path(exists=True, file_okay=True, dir_okay=False, path_type=Path),
    default=None,
    help="Path to icon file (.ico on Windows, .icns on macOS)",
)
@click.option(
    "-a",
    "--assets",
    "assets_dirs",
    type=click.Path(exists=True, file_okay=False, dir_okay=True, path_type=Path),
    multiple=True,
    help="Asset directories to include (can be specified multiple times)",
)
@click.option(
    "--add-data",
    "extra_data",
    type=str,
    multiple=True,
    help="Additional data files in PyInstaller format (source:dest)",
)
@click.option(
    "--hidden-import",
    "hidden_imports",
    type=str,
    multiple=True,
    help="Additional hidden imports (can be specified multiple times)",
)
@click.option(
    "--clean",
    is_flag=True,
    default=False,
    help="Clean PyInstaller cache and build files before building",
)
@click.option(
    "--debug",
    is_flag=True,
    default=False,
    help="Enable PyInstaller debug mode",
)
@click.option(
    "--bundle-id",
    type=str,
    default=None,
    help="macOS bundle identifier, e.g. com.studio.mygame",
)
@click.option(
    "--game-version",
    type=str,
    default=None,
    help="Version for the Windows file details (default: pyproject.toml's)",
)
@click.option(
    "--company",
    type=str,
    default=None,
    help="Company name for the Windows file details",
)
@click.option(
    "--copyright",
    "copyright_line",
    type=str,
    default=None,
    help='Copyright line for the Windows file details, e.g. "(c) 2026 Studio"',
)
@click.option(
    "--pack",
    is_flag=True,
    default=False,
    help="Bake the asset folders into one <name>.pak instead of loose files",
)
@click.option(
    "--with-studio",
    "include_studio",
    is_flag=True,
    default=False,
    help="Keep pyguara.studio in the build (excluded by default)",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Print the PyInstaller command, and write nothing",
)
def build(
    entry_point: Path,
    output: Path,
    name: str | None,
    onefile: bool,
    windowed: bool,
    icon: Path | None,
    assets_dirs: tuple[Path, ...],
    extra_data: tuple[str, ...],
    hidden_imports: tuple[str, ...],
    clean: bool,
    debug: bool,
    bundle_id: str | None,
    game_version: str | None,
    company: str | None,
    copyright_line: str | None,
    pack: bool,
    include_studio: bool,
    dry_run: bool,
) -> None:  # noqa: D301  (\b is Click's no-wrap marker; r""" would defeat it)
    """Build a standalone executable from a PyGuara game.

    ENTRY_POINT is the main Python file of your game (e.g., main.py).

    \b
    Examples:
      # Basic build
      pyguara build main.py
      # Custom output and name
      pyguara build main.py --output builds/ --name MyGame
      # Single file with icon, in any format Pillow reads
      pyguara build main.py --onefile --icon assets/logo.png
      # Include multiple asset directories
      pyguara build main.py -a assets/ -a levels/
      # Ship the assets as one pack rather than loose files
      pyguara build main.py --pack
    """
    # Resolve paths to absolute paths to prevent PyInstaller --specpath resolution issues
    entry_point = entry_point.resolve().absolute()
    output = output.resolve().absolute()
    exe_name = name or entry_point.stem
    workdir = output / _WORK_FOLDER

    if not dry_run and not _check_pyinstaller():
        click.echo(
            click.style("Error: ", fg="red", bold=True)
            + "PyInstaller is not installed.\n"
            "Install it with: " + click.style("pip install pyinstaller", fg="cyan"),
            err=True,
        )
        raise SystemExit(1)

    # Auto-detect assets folder if none specified
    assets_list = list(assets_dirs)
    if not assets_list:
        detected_assets = _find_assets_folder(entry_point)
        if detected_assets:
            click.echo(
                f"Auto-detected assets folder: {click.style(str(detected_assets), fg='cyan')}"
            )
            assets_list.append(detected_assets)

    # Convert all asset paths to absolute paths
    assets_list = [a.resolve().absolute() for a in assets_list]

    version_text = _version_text(
        entry_point, exe_name, game_version, company, copyright_line
    )

    # From here on files are written, so a dry run only names them.
    if not dry_run and workdir.exists():
        shutil.rmtree(workdir)  # what a build that failed left behind

    if icon:
        icon = icon.resolve().absolute()
        if not dry_run:
            icon = _icon_for_host(icon, workdir / "icons")
        elif icon.suffix.lower() != _icon_suffix_for(sys.platform):
            icon = workdir / "icons" / f"icon{_icon_suffix_for(sys.platform)}"

    # A pack replaces the loose folders: baked here, bundled at the bundle's
    # root, and mounted by `pyguara.assets` when the frozen game starts.
    data_specs = [_absolute_data(spec) for spec in extra_data]
    if pack and assets_list:
        pack_path = workdir / f"{exe_name}.pak"
        if not dry_run:
            report = bake_pack(assets_list, pack_path)
            click.echo(
                f"Packed {report.files} files, {report.source_bytes:,} bytes into "
                f"{click.style(str(report.path), fg='cyan')} "
                f"({report.packed_bytes:,} bytes)"
            )
        data_specs.append(f"{pack_path}{_path_separator()}.")
        assets_list = []

    version_file = None
    if version_text is not None:
        version_file = workdir / "version_info.txt"
        if not dry_run:
            workdir.mkdir(parents=True, exist_ok=True)
            version_file.write_text(version_text, encoding="utf-8")

    # Build command arguments
    args = _build_pyinstaller_args(
        entry_point=entry_point,
        output_dir=output,
        name=name,
        onefile=onefile,
        windowed=windowed,
        icon=icon,
        assets_dirs=assets_list,
        extra_data=data_specs,
        hidden_imports=list(hidden_imports),
        clean=clean,
        debug=debug,
        bundle_id=bundle_id,
        include_studio=include_studio,
        version_file=version_file,
    )

    if dry_run:
        click.echo(click.style("Dry run - would execute:", fg="yellow", bold=True))
        click.echo(" ".join(args))
        return

    # Print build configuration
    click.echo(click.style("PyGuara Build", fg="green", bold=True))
    click.echo(f"  Entry point: {click.style(str(entry_point), fg='cyan')}")
    click.echo(f"  Output: {click.style(str(output), fg='cyan')}")
    click.echo(f"  Mode: {click.style('onefile' if onefile else 'onedir', fg='cyan')}")
    if assets_list:
        click.echo(f"  Assets: {', '.join(str(a) for a in assets_list)}")
    click.echo()

    # Create output directory
    output.mkdir(parents=True, exist_ok=True)

    # Run PyInstaller
    click.echo(click.style("Running PyInstaller...", fg="yellow"))
    logger.info("Running PyInstaller with args: %s", args)

    try:
        # check=True: a non-zero exit raises CalledProcessError below, so
        # reaching this point means the build succeeded.
        subprocess.run(args, check=True)
    except subprocess.CalledProcessError as e:
        click.echo(
            click.style("Build failed!", fg="red", bold=True)
            + f" (exit code: {e.returncode})",
            err=True,
        )
        raise SystemExit(e.returncode) from e
    except FileNotFoundError as e:
        click.echo(
            click.style("Error: ", fg="red", bold=True)
            + "could not launch PyInstaller via "
            + click.style(f"{sys.executable} -m PyInstaller", fg="cyan"),
            err=True,
        )
        raise SystemExit(1) from e

    click.echo()
    click.echo(click.style("Build successful!", fg="green", bold=True))

    # Show output location. onedir nests the executable inside a bundle
    # directory named after the app; onefile drops it directly in output/.
    binary = f"{exe_name}.exe" if sys.platform == "win32" else exe_name
    exe_path = output / binary if onefile else output / exe_name / binary
    click.echo(f"Output: {click.style(str(exe_path), fg='cyan')}")

    # Kept when the build fails, for PyInstaller's own log of why.
    if workdir.exists():
        shutil.rmtree(workdir)
        logger.debug("Cleaned up the build's scratch files")
