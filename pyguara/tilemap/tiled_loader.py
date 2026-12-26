"""Load a Tiled (`.tmx`) map into a `Tilemap`.

Reads embedded and external (`.tsx`) tilesets with their images,
animations and per-tile collision shapes; tile layers encoded as CSV, as
base64 (uncompressed, gzip or zlib) or as `<tile gid="...">` elements,
from finite and infinite maps; layers nested inside `<group>`; and
`<objectgroup>` object layers.

Refused, each with an error naming it: orientations other than
orthogonal, and `zstd` compression. Tiles may be rectangular.
"""

from __future__ import annotations

import base64
import gzip
import os
import struct
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from pyguara import assets
from pyguara.common.grid import Cell
from pyguara.common.types import Color, Rect, Vector2
from pyguara.log import get_logger
from pyguara.tilemap.layer import EMPTY_GID, TileLayer
from pyguara.tilemap.objects import MapObject, ObjectLayer, ObjectShape
from pyguara.tilemap.tilemap import Tilemap
from pyguara.tilemap.tileset import TileFrame, Tileset, TilesetImage

logger = get_logger(__name__)

_PROPERTY_CONVERTERS: dict[str, Callable[[str], Any]] = {
    "int": int,
    "float": float,
    "bool": lambda v: v == "true",
}

GID_FLAG_MASK = 0x1FFFFFFF
"""Keeps the tile id and drops the three orientation flags above it.

Tiled packs horizontal (`0x80000000`), vertical (`0x40000000`) and
diagonal (`0x20000000`) flips into a gid's top bits. Unmasked, a mirrored
tile 1 is 2147483649, which no `Tileset`'s range contains.
"""

_ORIENTATION_SHIFT = 29
"""Moves those flags down to `TileLayer`'s `FLIP_*` bits."""

_DECOMPRESSORS: dict[str, Callable[[bytes], bytes]] = {
    "gzip": gzip.decompress,
    "zlib": zlib.decompress,
}


def load_tmx(path: str | Path) -> Tilemap:
    """Parse a `.tmx` file into a `Tilemap`.

    Args:
        path: Path to the `.tmx` file. External tilesets are resolved
            relative to it, as Tiled writes them.

    Returns:
        A `Tilemap` carrying every tileset, every tile layer (including
        those nested in `<group>`), and every `<objectgroup>`. Image
        layers are ignored.

    Raises:
        ValueError: The map is not orthogonal, or uses an unsupported layer
            encoding or compression.
        FileNotFoundError: An external tileset's `source` does not
            resolve.
    """
    map_path = Path(path)
    root = ElementTree.fromstring(assets.read_bytes(map_path))

    tile_width = int(root.attrib["tilewidth"])
    tile_height = int(root.attrib["tileheight"])
    orientation = root.attrib.get("orientation", "orthogonal")
    if orientation != "orthogonal":
        raise ValueError(
            f"{orientation} maps are not supported, only orthogonal ones: a "
            f"Tilemap places cells on a rectangular grid"
        )

    tilemap = Tilemap(
        tile_size=(tile_width, tile_height),
        tilesets=[
            _parse_tileset(element, map_path.parent)
            for element in root.findall("tileset")
        ],
        path=str(path),
        background=_parse_color(root.attrib.get("backgroundcolor")),
    )
    _collect_layers(root, tilemap, _Group())
    return tilemap


@dataclass(frozen=True)
class _Group:
    """What the groups around a layer do to how it is drawn."""

    visible: bool = True
    opacity: float = 1.0
    offset: Vector2 = Vector2(0, 0)
    parallax: Vector2 = Vector2(1, 1)
    tint: Color = field(default_factory=lambda: Color(255, 255, 255))

    def with_layer(self, element: ElementTree.Element) -> _Group:
        """Return this, with one layer's or group's own settings applied."""
        read = element.attrib.get
        tint = _parse_color(read("tintcolor")) or Color(255, 255, 255)
        return _Group(
            visible=self.visible and read("visible", "1") != "0",
            opacity=self.opacity * float(read("opacity", 1.0)),
            offset=self.offset
            + Vector2(float(read("offsetx", 0.0)), float(read("offsety", 0.0))),
            parallax=Vector2(
                self.parallax.x * float(read("parallaxx", 1.0)),
                self.parallax.y * float(read("parallaxy", 1.0)),
            ),
            tint=Color(
                self.tint.r * tint.r // 255,
                self.tint.g * tint.g // 255,
                self.tint.b * tint.b // 255,
                self.tint.a * tint.a // 255,
            ),
        )


def _parse_color(raw: str | None) -> Color | None:
    """Read Tiled's `#rrggbb` or `#aarrggbb`, or None if there is none."""
    if not raw:
        return None
    digits = raw.lstrip("#")
    alpha, digits = (digits[:2], digits[2:]) if len(digits) == 8 else ("ff", digits)
    red, green, blue = (int(digits[i : i + 2], 16) for i in (0, 2, 4))
    return Color(red, green, blue, int(alpha, 16))


def _collect_layers(
    parent: ElementTree.Element, tilemap: Tilemap, group: _Group
) -> None:
    """Add every tile and object layer under `parent`, recursing into groups.

    A grouped layer is added under its own name, not a path, so filing it
    into a folder in the editor does not change what the game asks for.

    Args:
        parent: The element whose children to walk.
        tilemap: The map to add layers to.
        group: How the groups around `parent` change its layers.
    """
    for element in parent:
        if element.tag == "layer":
            tilemap.add_layer(
                element.attrib["name"],
                _parse_layer(element, group.with_layer(element)),
            )
        elif element.tag == "objectgroup":
            tilemap.add_object_layer(
                _parse_object_layer(element, group.with_layer(element))
            )
        elif element.tag == "group":
            _collect_layers(element, tilemap, group.with_layer(element))


def _parse_tileset(element: ElementTree.Element, base_dir: Path) -> Tileset:
    """Build a `Tileset` from an embedded or external tileset element.

    Args:
        element: The map's `<tileset>` element.
        base_dir: Directory the map was loaded from, which `source` is
            relative to.

    Returns:
        The tileset, with `first_gid` taken from the map element even
        when everything else comes from a `.tsx` file -- the gid range is
        a property of this map's use of the tileset, not of the tileset,
        which is exactly why Tiled keeps `firstgid` behind in the map.

    Raises:
        FileNotFoundError: `source` does not resolve.
        ValueError: The referenced file's root is not a `<tileset>`.
    """
    first_gid = int(element.attrib["firstgid"])
    source = element.attrib.get("source")
    if source is None:
        return _tileset_from(element, first_gid, base_dir)

    tileset_path = Path(os.path.normpath(base_dir / source))
    if not assets.is_file(tileset_path):
        raise FileNotFoundError(
            f"external tileset '{source}' referenced by the map does not exist "
            f"at {tileset_path}"
        )
    external_root = ElementTree.fromstring(assets.read_bytes(tileset_path))
    if external_root.tag != "tileset":
        raise ValueError(
            f"'{source}' is not a tileset file: its root element is "
            f"<{external_root.tag}>, not <tileset>"
        )
    return _tileset_from(external_root, first_gid, tileset_path.parent)


def _tileset_from(
    element: ElementTree.Element, first_gid: int, base_dir: Path
) -> Tileset:
    """Read a tileset's name, size, pictures and what its tiles carry.

    Args:
        element: A `<tileset>` element, embedded or an external root.
        first_gid: The gid this tileset's tile 0 maps to.
        base_dir: Where the file holding `element` is, which its images are
            named relative to.

    Returns:
        The tileset.
    """
    properties: dict[int, dict[str, Any]] = {}
    images: dict[int, tuple[str, Rect | None]] = {}
    animations: dict[int, tuple[TileFrame, ...]] = {}
    shapes: dict[int, tuple[MapObject, ...]] = {}
    last_id = -1
    for tile_el in element.findall("tile"):
        local_id = int(tile_el.attrib["id"])
        last_id = max(last_id, local_id)
        if tile_el.find("properties") is not None:
            properties[local_id] = _parse_properties(tile_el)
        image_el = tile_el.find("image")
        if image_el is not None:
            images[local_id] = (_image_path(image_el, base_dir), _tile_part(tile_el))
        frames = tile_el.findall("animation/frame")
        if frames:
            animations[local_id] = tuple(
                TileFrame(
                    int(frame.attrib["tileid"]), int(frame.attrib["duration"]) / 1000.0
                )
                for frame in frames
            )
        objects = tile_el.findall("objectgroup/object")
        if objects:
            shapes[local_id] = tuple(_parse_object(el) for el in objects)

    # A tileset made of separate images may skip ids, so its count of tiles
    # is less than the range they span.
    tile_count = max(int(element.attrib.get("tilecount", 0)), last_id + 1)
    return Tileset(
        name=element.attrib.get("name", ""),
        first_gid=first_gid,
        tile_count=tile_count,
        properties=properties,
        image=_sheet(element, base_dir),
        tile_images=images,
        animations=animations,
        shapes=shapes,
    )


def _image_path(image: ElementTree.Element, base_dir: Path) -> str:
    """Return an `<image>`'s file, resolved from the file that names it."""
    return Path(os.path.normpath(base_dir / image.attrib["source"])).as_posix()


def _tile_part(tile: ElementTree.Element) -> Rect | None:
    """Return the part of its own image a tile uses, or None for all of it."""
    if "width" not in tile.attrib or "height" not in tile.attrib:
        return None
    return Rect(
        *(int(tile.attrib.get(name, 0)) for name in ("x", "y", "width", "height"))
    )


def _sheet(element: ElementTree.Element, base_dir: Path) -> TilesetImage | None:
    """Read the one image a tileset's tiles are cut from, if it has one."""
    image = element.find("image")
    if image is None or "source" not in image.attrib:
        return None
    width, height = int(element.attrib["tilewidth"]), int(element.attrib["tileheight"])
    margin = int(element.attrib.get("margin", 0))
    spacing = int(element.attrib.get("spacing", 0))
    columns = int(element.attrib.get("columns", 0))
    if not columns:
        # Files from before Tiled 0.15 leave it to be worked out.
        across = int(image.attrib["width"]) - 2 * margin + spacing
        columns = max(1, across // (width + spacing))
    return TilesetImage(
        path=_image_path(image, base_dir),
        tile_width=width,
        tile_height=height,
        columns=columns,
        margin=margin,
        spacing=spacing,
    )


def _parse_properties(element: ElementTree.Element) -> dict[str, Any]:
    """Read an element's `<properties>` child, applying Tiled's types.

    Args:
        element: Any element that may carry a `<properties>` child.

    Returns:
        The properties, or `{}` when there is no such child.
    """
    properties_el = element.find("properties")
    if properties_el is None:
        return {}
    result: dict[str, Any] = {}
    for prop in properties_el.findall("property"):
        name = prop.attrib["name"]
        raw_value = prop.attrib.get("value", prop.text or "")
        convert = _PROPERTY_CONVERTERS.get(prop.attrib.get("type", "string"), str)
        result[name] = convert(raw_value)
    return result


def _parse_layer(element: ElementTree.Element, look: _Group) -> TileLayer:
    """Decode one `<layer>` into a dense grid of tile ids.

    An infinite map's layer comes in chunks with no fixed extent; its grid
    is the smallest that holds them all, and starts where they start.

    Args:
        element: The `<layer>` element.
        look: How it is drawn, its groups' settings included.

    Returns:
        The layer.

    Raises:
        ValueError: The encoding or compression is not supported, or the
            decoded data is not `width * height` tiles.
    """
    name = element.attrib.get("name", "?")
    data_el = element.find("data")
    if data_el is None:
        raise ValueError(f"layer '{name}' has no <data> element")

    chunks = data_el.findall("chunk")
    if chunks:
        blocks = [_read_block(chunk, data_el, name) for chunk in chunks]
    elif element.attrib.get("width", "0") == "0" or not (
        data_el.text or data_el.findall("tile")
    ):
        blocks = []
    else:
        blocks = [_read_block(element, data_el, name, data_el)]

    left = min((x for x, _, _, _ in blocks), default=0)
    top = min((y for _, y, _, _ in blocks), default=0)
    if chunks:
        width = max(x + w for x, _, w, _ in blocks) - left
        height = max(y + len(gids) // w for _, y, w, gids in blocks) - top
    else:
        width = int(element.attrib["width"])
        height = int(element.attrib["height"])

    tiles = [[EMPTY_GID] * width for _ in range(height)]
    orientations: dict[Cell, int] = {}
    for x, y, across, gids in blocks:
        for row in range(len(gids) // across):
            run = gids[row * across : (row + 1) * across]
            at = y - top + row
            tiles[at][x - left : x - left + across] = [
                gid & GID_FLAG_MASK for gid in run
            ]
            for column, gid in enumerate(run):
                if gid > GID_FLAG_MASK:
                    orientations[x + column, y + row] = (gid >> _ORIENTATION_SHIFT) & 7

    return TileLayer(
        width,
        height,
        tiles,
        orientations=orientations,
        origin=(left, top),
        visible=look.visible,
        opacity=look.opacity,
        offset=look.offset,
        parallax=look.parallax,
        tint=look.tint,
        properties=_parse_properties(element),
    )


def _read_block(
    extent: ElementTree.Element,
    data_el: ElementTree.Element,
    layer_name: str,
    source: ElementTree.Element | None = None,
) -> tuple[int, int, int, list[int]]:
    """Decode a layer's only block of tiles, or one chunk of it.

    Args:
        extent: The element giving the block's place and size.
        data_el: The `<data>` element, which says how it is encoded.
        layer_name: Used only in error messages.
        source: The element holding the tiles. Defaults to `extent`.

    Returns:
        The block's column, row, width and gids, orientation flags included.

    Raises:
        ValueError: The data is not `width * height` tiles.
    """
    width, height = int(extent.attrib["width"]), int(extent.attrib["height"])
    gids = _decode_layer_data(extent if source is None else source, data_el, layer_name)
    if len(gids) != width * height:
        raise ValueError(
            f"layer '{layer_name}' decoded to {len(gids)} tiles, but its size is "
            f"{width}x{height} = {width * height}"
        )
    return int(extent.attrib.get("x", 0)), int(extent.attrib.get("y", 0)), width, gids


def _decode_layer_data(
    block: ElementTree.Element, data_el: ElementTree.Element, layer_name: str
) -> list[int]:
    """Turn a `<data>` or `<chunk>` element into a flat list of gids.

    Args:
        block: The element holding the tiles.
        data_el: The `<data>` element, which carries the encoding.
        layer_name: Used only in error messages.

    Returns:
        Gids in row-major order, orientation flags included.

    Raises:
        ValueError: The encoding or compression is not supported.
    """
    encoding = data_el.attrib.get("encoding")

    if encoding == "csv":
        return [int(value) for value in (block.text or "").split(",") if value.strip()]
    if encoding == "base64":
        return _decode_base64(
            block.text or "", data_el.attrib.get("compression"), layer_name
        )
    if encoding is None:
        # Tiled's original format: one <tile> element per cell. Verbose,
        # still written by older tools, and trivial to read.
        return [int(tile.attrib.get("gid", 0)) for tile in block.findall("tile")]
    raise ValueError(
        f"layer '{layer_name}' uses encoding '{encoding}', which is not "
        f"supported (use csv, base64, or no encoding)"
    )


def _decode_base64(text: str, compression: str | None, layer_name: str) -> list[int]:
    """Decode base64 layer data, decompressing it if Tiled compressed it.

    Args:
        text: The encoded data.
        compression: What Tiled compressed it with, if anything.
        layer_name: Used only in error messages.

    Returns:
        The gids, orientation flags included.

    Raises:
        ValueError: The compression is not supported, or the payload is
            not a whole number of 32-bit tile ids.
    """
    payload = base64.b64decode(text.strip())
    if compression:
        decompress = _DECOMPRESSORS.get(compression)
        if decompress is None:
            raise ValueError(
                f"layer '{layer_name}' uses '{compression}' compression, which "
                f"is not supported. gzip and zlib are; zstd needs a dependency "
                f"outside the standard library."
            )
        payload = decompress(payload)

    if len(payload) % 4:
        raise ValueError(
            f"layer '{layer_name}' decoded to {len(payload)} bytes, which is "
            f"not a whole number of 32-bit tile ids"
        )
    # Little-endian and unsigned, as the format specifies.
    return list(struct.unpack(f"<{len(payload) // 4}I", payload))


def _parse_object_layer(element: ElementTree.Element, look: _Group) -> ObjectLayer:
    """Build an `ObjectLayer` from an `<objectgroup>`.

    Args:
        element: The `<objectgroup>` element.
        look: Its groups' settings and its own. Its offset is added to the
            objects' positions, which are the map's.

    Returns:
        The layer, objects in file order.
    """
    return ObjectLayer(
        name=element.attrib.get("name", ""),
        objects=tuple(
            _parse_object(el, look.offset) for el in element.findall("object")
        ),
        visible=look.visible,
        properties=_parse_properties(element),
    )


def _parse_object(
    element: ElementTree.Element, offset: Vector2 = Vector2(0, 0)
) -> MapObject:
    """Build a `MapObject` from an `<object>`.

    Args:
        element: The `<object>` element.
        offset: Added to its position.

    Returns:
        The object, with its shape resolved from the child element that
        describes it.
    """
    shape = ObjectShape.RECTANGLE
    points: tuple[tuple[float, float], ...] = ()
    gid: int | None = None

    if "gid" in element.attrib:
        shape = ObjectShape.TILE
        gid = int(element.attrib["gid"]) & GID_FLAG_MASK
    elif element.find("point") is not None:
        shape = ObjectShape.POINT
    elif element.find("ellipse") is not None:
        shape = ObjectShape.ELLIPSE
    else:
        for tag, kind in (
            ("polygon", ObjectShape.POLYGON),
            ("polyline", ObjectShape.POLYLINE),
        ):
            child = element.find(tag)
            if child is not None:
                shape = kind
                points = _parse_points(child.attrib.get("points", ""))
                break

    return MapObject(
        id=int(element.attrib.get("id", 0)),
        # Tiled 1.9 renamed `type` to `class`; both appear in the wild,
        # and a file written by either should mean the same thing here.
        name=element.attrib.get("name", ""),
        type=element.attrib.get("type", element.attrib.get("class", "")),
        x=float(element.attrib.get("x", 0.0)) + offset.x,
        y=float(element.attrib.get("y", 0.0)) + offset.y,
        width=float(element.attrib.get("width", 0.0)),
        height=float(element.attrib.get("height", 0.0)),
        rotation=float(element.attrib.get("rotation", 0.0)),
        gid=gid,
        visible=element.attrib.get("visible", "1") != "0",
        shape=shape,
        points=points,
        properties=_parse_properties(element),
    )


def _parse_points(raw: str) -> tuple[tuple[float, float], ...]:
    """Parse Tiled's `"x,y x,y x,y"` point list.

    Args:
        raw: The `points` attribute's value.

    Returns:
        The vertices, relative to the object's position as Tiled stores
        them.
    """
    vertices = []
    for pair in raw.split():
        x_text, _, y_text = pair.partition(",")
        vertices.append((float(x_text), float(y_text)))
    return tuple(vertices)
