"""A tileset: a range of global tile ids, their properties and their pictures."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pyguara.common.types import Rect

if TYPE_CHECKING:
    from pyguara.tilemap.objects import MapObject


@dataclass(frozen=True)
class TilesetImage:
    """The sheet a tileset's tiles are cut from.

    Attributes:
        path: The image file.
        tile_width: A tile's width on the sheet, in pixels.
        tile_height: A tile's height on the sheet, in pixels.
        columns: How many tiles are in a row.
        margin: Pixels left around the whole sheet.
        spacing: Pixels left between tiles.
    """

    path: str
    tile_width: int
    tile_height: int
    columns: int
    margin: int = 0
    spacing: int = 0

    def rect(self, local_id: int) -> Rect:
        """Return where a tile is on the sheet, by its id within the tileset."""
        row, column = divmod(local_id, max(1, self.columns))
        return Rect(
            self.margin + column * (self.tile_width + self.spacing),
            self.margin + row * (self.tile_height + self.spacing),
            self.tile_width,
            self.tile_height,
        )


@dataclass(frozen=True)
class TileFrame:
    """One step of an animated tile.

    Attributes:
        local_id: The tile shown, by its id within the tileset.
        duration: Seconds it is shown for.
    """

    local_id: int
    duration: float


@dataclass(frozen=True)
class Tileset:
    """One tileset's tiles, as a global-id range plus what is known of each.

    `first_gid` and `tile_count` are what let several tilesets share one
    map's tile ids without overlapping. The mappings are keyed by local id
    (`gid - first_gid`), and hold only the tiles that have an entry.

    Attributes:
        name: The tileset's name, for lookup and debugging.
        first_gid: The lowest global tile id this tileset owns.
        tile_count: How many tile ids it owns.
        properties: Custom properties, such as walls marked `solid`.
        image: The sheet the tiles are cut from, or None for a tileset with
            no picture of its own or one image per tile.
        tile_images: A picture file and the part of it to use, or None for
            all of it, per tile that has its own.
        animations: The frames of each animated tile.
        shapes: The collision shapes drawn on a tile in the editor, placed
            from the tile's top-left corner.
    """

    name: str
    first_gid: int
    tile_count: int
    properties: Mapping[int, Mapping[str, Any]] = field(default_factory=dict)
    image: TilesetImage | None = None
    tile_images: Mapping[int, tuple[str, Rect | None]] = field(default_factory=dict)
    animations: Mapping[int, tuple[TileFrame, ...]] = field(default_factory=dict)
    shapes: Mapping[int, tuple[MapObject, ...]] = field(default_factory=dict)

    def contains(self, gid: int) -> bool:
        """Report whether `gid` falls in this tileset's range."""
        return self.first_gid <= gid < self.first_gid + self.tile_count

    def properties_for(self, gid: int) -> Mapping[str, Any]:
        """Return `gid`'s custom properties, or `{}` if it has none.

        Args:
            gid: A global tile id already confirmed to be `contains()` this
                tileset -- this does not check the range itself.
        """
        return self.properties.get(gid - self.first_gid, {})

    def picture(self, local_id: int) -> tuple[str, Rect | None] | None:
        """Return a tile's image file and its rectangle there, or None if blank.

        A None rectangle is the whole image.
        """
        own = self.tile_images.get(local_id)
        if own is not None:
            return own
        if self.image is not None:
            return self.image.path, self.image.rect(local_id)
        return None

    def frame_at(self, local_id: int, seconds: float) -> int:
        """Return the tile an animated tile shows at a time, or itself."""
        frames = self.animations.get(local_id)
        if not frames:
            return local_id
        total = sum(frame.duration for frame in frames)
        if total <= 0.0:
            return frames[0].local_id
        remaining = seconds % total
        for frame in frames:
            if remaining < frame.duration:
                return frame.local_id
            remaining -= frame.duration
        return frames[-1].local_id
