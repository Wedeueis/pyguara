"""What a built game knows about its own build.

`pyguara build` writes the game's version, its commit and the time of the
build into the bundle, for a title screen, a bug report or a multiplayer
handshake. A game run from source has none of it.

Example:
    from pyguara.bundle import build_info

    info = build_info()
    label = f"v{info}" if info else "development"
"""

from __future__ import annotations

import datetime
import importlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path

__all__ = ["BUILD_INFO_FILE", "BuildInfo", "build_info", "bundle_folder"]

BUILD_INFO_FILE = "pyguara-build.json"
"""The file at the root of a bundle that says how it was built."""


@dataclass(frozen=True, slots=True)
class BuildInfo:
    """How a game was built.

    Attributes:
        name: The program's name.
        version: The game's version, or None if the build was given none.
        commit: The full hash of the commit it was built from, or None if
            the game was not in a git repository.
        modified: Whether tracked files differed from that commit.
        built: When, in UTC.
        engine: The version of PyGuara it was built with.
    """

    name: str
    version: str | None
    commit: str | None
    modified: bool
    built: datetime.datetime
    engine: str

    def __str__(self) -> str:
        """The version and the short commit, such as `1.4.0 (3f2a91c, modified)`."""
        notes = [self.commit[:7]] if self.commit else []
        if self.modified:
            notes.append("modified")
        version = self.version or "unversioned"
        return f"{version} ({', '.join(notes)})" if notes else version

    def to_json(self) -> str:
        """Return the text `from_json` reads back."""
        return json.dumps(
            {
                "name": self.name,
                "version": self.version,
                "commit": self.commit,
                "modified": self.modified,
                "built": self.built.isoformat(timespec="seconds"),
                "engine": self.engine,
            },
            indent=2,
        )

    @classmethod
    def from_json(cls, text: str) -> BuildInfo:
        """Read what `to_json` wrote.

        Raises:
            ValueError: If it is not that.
        """
        try:
            data = json.loads(text)
            return cls(
                name=data["name"],
                version=data["version"],
                commit=data["commit"],
                modified=data["modified"],
                built=datetime.datetime.fromisoformat(data["built"]),
                engine=data["engine"],
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"not a build's description: {error!r}") from error


def bundle_folder() -> Path | None:
    """Return where a built game's own files are, or None when run from source."""
    if not getattr(sys, "frozen", False):
        return None
    return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))


def build_info() -> BuildInfo | None:
    """Return how this game was built.

    Returns:
        What `pyguara build` recorded, or None when the game runs from
        source, or was frozen without that command.

    Raises:
        ValueError: If the bundle's record is not one the command writes.
    """
    folder = bundle_folder()
    if folder is None:
        return None
    try:
        text = (folder / BUILD_INFO_FILE).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    return BuildInfo.from_json(text)


def close_splash() -> None:
    """Close the picture a build with `--splash` shows while it starts.

    The application does it once the first frame is on the screen. Nothing
    happens without one, or when it is closed already.
    """
    if bundle_folder() is None:
        return
    try:
        # Only a bundle with a splash has this module.
        splash = importlib.import_module("pyi_splash")
    except ImportError:
        return
    if splash.is_alive():
        splash.close()
