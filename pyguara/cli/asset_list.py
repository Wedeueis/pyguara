"""The list of assets a game reads, and whether a build holds them.

`pyguara run --record-assets` adds to the list what a run read.
`pyguara build --check-assets` compares it with what goes in the bundle. It
is a text file for the repository: a path a line, relative to the list, with
`/` between folders. A line that starts with `#` is a comment.
"""

from __future__ import annotations

import os
from collections.abc import Collection, Iterable, Iterator
from pathlib import Path

__all__ = ["add_to_asset_list", "left_out", "read_asset_list"]

_HEADER = """\
# The assets the game reads, as `pyguara run --record-assets` found them.
# `pyguara build --check-assets` refuses a build that leaves one out.
"""


def read_asset_list(path: Path) -> list[Path]:
    """Return the files a list names, as absolute paths.

    Raises:
        OSError: If the list cannot be read.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    names = [line.strip() for line in lines if line.strip()]
    return [
        Path(os.path.normpath(path.resolve().parent / name))
        for name in names
        if not name.startswith("#")
    ]


def add_to_asset_list(path: Path, files: Iterable[Path]) -> tuple[int, int]:
    """Add files to a list, creating it if needed. Those that are gone leave it.

    Returns:
        How many files the list names now, and how many of them are new.
    """
    known = set(read_asset_list(path)) if path.is_file() else set()
    kept = {file for file in known if file.is_file()}
    listed = kept | set(files)
    names = sorted(_name(file, path.resolve().parent) for file in listed)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_HEADER + "".join(f"{name}\n" for name in names), encoding="utf-8")
    return len(listed), len(listed - known)


def left_out(files: Iterable[Path], root: Path, bundled: Collection[str]) -> list[str]:
    """Say which files a build would not have where the game looks for them.

    Args:
        files: What the game reads, as absolute paths.
        root: The folder of the game's own code, which stands at the root of
            the bundle.
        bundled: Every file in the bundle, by its path there.

    Returns:
        A line for each file that is missing, sorted.
    """
    problems = []
    for file in files:
        name = _name(file, root)
        if name in bundled:
            continue
        if not file.is_file():
            why = "there is no such file any more; record the list again"
        elif not file.is_relative_to(root):
            why = f"it is outside {root}, so the built game could not find it"
        else:
            why = "it is not in the bundle; add its folder with --assets"
        problems.append(f"{name}: {why}")
    return sorted(problems)


def files_at(source: Path, destination: str) -> Iterator[str]:
    """List the paths in the bundle that a file or folder put there gets."""
    base = "" if destination in ("", ".") else f"{Path(destination).as_posix()}/"
    if source.is_dir():
        for file in source.rglob("*"):
            if file.is_file():
                yield f"{base}{file.relative_to(source).as_posix()}"
    else:
        yield f"{base}{source.name}"


def _name(file: Path, folder: Path) -> str:
    try:
        return Path(os.path.relpath(file, folder)).as_posix()
    except ValueError:  # another drive, on Windows
        return file.as_posix()
