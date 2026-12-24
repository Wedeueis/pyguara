"""Collect what blocks light, ready for the light pass."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

import numpy as np
import numpy.typing as npt

from pyguara.common.components import Transform, render_pose
from pyguara.common.types import Vector2
from pyguara.ecs.component import Component
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.graphics.lighting.components import LightOccluder

if TYPE_CHECKING:
    from pyguara.graphics.components.camera import Camera2D
    from pyguara.graphics.pipeline.viewport import Viewport

_Floats = npt.NDArray[np.float32]


class Outlines(NamedTuple):
    """Outlines on the screen, as `light_reach` takes them.

    Attributes:
        points: float32 rows of x, y.
        outlines: float32 rows of first point, point count, closed, reach.
    """

    points: _Floats
    outlines: _Floats


class _Shape:
    """One entity's outlines around itself, and where the entity is."""

    def __init__(self, entity: Entity, transform: Transform) -> None:
        self.transform = transform
        occluder = entity.get_component(LightOccluder)
        self.scaled = bool(occluder.points)
        found: list[tuple[list[Vector2], bool]]
        if occluder.points:
            found = [(occluder.points, occluder.closed)]
        else:
            found = _collider_outlines(entity)
        found = [(points, closed) for points, closed in found if len(points) > 1]
        self.points = np.array(
            [(p.x, p.y) for points, _ in found for p in points], dtype=np.float32
        ).reshape(-1, 2)
        # How far its points are from the entity.
        self.extent = float(np.hypot(*self.points.T).max()) if found else 0.0
        self.outlines = [
            (float(len(points)), float(closed), occluder.reach)
            for points, closed in found
        ]


def _collider_outlines(entity: Entity) -> list[tuple[list[Vector2], bool]]:
    """The outlines of an entity's solid colliders, around the entity."""
    from pyguara.physics.bounds import collider_outline
    from pyguara.physics.components import Collider, ExtraColliders
    from pyguara.physics.types import ShapeType

    colliders: list[Collider] = []
    if entity.has_component(Collider):
        colliders.append(entity.get_component(Collider))
    if entity.has_component(ExtraColliders):
        colliders.extend(entity.get_component(ExtraColliders).colliders)
    here = Transform()
    return [
        (collider_outline(here, c), c.shape_type is not ShapeType.SEGMENT)
        for c in colliders
        if not c.is_sensor and not c.one_way
    ]


class OccluderCollector:
    """Keeps every `LightOccluder`'s outline, and places them for a frame."""

    def __init__(self, entity_manager: EntityManager) -> None:
        """Watch a world for occluders.

        Args:
            entity_manager: The world.
        """
        from pyguara.physics.components import Collider, ExtraColliders

        self._entities = entity_manager
        self._known: dict[str, _Shape] = {}
        self._shapes: list[_Shape] = []
        self._points: _Floats = np.zeros((0, 2), dtype=np.float32)
        # The shape each point, and each outline, is of.
        self._owner: npt.NDArray[np.intp] = np.zeros(0, dtype=np.intp)
        self._outline_owner: npt.NDArray[np.intp] = np.zeros(0, dtype=np.intp)
        self._outlines: _Floats = np.zeros((0, 4), dtype=np.float32)
        for kind in (LightOccluder, Collider, ExtraColliders):
            entity_manager.subscribe_component_changed(kind, self._forget)
            entity_manager.subscribe_component_added(kind, self._forget)
            entity_manager.subscribe_component_removed(kind, self._forget)

    def _forget(self, entity: Entity, _component: Component) -> None:
        self._known.pop(entity.id, None)

    def update(self) -> None:
        """Find this tick's occluders, reusing the outline of each known one."""
        shapes: list[_Shape] = []
        live: dict[str, _Shape] = {}
        for entity in self._entities.get_entities_with(LightOccluder, Transform):
            if not entity.get_component(LightOccluder).enabled:
                continue
            transform = entity.get_component(Transform)
            shape = self._known.get(entity.id)
            if shape is None or shape.transform is not transform:
                shape = _Shape(entity, transform)
            live[entity.id] = shape
            if shape.outlines:
                shapes.append(shape)
        self._known = live
        if shapes == self._shapes:
            return
        self._shapes = shapes
        if not shapes:
            return
        self._points = np.concatenate([shape.points for shape in shapes])
        self._owner = np.repeat(
            np.arange(len(shapes)), [len(shape.points) for shape in shapes]
        )
        self._outline_owner = np.repeat(
            np.arange(len(shapes)), [len(shape.outlines) for shape in shapes]
        )
        # Point count, closed, reach; where each starts is worked out from the
        # counts of those that are drawn.
        self._outlines = np.array(
            [row for shape in shapes for row in shape.outlines], dtype=np.float32
        )

    def on_screen(
        self,
        camera: Camera2D,
        viewport: Viewport,
        alpha: float,
        within: tuple[float, float, float, float] | None = None,
    ) -> Outlines | None:
        """Place every outline as the camera shows it, or None without any.

        Args:
            camera: The camera drawing.
            viewport: Where it draws.
            alpha: Progress through the current tick.
            within: Leave out what is wholly outside this left, top, right
                and bottom, in screen pixels.
        """
        if not self._shapes:
            return None
        poses = []
        for shape in self._shapes:
            position, turned, scale = render_pose(shape.transform, alpha)
            wide, high = (scale.x, scale.y) if shape.scaled else (1.0, 1.0)
            poses.append((position.x, position.y, turned, wide, high, shape.extent))
        x, y, turn, scale_x, scale_y, extent = np.array(poses, dtype=np.float64).T
        offset = camera.screen_offset(viewport)
        x, y = x * camera.zoom + offset.x, y * camera.zoom + offset.y
        if camera.rotation:
            pivot = viewport.center_vec
            cos_view, sin_view = np.cos(-camera.rotation), np.sin(-camera.rotation)
            from_x, from_y = x - pivot.x, y - pivot.y
            x = pivot.x + from_x * cos_view - from_y * sin_view
            y = pivot.y + from_x * sin_view + from_y * cos_view
            turn = turn - camera.rotation

        owner, points, rows = self._owner, self._points, self._outlines
        if within is not None:
            left, top, right, bottom = within
            far = extent * np.maximum(abs(scale_x), abs(scale_y)) * camera.zoom
            near = (
                (x + far > left)
                & (x - far < right)
                & (y + far > top)
                & (y - far < bottom)
            )
            if not near.any():
                return None
            if not near.all():
                of_near = near[owner]
                owner, points = owner[of_near], points[of_near]
                rows = rows[near[self._outline_owner]]
        cos, sin = np.cos(turn) * camera.zoom, np.sin(turn) * camera.zoom
        local_x, local_y = points[:, 0] * scale_x[owner], points[:, 1] * scale_y[owner]
        cos, sin = cos[owner], sin[owner]
        placed = np.empty((len(points), 2), dtype=np.float32)
        placed[:, 0] = x[owner] + local_x * cos - local_y * sin
        placed[:, 1] = y[owner] + local_x * sin + local_y * cos
        outlines = np.empty((len(rows), 4), dtype=np.float32)
        outlines[:, 0] = np.cumsum(rows[:, 0]) - rows[:, 0]
        outlines[:, 1:] = rows
        outlines[:, 3] *= camera.zoom
        return Outlines(placed, outlines)
