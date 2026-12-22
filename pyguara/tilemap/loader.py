"""Load maps through the `ResourceManager`, shared and hot-reloading."""

from __future__ import annotations

from pathlib import PurePath

from pyguara.resources.types import Resource
from pyguara.tilemap.ldtk_loader import load_ldtk_level
from pyguara.tilemap.tiled_loader import load_tmx


class TilemapLoader:
    """Loads `.tmx` maps, and LDtk levels as `world.ldtk#Level_0`.

    An LDtk IntGrid value counts as solid when its name is one of `solid`.
    """

    def __init__(self, solid: tuple[str, ...] = ("solid", "Solid")) -> None:
        """Initialize the loader.

        Args:
            solid: Identifiers of the IntGrid values that block movement.
        """
        self.solid = solid

    @property
    def supported_extensions(self) -> list[str]:
        """The map formats this reads."""
        return [".tmx", ".ldtk"]

    def load(self, path: str) -> Resource:
        """Read a map.

        Args:
            path: The file, followed for LDtk by `#` and the level's name.

        Returns:
            A `Tilemap`.

        Raises:
            ValueError: If an LDtk path names no level.
        """
        file, _, level = path.partition("#")
        if PurePath(file).suffix.lower() != ".ldtk":
            return load_tmx(file)
        if not level:
            raise ValueError(
                f"'{file}' holds many levels; name one, as '{file}#Level_0'"
            )
        return load_ldtk_level(file, level, solid_int_grid_values=self.solid)
