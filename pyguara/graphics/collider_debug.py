"""Draw physics colliders on top of the world, to see what the solver sees.

A sprite and the collider under it are separate pieces of data that nothing
forces to agree. When they disagree, the symptom is visual -- a character
that looks like it is standing inside the floor, or floating above it -- and
no amount of reading component values tells you which of the two is wrong.
This draws the colliders so the two can be compared directly.

It draws outlines only, through `IRenderer`, so it works on any backend and
needs no debug support from one.
"""

from __future__ import annotations

import itertools

from pyguara.common.components import Transform
from pyguara.common.types import Color, Vector2
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.graphics.protocols import IRenderer, UIRenderer
from pyguara.physics.bounds import collider_outline
from pyguara.physics.components import Collider, ExtraColliders, RigidBody
from pyguara.physics.types import BodyType, ShapeType

STATIC = Color(80, 220, 120)
DYNAMIC = Color(80, 200, 255)
KINEMATIC = Color(255, 180, 60)
SENSOR = Color(240, 230, 90)
ONE_WAY = Color(230, 120, 240)
GROUNDED = Color(120, 255, 120)
AIRBORNE = Color(255, 110, 110)


def colliders_of(entity: Entity) -> list[Collider]:
    """Return every collider an entity has, its `ExtraColliders` included."""
    found = [entity.get_component(Collider)] if entity.has_component(Collider) else []
    if entity.has_component(ExtraColliders):
        found.extend(entity.get_component(ExtraColliders).colliders)
    return found


def draw_outline(
    renderer: IRenderer | UIRenderer,
    points: list[Vector2],
    colour: Color,
    *,
    closed: bool = True,
) -> None:
    """Draw a one-pixel line through `points`.

    Args:
        renderer: Where to draw.
        points: The outline, in the renderer's coordinates.
        colour: Its colour.
        closed: Join the last point back to the first.
    """
    for start, end in itertools.pairwise(points):
        renderer.draw_line(start, end, colour, 1)
    if closed and len(points) > 2:
        renderer.draw_line(points[-1], points[0], colour, 1)


class ColliderDebugRenderer:
    """Draws collider outlines for every entity that has one.

    A platformer's ground and wall probes are drawn by
    `kits.platformer_movement`'s `PlatformerProbeDebugRenderer`; compose
    the two when debugging a platformer.

    Attributes:
        entity_manager: Source of entities to draw.
    """

    def __init__(self, entity_manager: EntityManager) -> None:
        """Store the entity source.

        Args:
            entity_manager: The manager to query each frame.
        """
        self._entity_manager = entity_manager

    def render(self, renderer: IRenderer, camera_offset: Vector2 | None = None) -> None:
        """Draw an outline for every collider.

        Args:
            renderer: Target renderer; only primitive draws are used.
            camera_offset: World-to-screen offset to subtract, matching
                whatever the scene applies to its own sprites.
        """
        offset = camera_offset if camera_offset is not None else Vector2.zero()

        for entity in self._entity_manager.get_entities_with(Transform, Collider):
            transform = entity.get_component(Transform)
            for shape in colliders_of(entity):
                colour = self._colour(entity, shape)
                outline = [p - offset for p in collider_outline(transform, shape)]
                closed = shape.shape_type is not ShapeType.SEGMENT
                draw_outline(renderer, outline, colour, closed=closed)

    @staticmethod
    def _colour(entity: Entity, collider: Collider) -> Color:
        """Pick a colour conveying what kind of collider this is."""
        if collider.is_sensor:
            return SENSOR
        if collider.one_way:
            return ONE_WAY
        if entity.has_component(RigidBody):
            body_type = entity.get_component(RigidBody).body_type
            if body_type == BodyType.DYNAMIC:
                return DYNAMIC
            if body_type == BodyType.KINEMATIC:
                return KINEMATIC
        return STATIC
