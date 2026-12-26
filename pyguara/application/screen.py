"""Where the game's picture is in its window, and what that does to the mouse."""

import dataclasses
import math

from pyguara.config.types import WindowConfig
from pyguara.events.input import MouseButtonEvent, MouseMotionEvent
from pyguara.graphics.pipeline.viewport import Viewport


def render_target(
    display: WindowConfig, width: int, height: int
) -> tuple[tuple[int, int], tuple[int, int, int, int]]:
    """Return what the game renders at, and where that lands.

    With `display.keep_aspect` the game renders at the configured resolution
    whatever the window's size, and the result is scaled into the largest
    rectangle of that shape the window holds; the rest is bars. Every player
    sees the same framing. Without it the game fills the window, and a wider
    one shows more world.

    Args:
        display: The display settings.
        width: The window width in pixels.
        height: The window height in pixels.

    Returns:
        `((render_width, render_height), (x, y, width, height))`.
    """
    if not display.keep_aspect:
        return ((width, height), (0, 0, width, height))

    design = (max(int(display.screen_width), 1), max(int(display.screen_height), 1))
    fit = Viewport.create_best_fit(width, height, design[0] / design[1])
    if fit.width <= 0 or fit.height <= 0:
        return (design, (0, 0, width, height))
    return (design, (fit.x, fit.y, fit.width, fit.height))


def in_game_pixels(
    event: object, area: tuple[int, int, int, int], render: tuple[int, int]
) -> object:
    """Move a mouse event from window pixels into the game's own.

    The game's UI is laid out in render pixels, which a letterbox scales into
    part of the window. A cursor over a bar lands outside the game rather than
    on its edge.

    Args:
        event: Any engine event; only mouse buttons and motion change.
        area: Where the picture is in the window: `(x, y, width, height)`.
        render: The size the game renders at.

    Returns:
        The event, or a copy with its position in render pixels.
    """
    if not isinstance(event, (MouseButtonEvent, MouseMotionEvent)):
        return event
    x, y, width, height = area
    if area == (0, 0, *render):
        return event
    scale_x, scale_y = render[0] / width, render[1] / height
    game_x = math.floor((event.x - x) * scale_x)
    game_y = math.floor((event.y - y) * scale_y)
    if isinstance(event, MouseMotionEvent):
        return dataclasses.replace(
            event,
            x=game_x,
            y=game_y,
            rel_x=round(event.rel_x * scale_x),
            rel_y=round(event.rel_y * scale_y),
        )
    return dataclasses.replace(event, x=game_x, y=game_y)
