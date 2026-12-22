"""Where a game keeps the files it writes."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from pyguara.config.manager import DEFAULT_CONFIG_PATH


@dataclass(frozen=True)
class AppPaths:
    """The folders of one game. Registered in the container.

    A game that has a name keeps its settings, saves and logs in the player's
    data folder, which is writable wherever the game is installed. Without a
    name they are in the working directory, which suits a checkout.

    Attributes:
        app_name: The game's name, or empty.
        root: What the other folders are in.
    """

    app_name: str
    root: Path

    @property
    def config_file(self) -> Path:
        """The player's settings."""
        return self.root / DEFAULT_CONFIG_PATH

    @property
    def saves(self) -> Path:
        """What `PersistenceManager` writes to."""
        return self.root / "saves"

    @property
    def shipped_config_file(self) -> Path:
        """The settings a new player starts from, if the game ships any."""
        bundle = getattr(sys, "_MEIPASS", None)
        return Path(bundle) / DEFAULT_CONFIG_PATH if bundle else DEFAULT_CONFIG_PATH


def app_paths(app_name: str | None = None, app_author: str | None = None) -> AppPaths:
    """Decide where a game's files go. Creates nothing.

    A frozen game that gives no name goes by its executable's: what it is
    started from may be read-only, or not a folder it owns.

    Args:
        app_name: The game's name, as the player knows it.
        app_author: Vendor name, used only on Windows. Defaults to `app_name`.

    Returns:
        The game's folders.

    Raises:
        ValueError: If `app_name` is given and is empty, or is a path.
    """
    if app_name is None and getattr(sys, "frozen", False):
        app_name = Path(sys.executable).stem
    if app_name is None:
        return AppPaths("", Path())
    if not app_name or app_name in (".", "..") or any(c in app_name for c in "/\\"):
        raise ValueError(f"app_name must be a folder's name, not {app_name!r}")
    import platformdirs

    folder = platformdirs.user_data_dir(app_name, app_author, roaming=False)
    return AppPaths(app_name, Path(folder))
