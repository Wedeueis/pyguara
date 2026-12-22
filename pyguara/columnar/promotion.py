"""Turning one row of a table into an entity, and back."""

from __future__ import annotations

from typing import Any

from pyguara.columnar.table import PREVIOUS
from pyguara.columnar.view import TableView
from pyguara.common.components import Transform
from pyguara.common.types import Color, Vector2
from pyguara.ecs.component import BaseComponent
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.graphics.components.sprite import Sprite


def promote(view: TableView, row_id: int, entity_manager: EntityManager) -> Entity:
    """Turn a row into an entity, and remove it from its table.

    For the one that needs what an entity can have: a body, an animation, a
    mind of its own. It gets a `Transform` where the row was, a `Sprite` that
    looks as the row did, and the row itself as a component, which is why its
    dataclass has to be a `BaseComponent`. `adopt` turns it back.

    Raises:
        KeyError: If the row was removed.
        TypeError: If the table's rows are not components.
        ValueError: If the row shows a region of an atlas, which a `Sprite`
            cannot. The row is left where it is.
    """
    table = view.table
    if not issubclass(table.row_type, BaseComponent):
        raise TypeError(
            f"{table.row_type.__name__} is not a BaseComponent, so an entity "
            f"cannot hold it. Make it one, or use `table.pop()` and build the "
            f"entity yourself"
        )
    row: Any = table.get(row_id)
    texture = view.frames[getattr(row, "frame", 0)]
    if isinstance(texture, tuple):
        raise ValueError(
            f"row {row_id} shows the region {texture[1].name!r} of an atlas, and "
            f"a Sprite shows whole textures. Use `table.pop()` and draw the "
            f"entity yourself"
        )
    scale = getattr(row, "scale", 1.0)
    if not isinstance(scale, Vector2):
        scale = Vector2(scale, scale)

    transform = Transform(
        position=row.position,
        rotation=getattr(row, "rotation", 0.0),
        interpolate=PREVIOUS in table,
    )
    if PREVIOUS in table:
        transform.previous_position = getattr(row, PREVIOUS)
    entity = entity_manager.create_entity()
    entity.add_component(transform)
    entity.add_component(
        Sprite(
            texture=texture,
            layer=view.layer,
            z_index=view.z_index,  # type: ignore[arg-type]
            sort_group=view.sort_group,
            y_sort=view.y_sort,
            visible=view.visible and getattr(row, "visible", True),
            flip_x=getattr(row, "flip_x", False),
            flip_y=getattr(row, "flip_y", False),
            scale=Vector2(view.scale.x * scale.x, view.scale.y * scale.y),
            color=getattr(row, "color", Color(255, 255, 255, 255)),
            material=view.material,
            additive=view.additive,
        )
    )
    entity.add_component(row)
    table.remove([table.row(row_id)])
    return entity


def adopt(view: TableView, entity_manager: EntityManager, entity_id: str) -> int:
    """Turn an entity into a row of the table, and remove the entity.

    The row is the entity's component of the table's type, at the position
    and rotation of its `Transform`. Nothing else about it is kept.

    Returns:
        The new row's id.

    Raises:
        KeyError: If there is no such entity, or it lacks a `Transform` or a
            component of the table's type.
    """
    table = view.table
    entity = entity_manager.get_entity(entity_id)
    if entity is None:
        raise KeyError(f"no entity {entity_id!r} to adopt")
    for needed in (Transform, table.row_type):
        if not entity.has_component(needed):
            raise KeyError(f"entity {entity_id!r} has no {needed.__name__}")
    transform = entity.get_component(Transform)
    row = entity.get_component(table.row_type)
    values = {name: getattr(row, name) for name in table.fields}
    values["position"] = transform.world_position
    if PREVIOUS in table:
        values[PREVIOUS] = transform.world_position
    if "rotation" in table:
        values["rotation"] = transform.world_rotation
    row_id = int(table.spawn(1, **values)[0])
    entity_manager.remove_entity(entity_id)
    return row_id
