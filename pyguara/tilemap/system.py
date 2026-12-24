"""Keep the maps in a scene animated, and their collision up to date."""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import astuple

from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.log import get_logger
from pyguara.physics.components import Collider, ExtraColliders, RigidBody
from pyguara.physics.types import BodyType, ShapeType
from pyguara.tilemap.components import TileCollision, TilemapView
from pyguara.tilemap.layer import (
    EMPTY_GID,
    FLIP_DIAGONAL,
    FLIP_HORIZONTAL,
    FLIP_VERTICAL,
    TileLayer,
)
from pyguara.tilemap.objects import MapObject, ObjectShape
from pyguara.tilemap.tilemap import Tilemap

logger = get_logger(__name__)

_ELLIPSE_POINTS = 16


class TilemapSystem:
    """Runs animated tiles, and turns solid tiles into bodies.

    A `Scene` registers one. The physics system does the colliding; this
    gives a `TileCollision`'s entity its static `RigidBody` and shapes,
    again whenever the map or one of its tiles changes.
    """

    def __init__(self, entity_manager: EntityManager) -> None:
        """Watch the maps of one scene.

        Args:
            entity_manager: The scene's entities.
        """
        self._entities = entity_manager

    def update(self, dt: float) -> None:
        """Advance every map by a fixed step, and rebuild changed collision.

        Args:
            dt: Seconds since the last step.
        """
        for entity in self._entities.get_entities_with(TilemapView):
            entity.get_component(TilemapView).elapsed += dt
        for entity in list(self._entities.get_entities_with(TileCollision)):
            if entity.has_component(TilemapView):
                self._follow(entity)

    def _follow(self, entity: Entity) -> None:
        """Rebuild one map's body if what it was built from has changed."""
        tilemap = entity.get_component(TilemapView).tilemap
        collision = entity.get_component(TileCollision)
        current = (
            tilemap,
            collision.layers,
            tuple(
                (name, layer, layer.revision, tuple(layer.offset))
                for name, layer in tilemap.layers.items()
            ),
            collision.material,
            astuple(collision.collision_layer),
        )
        if collision._built == current:
            return
        collision._built = current

        colliders = tile_colliders(tilemap, collision.layers)
        for collider in colliders:
            collider.material = collision.material
            collider.layer = collision.collision_layer
        if entity.has_component(ExtraColliders):
            entity.get_component(ExtraColliders).colliders = colliders
            self._entities.notify_component_changed(entity.id, ExtraColliders)
        else:
            entity.add_component(ExtraColliders(colliders))
        if not entity.has_component(Transform):
            entity.add_component(Transform())
        if not entity.has_component(RigidBody):
            entity.add_component(RigidBody(body_type=BodyType.STATIC))


def tile_colliders(
    tilemap: Tilemap, layers: tuple[str, ...] | None = None
) -> list[Collider]:
    """Build the shapes a map's tiles collide with, from its top-left corner.

    Neighbouring solid tiles are merged into rectangles, so there are far
    fewer shapes than tiles and no seams for a character to catch on.

    Args:
        tilemap: The map.
        layers: The tile layers to use, by name. None is all of them.

    Returns:
        The colliders, their offsets measured from the map's corner. A
        layer's own offset is in them, as it is in what is drawn; parallax is
        not, since it moves the picture and not the ground.

    Raises:
        KeyError: If a named layer is not in the map.
    """
    colliders: list[Collider] = []
    size = (tilemap.tile_width, tilemap.tile_height)
    for name in tilemap.layers if layers is None else layers:
        layer = tilemap.layers[name]
        for one_way in (False, True):

            def blocks(gid: int, one_way: bool = one_way) -> bool:
                return _blocks(tilemap, gid, one_way)

            for rect in layer.merged_rects(blocks, size):
                colliders.append(
                    Collider(
                        dimensions=[float(rect.width), float(rect.height)],
                        offset=layer.offset
                        + Vector2(rect.x + rect.width / 2, rect.y + rect.height / 2),
                        one_way=one_way,
                    )
                )
        colliders.extend(_shaped(tilemap, layer))
    return colliders


def _blocks(tilemap: Tilemap, gid: int, one_way: bool) -> bool:
    """Whether a tile is a full block, solid from every side or only from above."""
    properties = tilemap.properties_for(gid)
    if properties.get("one_way"):
        return one_way
    return bool(properties.get("solid")) and not one_way


def _shaped(tilemap: Tilemap, layer: TileLayer) -> Iterator[Collider]:
    """Yield the colliders of tiles that collide by the shapes drawn on them."""
    left, top = layer.origin
    outlines: dict[tuple[int, int], list[list[Vector2]]] = {}
    for y in range(top, top + layer.height):
        for x in range(left, left + layer.width):
            gid = layer.get_tile((x, y))
            if gid == EMPTY_GID:
                continue
            key = gid, layer.orientation((x, y))
            if key not in outlines:
                outlines[key] = _tile_outlines(tilemap, *key)
            corner = layer.offset + Vector2(
                x * tilemap.tile_width, y * tilemap.tile_height
            )
            for points in outlines[key]:
                yield Collider(
                    shape_type=ShapeType.POLYGON, points=list(points), offset=corner
                )


def _tile_outlines(tilemap: Tilemap, gid: int, orientation: int) -> list[list[Vector2]]:
    """Return the outlines drawn on a tile, from its corner, mirrored as it is."""
    tileset = tilemap.tileset_for(gid)
    if tileset is None:
        return []
    local_id = gid - tileset.first_gid
    properties = tileset.properties_for(gid)
    if properties.get("solid") or properties.get("one_way"):
        return []
    found: list[list[Vector2]] = []
    for shape in tileset.shapes.get(local_id, ()):
        points = _outline(shape)
        if len(points) < 3:
            logger.warning(
                f"tileset '{tileset.name}', tile {local_id}: a "
                f"{shape.shape.value} encloses nothing, so it does not collide"
            )
            continue
        found.append([_turn(tilemap, point, orientation) for point in points])
    return found


def _outline(shape: MapObject) -> list[Vector2]:
    """Return the outline of a shape drawn on a tile."""
    if shape.shape is ObjectShape.POLYGON:
        local = [Vector2(x, y) for x, y in shape.points]
    elif shape.shape is ObjectShape.ELLIPSE:
        half = Vector2(shape.width / 2, shape.height / 2)
        local = [
            Vector2(
                half.x + half.x * math.cos(math.tau * i / _ELLIPSE_POINTS),
                half.y + half.y * math.sin(math.tau * i / _ELLIPSE_POINTS),
            )
            for i in range(_ELLIPSE_POINTS)
        ]
    elif shape.shape is ObjectShape.RECTANGLE and shape.width and shape.height:
        local = [
            Vector2(0, 0),
            Vector2(shape.width, 0),
            Vector2(shape.width, shape.height),
            Vector2(0, shape.height),
        ]
    else:
        return []
    at, angle = Vector2(shape.x, shape.y), math.radians(shape.rotation)
    return [at + point.rotated(angle) for point in local]


def _turn(tilemap: Tilemap, point: Vector2, orientation: int) -> Vector2:
    """Mirror a point of a tile the way the tile itself is mirrored."""
    x, y = point
    if orientation & FLIP_DIAGONAL:
        x, y = y, x
    if orientation & FLIP_HORIZONTAL:
        x = tilemap.tile_width - x
    if orientation & FLIP_VERTICAL:
        y = tilemap.tile_height - y
    return Vector2(x, y)
