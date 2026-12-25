"""Light source components for 2D dynamic lighting.

This module provides components for creating dynamic lights that
affect the scene through the lighting render pass.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto

from pyguara.common.types import Color, Vector2
from pyguara.ecs.component import BaseComponent


class LightType(Enum):
    """Types of 2D lights."""

    POINT = auto()  # Radial light from a point
    DIRECTIONAL = auto()  # Parallel rays (sun, moon): the whole screen, evenly
    SPOT = auto()  # Cone-shaped light


@dataclass(slots=True)
class LightSource(BaseComponent):
    """A dynamic light that illuminates the scene.

    Lights are rendered to a separate light map which is then
    composited with the world to create the final lit image.

    Attributes:
        color: RGB color of the light.
        radius: Maximum distance the light reaches (in world units). A
            directional light, which reaches everywhere, does not read it.
        intensity: Brightness multiplier (0.0-1.0, can go higher for HDR).
        falloff: Attenuation curve exponent (1.0 = linear, 2.0 = quadratic).
        light_type: The type of light (point, directional, spot).
        enabled: Whether this light is currently active.
        shadows: Whether a `LightOccluder` blocks it. A directional light,
            which has no position, is never blocked.
        shadow_softness: How wide the light itself is, in world units: the
            wider, the softer the edges of its shadows. 0 is a hard edge.
    """

    color: Color = field(default_factory=lambda: Color(255, 255, 255))
    radius: float = 100.0
    intensity: float = 1.0
    falloff: float = 2.0  # Quadratic falloff by default

    # Light type and settings
    light_type: LightType = LightType.POINT

    # Spot light specific (angle in degrees)
    spot_angle: float = 45.0
    spot_direction: float = 0.0  # Angle in degrees from right

    # State
    enabled: bool = True

    # Shadows
    shadows: bool = True
    shadow_softness: float = 4.0

    # Flicker effect (optional)
    flicker_enabled: bool = False
    flicker_speed: float = 10.0  # Hz
    flicker_intensity: float = 0.1  # How much intensity varies

    def __post_init__(self) -> None:
        """Initialise the BaseComponent state the dataclass `__init__` skips.

        Calls the base explicitly rather than via `super()`: with
        `slots=True` the decorator returns a *new* class, and a
        zero-argument `super()` still resolves against the discarded
        original, raising TypeError on every instantiation.
        """
        BaseComponent.__init__(self)


@dataclass(slots=True)
class LightOccluder(BaseComponent):
    """Something light does not go through: it casts shadows.

    With no `points` it is the shape of the entity's solid colliders, so on a
    map with `TileCollision` it makes every wall cast one. After changing a
    field, or a collider it follows, call
    `entity_manager.notify_component_changed()`. A light inside a closed
    outline is not blocked by it, so a lamp may be on the thing that blocks.

    Attributes:
        points: The outline around the entity, before its scale and
            rotation. Empty for the colliders'.
        closed: Whether the last point joins the first. An open one is a
            wall with no thickness.
        reach: How far light goes into a closed outline, in world units, so
            a wall is lit on the side that faces the light.
        enabled: Whether it blocks light.
    """

    points: list[Vector2] = field(default_factory=list)
    closed: bool = True
    reach: float = 8.0
    enabled: bool = True

    def __post_init__(self) -> None:
        """Initialise the BaseComponent state; see `LightSource`."""
        BaseComponent.__init__(self)


@dataclass(slots=True)
class AmbientLight(BaseComponent):
    """Global ambient lighting for the scene.

    Sets the base light level when no dynamic lights are present.
    Only one ambient light should be active per scene.

    Attributes:
        color: RGB color of the ambient light.
        intensity: Brightness multiplier (0.0 = pitch black, 1.0 = full bright).
    """

    color: Color = field(default_factory=lambda: Color(30, 30, 40))
    intensity: float = 0.3

    def __post_init__(self) -> None:
        """Initialise the BaseComponent state the dataclass `__init__` skips.

        Calls the base explicitly rather than via `super()`: with
        `slots=True` the decorator returns a *new* class, and a
        zero-argument `super()` still resolves against the discarded
        original, raising TypeError on every instantiation.
        """
        BaseComponent.__init__(self)
