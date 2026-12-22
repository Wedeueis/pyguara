"""Sprite component module."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pyguara.common.types import Color, Vector2
from pyguara.ecs.component import BaseComponent
from pyguara.resources.types import Texture

if TYPE_CHECKING:
    pass


@dataclass
class Sprite(BaseComponent):
    """A visual component representing a 2D image in the world.

    `Scene.render` draws it at its entity's `Transform`, turned and scaled
    as the transform is in the world, with `position`, `rotation` (degrees)
    and `scale` applied on top. Without a `Transform` those three are the
    sprite's own place in the world.

    Attributes:
        texture: The image; `Atlas.image` gives one of an atlas's.
        anchor: The point of the image that sits on that place, and that it
            turns about: `(0.5, 0.5)` is the centre, as for a collider,
            `(0.5, 1)` the feet, `(0, 0)` the top-left corner.
        additive: Add to what is drawn already instead of covering it.
    """

    texture: Texture
    layer: int = 0  # 0=Background, 10=Main, 100=UI
    z_index: int = 0  # Manual depth within the layer; ignored when y_sort
    visible: bool = True

    # 2.5D depth. With `y_sort`, the submitted *world* Y decides depth
    # within the layer instead of `z_index`, so a character walking down
    # past a tree ends up in front of it without anyone maintaining a
    # z_index by hand -- which is the only workable answer once things move.
    y_sort: bool = False

    # Added to that world Y before comparing. The depth of a sprite is its
    # contact point with the ground, not its centre: without this a tall
    # tree whose centre sits above a short character's centre draws behind
    # the character even while the character stands in front of its trunk.
    # Usually half the sprite's height.
    sort_offset: float = 0.0

    # Coarse override, compared before depth within the layer. What a
    # "sorting group" is for: a player and the sword they are holding must
    # stay together relative to the scenery however their own Y values
    # compare, so both carry the group and sort as one unit.
    sort_group: int = 0
    flip_x: bool = False
    flip_y: bool = False

    # Batching optimization hint
    is_static: bool = False

    # Protocol compliance for Renderable (required for rendering)
    position: Vector2 = field(default_factory=Vector2.zero)  # Position or offset
    rotation: float = 0.0  # Rotation in degrees
    scale: Vector2 = field(default_factory=lambda: Vector2(1, 1))

    # Optional material for custom shaders/effects (None = default sprite shader)
    material: Any = None  # Type: Optional["Material"]

    # Multiplied into the texture at draw time. Opaque white (the default)
    # draws unmodified, and a batch of nothing but white sprites is marked
    # untinted so a backend can skip the work -- see
    # RenderBatch.colors_enabled. What "the work" is differs: Pygame tints
    # a copied surface per sprite, while the GL path carries the colour as
    # a per-instance vertex attribute it packs either way.
    color: Color = field(default_factory=lambda: Color(255, 255, 255, 255))

    anchor: Vector2 = field(default_factory=lambda: Vector2(0.5, 0.5))
    additive: bool = False

    def __post_init__(self) -> None:
        """Initialize the BaseComponent portion (entity backref)."""
        super().__init__()
