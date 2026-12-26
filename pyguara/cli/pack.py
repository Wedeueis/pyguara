"""Baking asset folders into one pack, for `pyguara build --pack`.

A pack is a ZIP whose entries are the folders' files, each under its
folder's place in the project -- `assets/sprites/hero.png` -- which is where
PyInstaller's `--add-data` would have put the loose file in the bundle. A frozen game
mounts it with the bundle as its root (`pyguara.assets`), so every path the
game's code builds finds the packed file.

Reproducible: entries are sorted and carry a fixed timestamp, so the same
folders bake to the same bytes.
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass
from pathlib import Path

__all__ = ["PackReport", "bake_pack", "place_in_bundle"]

# Already compressed: deflating them again costs time and saves nothing.
_STORED = frozenset(
    {
        ".png", ".jpg", ".jpeg", ".webp", ".gif",
        ".ogg", ".mp3", ".flac", ".opus",
        ".zip", ".pak", ".gz", ".woff", ".woff2",
    }
)  # fmt: skip
_SKIPPED_DIRS = frozenset({"__pycache__", ".git", ".svn"})
_FIXED_TIME = (1980, 1, 1, 0, 0, 0)


@dataclass(frozen=True)
class PackReport:
    """What a bake wrote.

    Attributes:
        path: The pack.
        files: How many files it holds.
        source_bytes: Their total size before compression.
        packed_bytes: The pack's size.
    """

    path: Path
    files: int
    source_bytes: int
    packed_bytes: int


def place_in_bundle(folder: Path, root: Path | None) -> str:
    """Return the path a folder has in the bundle, with `/` separators.

    Args:
        folder: The folder, absolute.
        root: Where the game's own code is imported from, which stands at the
            root of the bundle. A folder below it keeps its place, so a path
            the code builds from its own is right in both. Any other has just
            its name.
    """
    if root is not None and folder != root and folder.is_relative_to(root):
        return folder.relative_to(root).as_posix()
    return folder.name


def packed_files(folder: Path) -> list[Path]:
    """List the files of a folder that a pack takes, sorted."""
    return [
        path
        for path in sorted(folder.rglob("*"))
        if path.is_file()
        and not any(
            part in _SKIPPED_DIRS or part.startswith(".")
            for part in path.relative_to(folder).parts
        )
    ]


def bake_pack(
    folders: list[Path], destination: Path, root: Path | None = None
) -> PackReport:
    """Write the files under `folders` into one pack.

    Hidden files (`.DS_Store`) and `__pycache__` are left out; everything else
    is kept, `.meta` sidecars included.

    Args:
        folders: The asset folders. Each goes in the pack where
            `place_in_bundle` says.
        destination: The pack to write; replaced if it exists.
        root: Where the game's own code is imported from.

    Returns:
        What was written.

    Raises:
        ValueError: If two folders would be put at one path.
    """
    names = [place_in_bundle(folder, root) for folder in folders]
    clashes = sorted({name for name in names if names.count(name) > 1})
    if clashes:
        raise ValueError(
            f"two asset folders would both be {', '.join(clashes)} in the "
            "pack, as in the bundle"
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    entries: list[tuple[str, Path]] = []
    for folder, name in zip(folders, names, strict=True):
        for path in packed_files(folder):
            entries.append((f"{name}/{path.relative_to(folder).as_posix()}", path))

    source_bytes = 0
    with zipfile.ZipFile(destination, "w") as archive:
        for name, path in sorted(entries):
            data = path.read_bytes()
            source_bytes += len(data)
            info = zipfile.ZipInfo(name, date_time=_FIXED_TIME)
            info.external_attr = 0o644 << 16
            info.compress_type = (
                zipfile.ZIP_STORED
                if path.suffix.lower() in _STORED
                else zipfile.ZIP_DEFLATED
            )
            archive.writestr(info, data)
    return PackReport(
        path=destination,
        files=len(entries),
        source_bytes=source_bytes,
        packed_bytes=destination.stat().st_size,
    )
