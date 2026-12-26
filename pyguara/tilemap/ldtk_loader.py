"""Load an LDtk (`.ldtk`) project into the same `Tilemap` the Tiled loader builds.

- A file holds many levels: `load_ldtk` returns one `Tilemap` for each.
- Tile ids are per tileset there; here the tilesets are laid end to end.
- Tiles stacked on one cell go to further layers, named with a number.
- An IntGrid layer gets a synthetic tileset. The tiles its rules paint
  are a layer of their own, `<name> tiles`.

Level backgrounds and entity references between levels are not read.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from pyguara import assets
from pyguara.common.grid import Cell
from pyguara.common.types import Color, Vector2
from pyguara.log import get_logger
from pyguara.tilemap.layer import (
    EMPTY_GID,
    FLIP_HORIZONTAL,
    FLIP_VERTICAL,
    TileLayer,
)
from pyguara.tilemap.objects import MapObject, ObjectLayer, ObjectShape
from pyguara.tilemap.tilemap import Tilemap
from pyguara.tilemap.tileset import Tileset, TilesetImage

logger = get_logger(__name__)

__all__ = ["load_ldtk", "load_ldtk_level"]

_TILE_LAYER_TYPES = {"Tiles", "AutoLayer", "IntGrid"}


def load_ldtk(
    path: str | Path,
    *,
    solid_int_grid_values: Iterable[str] = (),
) -> dict[str, Tilemap]:
    """Parse an `.ldtk` project into one `Tilemap` per level.

    Args:
        path: Path to the `.ldtk` file. Levels saved to separate files
            (`.ldtkl`, LDtk's "Save levels to separate files" option) are
            resolved relative to it.
        solid_int_grid_values: Identifiers of IntGrid values that should
            count as solid, so `Tilemap.collision_rects` works on an
            IntGrid layer. There is no default: LDtk gives an IntGrid
            value a name and a colour, and nothing says which one blocks
            movement.

    Returns:
        One `Tilemap` per level, keyed by the level's identifier, in file
        order. Each carries every tile and IntGrid layer as a
        `TileLayer`, every entity layer as an `ObjectLayer`, and the
        project's tilesets with synthesised gid ranges.

    Raises:
        ValueError: The file is not an LDtk project, a level's layers
            disagree about grid size, or a level references a separate
            file that is not there.
    """
    project = _Project(path, solid_int_grid_values)
    return {name: project.build(name) for name in project.levels}


def load_ldtk_level(
    path: str | Path,
    identifier: str,
    *,
    solid_int_grid_values: Iterable[str] = (),
) -> Tilemap:
    """Parse one named level out of an `.ldtk` project.

    Of levels saved to separate files, only the one asked for is read.

    Args:
        path: Path to the `.ldtk` file.
        identifier: The level's LDtk identifier.
        solid_int_grid_values: As `load_ldtk`.

    Returns:
        That level's `Tilemap`.

    Raises:
        KeyError: No level of that name, with the available names listed.
        ValueError: As `load_ldtk`, of this level.
    """
    project = _Project(path, solid_int_grid_values)
    if identifier not in project.levels:
        raise KeyError(
            f"no level '{identifier}' in {path}; it has: "
            f"{', '.join(sorted(project.levels)) or '(none)'}"
        )
    return project.build(identifier)


class _Project:
    """An `.ldtk` file, and what every level in it is built from."""

    def __init__(self, path: str | Path, solid_int_grid_values: Iterable[str]) -> None:
        """Read the project, and none of the levels saved beside it.

        Raises:
            ValueError: The file is not an LDtk project.
        """
        self.path = path
        self.file = Path(path)
        project = _read_json(self.file)
        if "levels" not in project and "worlds" not in project:
            raise ValueError(
                f"{self.file} does not look like an LDtk project: it has "
                f"neither a 'levels' nor a 'worlds' key"
            )
        # A project with several worlds keeps its levels in them.
        listed = list(project.get("levels", []))
        for world in project.get("worlds", []):
            listed.extend(world.get("levels", []))
        self.levels: dict[str, Mapping[str, Any]] = {
            level.get("identifier", f"Level_{index}"): level
            for index, level in enumerate(listed)
        }
        self.tilesets, self.tileset_gids = _build_tilesets(project, self.file.parent)
        self.int_grid_names = _int_grid_definitions(project)
        self.solid = set(solid_int_grid_values)

    def build(self, identifier: str) -> Tilemap:
        """Build one of `levels`."""
        return _build_level(
            _read_level(self.levels[identifier], self.file),
            self.tilesets,
            self.tileset_gids,
            self.int_grid_names,
            self.solid,
            f"{self.path}#{identifier}",
        )


def _read_json(path: Path) -> dict[str, Any]:
    """Read and parse one JSON file.

    Args:
        path: The file to read.

    Returns:
        Its parsed contents.

    Raises:
        ValueError: The file does not hold a JSON object.
    """
    data = json.loads(assets.read_text(path))
    if not isinstance(data, dict):
        raise ValueError(f"{path} holds {type(data).__name__}, not a JSON object")
    return data


def _read_level(level: Mapping[str, Any], project_path: Path) -> Mapping[str, Any]:
    """Return a level's contents, from its own file if it is saved to one.

    Args:
        level: The level as the project lists it.
        project_path: What the level's file is named relative to.

    Returns:
        The level dictionary.

    Raises:
        ValueError: The level's file is missing.
    """
    external = level.get("externalRelPath")
    if not external:
        return level
    external_path = Path(os.path.normpath(project_path.parent / external))
    if not assets.is_file(external_path):
        raise ValueError(
            f"level '{level.get('identifier')}' is saved to a separate file "
            f"'{external}', which does not exist at {external_path}"
        )
    return _read_json(external_path)


def _build_tilesets(
    project: Mapping[str, Any], base_dir: Path
) -> tuple[list[Tileset], dict[int, int]]:
    """Give every tileset definition a gid range, as Tiled would.

    LDtk addresses a tile as `(tilesetUid, t)` and has no global id
    space. `Tilemap` resolves properties through one, so the ranges are
    laid out here, end to end in definition order -- which is stable for
    a given project file, and that is all a gid needs to be.

    Args:
        project: The parsed `.ldtk` contents.
        base_dir: Where the project is, which images are named relative to.

    Returns:
        The tilesets, and a map from LDtk tileset uid to its `first_gid`.
    """
    definitions = project.get("defs", {}).get("tilesets", [])
    tilesets: list[Tileset] = []
    gids: dict[int, int] = {}

    # gid 0 is EMPTY_GID in `TileLayer`, so the first real tile is 1.
    next_gid = 1
    for definition in definitions:
        columns = int(definition.get("__cWid", 0))
        rows = int(definition.get("__cHei", 0))
        count = columns * rows
        uid = int(definition.get("uid", 0))
        gids[uid] = next_gid
        tilesets.append(
            Tileset(
                name=definition.get("identifier", f"tileset_{uid}"),
                first_gid=next_gid,
                tile_count=count,
                properties=_tile_custom_data(definition),
                image=_sheet(definition, columns, base_dir),
            )
        )
        next_gid += count
    return tilesets, gids


def _sheet(
    definition: Mapping[str, Any], columns: int, base_dir: Path
) -> TilesetImage | None:
    """Read a tileset definition's image, or None for LDtk's built-in icons."""
    source = definition.get("relPath")
    if not source:
        return None
    size = int(definition.get("tileGridSize", 0))
    return TilesetImage(
        path=Path(os.path.normpath(base_dir / source)).as_posix(),
        tile_width=size,
        tile_height=size,
        columns=columns,
        margin=int(definition.get("padding", 0)),
        spacing=int(definition.get("spacing", 0)),
    )


def _tile_custom_data(definition: Mapping[str, Any]) -> dict[int, dict[str, Any]]:
    """Read a tileset definition's per-tile custom data.

    LDtk gives a tile one free-text string. A string that parses as a
    JSON object is used as the tile's properties, so `{"solid": true}`
    works with `collision_rects`. Anything else is kept verbatim under
    `"data"`.

    Args:
        definition: One entry from `defs.tilesets`.

    Returns:
        Local tile id to properties.
    """
    result: dict[int, dict[str, Any]] = {}
    for entry in definition.get("customData", []):
        raw = entry.get("data", "")
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            result[int(entry["tileId"])] = parsed
        elif raw:
            result[int(entry["tileId"])] = {"data": raw}
    return result


def _int_grid_definitions(project: Mapping[str, Any]) -> dict[str, dict[int, str]]:
    """Map each IntGrid layer's name to its value names.

    The names live in the layer *definition*, not in the level, so a
    level's `intGridCsv` is a column of bare integers until this is
    joined onto it.

    Args:
        project: The parsed `.ldtk` contents.

    Returns:
        Layer identifier to `{value: identifier}`.
    """
    names: dict[str, dict[int, str]] = {}
    for definition in project.get("defs", {}).get("layers", []):
        if definition.get("type") != "IntGrid":
            continue
        names[definition.get("identifier", "")] = {
            int(value["value"]): value.get("identifier") or str(value["value"])
            for value in definition.get("intGridValues", [])
        }
    return names


def _build_level(
    level: Mapping[str, Any],
    tilesets: list[Tileset],
    tileset_gids: dict[int, int],
    int_grid_names: dict[str, dict[int, str]],
    solid: set[str],
    path: str,
) -> Tilemap:
    """Turn one LDtk level into a `Tilemap`.

    Args:
        level: The level dictionary.
        tilesets: The project's tilesets, already gid-ranged.
        tileset_gids: LDtk tileset uid to `first_gid`.
        int_grid_names: IntGrid layer identifier to value names.
        solid: IntGrid value identifiers that count as solid.
        path: What the level is loaded by: the file, `#`, and its name.

    Returns:
        The level.

    Raises:
        ValueError: The level has no layers with a grid size to take, or
            its layers disagree about one.
    """
    instances = list(level.get("layerInstances") or [])
    tile_size = _grid_size(level, instances)

    # LDtk orders layers front-to-back; reversing makes the iteration
    # order bottom-to-top, matching how Tiled writes a file and how
    # anything drawing them wants to walk them.
    tilemap = Tilemap(
        tile_size=tile_size,
        tilesets=tilesets,
        path=path,
        background=_color(level.get("__bgColor")),
    )

    # `tilemap.tilesets` and not a local list: `Tilemap.__init__` copies
    # what it is given, so a synthetic IntGrid tileset appended to the
    # list passed in would never reach the map -- every IntGrid value
    # would then resolve to no tileset and report no properties at all.
    for instance in reversed(instances):
        kind = instance.get("__type")
        name = instance.get("__identifier", "")
        if kind == "Entities":
            tilemap.add_object_layer(_entity_layer(instance))
        elif kind in _TILE_LAYER_TYPES:
            painted = name
            if instance.get("intGridCsv"):
                layer, synthetic = _int_grid_layer(
                    instance, int_grid_names, solid, tilemap.tilesets
                )
                tilemap.tilesets.append(synthetic)
                tilemap.add_layer(name, layer)
                painted = f"{name} tiles"
            for depth, layer in enumerate(_tile_layers(instance, tileset_gids)):
                if depth:
                    tilemap.add_layer(f"{painted} #{depth + 1}", layer)
                elif painted == name or _any_tile(layer):
                    tilemap.add_layer(painted, layer)
        else:
            logger.debug(f"ignoring LDtk layer '{name}' of type '{kind}'")
    return tilemap


def _grid_size(level: Mapping[str, Any], instances: list[Mapping[str, Any]]) -> int:
    """Return the one grid size every layer in the level agrees on.

    A `Tilemap` has one tile size for every layer, so a level whose layers
    use different grid sizes cannot be represented -- which LDtk does allow,
    and which would otherwise show up as a collision grid silently
    offset from the art.

    Args:
        level: The level dictionary.
        instances: Its layer instances.

    Returns:
        The grid size in pixels.

    Raises:
        ValueError: The layers disagree, or there are none to ask.
    """
    sizes = {int(i["__gridSize"]) for i in instances if "__gridSize" in i}
    if not sizes:
        raise ValueError(
            f"level '{level.get('identifier')}' has no layers with a grid size; "
            f"Tilemap needs one tile size"
        )
    if len(sizes) > 1:
        raise ValueError(
            f"level '{level.get('identifier')}' mixes grid sizes "
            f"{sorted(sizes)}; a Tilemap has one tile size, so the "
            f"layers would be drawn at different scales on one grid"
        )
    return sizes.pop()


def _color(raw: str | None) -> Color | None:
    """Read LDtk's `#rrggbb`, or None if there is none."""
    if not raw:
        return None
    red, green, blue = (int(raw[i : i + 2], 16) for i in (1, 3, 5))
    return Color(red, green, blue)


def _any_tile(layer: TileLayer) -> bool:
    """Report whether a layer has a tile anywhere."""
    return any(
        layer.get_tile((x, y)) != EMPTY_GID
        for y in range(layer.height)
        for x in range(layer.width)
    )


def _int_grid_layer(
    instance: Mapping[str, Any],
    int_grid_names: dict[str, dict[int, str]],
    solid: set[str],
    tilesets: list[Tileset],
) -> tuple[TileLayer, Tileset]:
    """Build a layer from an IntGrid's values, and the tileset naming them.

    Args:
        instance: The layer instance.
        int_grid_names: IntGrid layer identifier to value names.
        solid: IntGrid value identifiers that count as solid.
        tilesets: Existing tilesets, used to place the synthetic one after.

    Returns:
        The layer and its synthetic tileset, which has no picture.
    """
    width, height = int(instance.get("__cWid", 0)), int(instance.get("__cHei", 0))
    tiles = [[EMPTY_GID] * width for _ in range(height)]
    synthetic = _int_grid_tileset(instance, int_grid_names, solid, tilesets)
    for index, value in enumerate(instance["intGridCsv"]):
        x, y = index % width, index // width
        if value and y < height:
            tiles[y][x] = synthetic.first_gid + int(value)
    return TileLayer(width, height, tiles, **_look(instance)), synthetic


def _look(instance: Mapping[str, Any]) -> dict[str, Any]:
    """Read how a layer instance is drawn, as `TileLayer` arguments."""
    return {
        "visible": bool(instance.get("visible", True)),
        "opacity": float(instance.get("__opacity", 1.0)),
        "offset": _offset(instance),
    }


def _offset(instance: Mapping[str, Any]) -> Vector2:
    """Return where a layer instance is from the level's corner, in pixels."""
    return Vector2(
        int(instance.get("__pxTotalOffsetX", 0)),
        int(instance.get("__pxTotalOffsetY", 0)),
    )


def _tile_layers(
    instance: Mapping[str, Any], tileset_gids: dict[int, int]
) -> list[TileLayer]:
    """Build the layers a layer instance's painted tiles fill.

    Args:
        instance: The layer instance.
        tileset_gids: LDtk tileset uid to `first_gid`.

    Returns:
        One layer, and another for each further tile stacked on a cell.
    """
    width, height = int(instance.get("__cWid", 0)), int(instance.get("__cHei", 0))
    grid = int(instance.get("__gridSize", 1)) or 1
    first_gid = tileset_gids.get(int(instance.get("__tilesetDefUid") or -1))
    # `gridTiles` for what was painted by hand, `autoLayerTiles` for what the
    # layer's rules generated.
    placed = [
        *(instance.get("gridTiles") or []),
        *(instance.get("autoLayerTiles") or []),
    ]
    if placed and first_gid is None:
        logger.warning(
            f"LDtk layer '{instance.get('__identifier')}' places tiles but "
            f"names no tileset; its tiles are dropped"
        )
        placed = []

    grids: list[tuple[list[list[int]], dict[Cell, int]]] = [
        ([[EMPTY_GID] * width for _ in range(height)], {})
    ]
    for tile in placed:
        assert first_gid is not None
        px, py = tile.get("px", (0, 0))
        x, y = int(px) // grid, int(py) // grid
        if not (0 <= x < width and 0 <= y < height):
            continue
        depth = 0
        while grids[depth][0][y][x] != EMPTY_GID:
            depth += 1
            if depth == len(grids):
                grids.append(([[EMPTY_GID] * width for _ in range(height)], {}))
        tiles, orientations = grids[depth]
        tiles[y][x] = first_gid + int(tile.get("t", 0))
        flip = int(tile.get("f", 0))
        if flip:
            orientations[x, y] = (FLIP_HORIZONTAL if flip & 1 else 0) | (
                FLIP_VERTICAL if flip & 2 else 0
            )
    return [
        TileLayer(
            width,
            height,
            tiles,
            orientations=orientations,
            **_look(instance),
        )
        for tiles, orientations in grids
    ]


def _int_grid_tileset(
    instance: Mapping[str, Any],
    int_grid_names: dict[str, dict[int, str]],
    solid: set[str],
    tilesets: list[Tileset],
) -> Tileset:
    """Invent a `Tileset` so IntGrid values resolve like any other tile.

    An IntGrid layer has no tileset: it is a grid of small integers whose
    meaning lives in the layer definition. Giving it a gid range of its
    own is what lets `Tilemap.properties_for` and therefore
    `collision_rects` work on it without a second code path.

    `solid` is set from the caller's `solid_int_grid_values`, because
    LDtk records a value's name and colour and nothing that says whether
    it blocks.

    Args:
        instance: The IntGrid layer instance.
        int_grid_names: Layer identifier to value names.
        solid: Value identifiers that count as solid.
        tilesets: Existing tilesets, to place this one after.

    Returns:
        The synthetic tileset.
    """
    name = instance.get("__identifier", "")
    values = int_grid_names.get(name, {})
    highest = max(
        [*values, *(v for v in instance.get("intGridCsv", []) if v)], default=0
    )
    first_gid = max((t.first_gid + t.tile_count for t in tilesets), default=1)

    properties: dict[int, dict[str, Any]] = {}
    for value in range(1, int(highest) + 1):
        identifier = values.get(value, str(value))
        properties[value] = {
            "int_value": value,
            "identifier": identifier,
            "solid": identifier in solid,
        }
    return Tileset(
        name=f"{name} (IntGrid)",
        first_gid=first_gid,
        tile_count=int(highest) + 1,
        properties=properties,
    )


def _entity_layer(instance: Mapping[str, Any]) -> ObjectLayer:
    """Build an `ObjectLayer` from an LDtk entity layer.

    Args:
        instance: The layer instance.

    Returns:
        The layer, entities in file order.
    """
    offset = _offset(instance)
    return ObjectLayer(
        name=instance.get("__identifier", ""),
        objects=tuple(
            _entity(entity, index, offset)
            for index, entity in enumerate(instance.get("entityInstances") or [])
        ),
        visible=bool(instance.get("visible", True)),
    )


def _entity(entity: Mapping[str, Any], index: int, offset: Vector2) -> MapObject:
    """Build a `MapObject` from one LDtk entity instance.

    `px` is where the entity's pivot is, and `__pivot` where that is in its
    box, from 0 to 1. `MapObject.x` and `y` are the box's top left, as they
    are for a Tiled object.

    Args:
        entity: The entity instance.
        index: Position in the layer, used as an id when LDtk's `iid` is
            a string uuid rather than a number.
        offset: Where its layer is from the level's corner.

    Returns:
        The object.
    """
    px = entity.get("px", (0, 0))
    pivot = entity.get("__pivot", (0, 0))
    width = float(entity.get("width", 0))
    height = float(entity.get("height", 0))
    return MapObject(
        id=index,
        name=entity.get("__identifier", ""),
        type=entity.get("__identifier", ""),
        x=px[0] - pivot[0] * width + offset.x,
        y=px[1] - pivot[1] * height + offset.y,
        width=width,
        height=height,
        shape=ObjectShape.POINT if not width and not height else ObjectShape.RECTANGLE,
        properties=_fields(entity),
    )


def _fields(entity: Mapping[str, Any]) -> dict[str, Any]:
    """Flatten an entity's `fieldInstances` into a property map.

    LDtk has already resolved each field to a typed value in
    `__value` -- an `Int` arrives as an int, a `Point` as
    `{"cx": .., "cy": ..}` -- so there is nothing to convert, unlike
    Tiled's string attributes.

    Args:
        entity: The entity instance.

    Returns:
        Field identifier to value.
    """
    return {
        field["__identifier"]: field.get("__value")
        for field in entity.get("fieldInstances") or []
        if "__identifier" in field
    }
