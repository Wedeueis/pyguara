"""Components that put a `Tilemap` into a scene."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from pyguara.ecs.component import BaseComponent
from pyguara.physics.types import CollisionLayer, PhysicsMaterial
from pyguara.tilemap.tilemap import Tilemap


@dataclass
class TilemapView(BaseComponent):
    """Draws a map with its top-left corner at the entity's `Transform`.

    `Scene.render` draws every visible tile layer, in the map's order. A
    tile layer goes to another render layer, in front of the player say,
    through `layers` or a `render_layer` property set in the map editor.

    Attributes:
        tilemap: The map.
        layer: The render layer its tile layers are drawn on.
        z_index: Their depth there. By default behind an ordinary sprite.
        layers: The render layer of a tile layer drawn elsewhere, by name.
        visible: Whether to draw it.
        elapsed: Seconds its animated tiles have been running.
    """

    tilemap: Tilemap
    layer: int = 0
    z_index: float = -1.0
    layers: Mapping[str, int] = field(default_factory=dict)
    visible: bool = True
    elapsed: float = 0.0

    def __post_init__(self) -> None:
        """Initialize base component state."""
        super().__init__()


@dataclass
class TileCollision(BaseComponent):
    """Makes a drawn map's solid tiles a static body, and keeps it current.

    Beside a `TilemapView`. A tile blocks where its `solid` property is
    set, lands a body from above where `one_way` is, and otherwise by the
    shapes drawn on it in the map editor, which is how a slope is made.
    The body follows a tile changed with `TileLayer.set_tile`, a layer moved
    by its `offset`, and the fields here.

    Attributes:
        layers: The tile layers that collide, by name. None is all of them.
        material: Friction and bounce of the ground.
        collision_layer: What the ground is and what it collides with.
    """

    layers: tuple[str, ...] | None = None
    material: PhysicsMaterial = field(default_factory=PhysicsMaterial)
    collision_layer: CollisionLayer = field(default_factory=CollisionLayer)

    # What the body was last built from.
    _built: tuple[object, ...] | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        """Initialize base component state."""
        super().__init__()
