"""Event system: the dispatcher, its contracts, and the engine's own events.

Subscription is by type and matches subclasses, so subscribing to
`KeyboardEvent` receives both `KeyDownEvent` and `KeyUpEvent`.
"""

from pyguara.events.dispatcher import EventDispatcher, HandlerRecord
from pyguara.events.input import (
    KeyboardEvent,
    KeyDownEvent,
    KeyUpEvent,
    MouseButtonEvent,
    MouseMotionEvent,
    MouseWheelEvent,
    TextInputEvent,
)
from pyguara.events.lifecycle import ApplicationStartEvent, QuitEvent
from pyguara.events.protocols import Event, IEventDispatcher
from pyguara.events.resources import ResourceReloaded
from pyguara.events.types import ErrorHandlingStrategy, EventHandler
from pyguara.events.window import WindowFocusEvent, WindowResizeEvent

__all__ = [
    "ApplicationStartEvent",
    "ErrorHandlingStrategy",
    "Event",
    "EventDispatcher",
    "EventHandler",
    "HandlerRecord",
    "IEventDispatcher",
    "KeyDownEvent",
    "KeyUpEvent",
    "KeyboardEvent",
    "MouseMotionEvent",
    "QuitEvent",
    "WindowResizeEvent",
    "MouseButtonEvent",
    "MouseWheelEvent",
    "ResourceReloaded",
    "TextInputEvent",
    "WindowFocusEvent",
]
