"""What flies, and what the toad is."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum

from pyguara.common.types import Vector2
from pyguara.ecs.component import BaseComponent


class Kind(IntEnum):
    """How a spark in the night moves."""

    DRIFTING = 0
    SWAYING = 1
    HUNTING = 2
    FIREFLY = 3
    """Cooled by a croak. It flies to the toad, and is eaten."""


@dataclass
class Ember(BaseComponent):
    """One row of the night's table, and a component once it is caught.

    Attributes:
        position: Its place in the world.
        previous_position: Where it was at the last tick, to draw between.
        velocity: Pixels a second.
        kind: Which rule moves it.
        frame: Which image it shows.
        life: Seconds until it goes out.
        phase: Where in its sway it is, in radians.
    """

    position: Vector2
    previous_position: Vector2 = field(default_factory=Vector2.zero)
    velocity: Vector2 = field(default_factory=Vector2.zero)
    kind: Kind = Kind.DRIFTING
    frame: int = 0
    life: float = 12.0
    phase: float = 0.0

    def __post_init__(self) -> None:
        """Initialize base component state."""
        super().__init__()


@dataclass
class Toad(BaseComponent):
    """The player.

    Attributes:
        move: Where the keys, or the autopilot, send it. At most 1 long.
        wants_tongue: Whether to catch an ember this tick.
        croak: Seconds until the next croak.
        croaked: Seconds since the last one.
        eaten: Fireflies eaten.
        burns: Embers walked into.
    """

    move: Vector2 = field(default_factory=Vector2.zero)
    wants_tongue: bool = False
    croak: float = 1.0
    croaked: float = 1.0
    eaten: int = 0
    burns: int = 0

    def __post_init__(self) -> None:
        """Initialize base component state."""
        super().__init__()


@dataclass
class Caught(BaseComponent):
    """An ember on the toad's tongue, swung round it as a torch.

    Attributes:
        age: Seconds since it was caught.
    """

    age: float = 0.0

    def __post_init__(self) -> None:
        """Initialize base component state."""
        super().__init__()
