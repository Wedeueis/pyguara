"""Module 2: the components.

Pure data containers. No logic allowed here!
"""

from dataclasses import dataclass

from pyguara.common.types import Color, Vector2
from pyguara.ecs.component import BaseComponent


@dataclass(slots=True)
class Transform(BaseComponent):
    """Where the middle of an entity is, in world space."""

    position: Vector2


@dataclass(slots=True)
class Sprite(BaseComponent):
    """What an entity looks like: a coloured rectangle, for now."""

    color: Color
    size: Vector2
