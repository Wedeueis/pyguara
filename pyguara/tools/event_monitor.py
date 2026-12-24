"""Real-time event logging tool."""

import time
from collections import deque
from typing import Any

from pyguara.common.types import Color, Rect, Vector2
from pyguara.di.container import DIContainer
from pyguara.events.dispatcher import EventDispatcher
from pyguara.events.lifecycle import QuitEvent
from pyguara.graphics.protocols import UIRenderer

# Events to monitor
from pyguara.input.events import OnActionEvent, OnRawKeyEvent
from pyguara.tools.base import Tool
from pyguara.ui.manager import UIManager

_MARGIN = 10
_PANEL_WIDTH, _PANEL_HEIGHT = 400, 200
_TITLE_HEIGHT, _LINE_HEIGHT = 35, 16


class EventMonitor(Tool):
    """Logs the last events processed by the engine, as many as fit its panel.

    The panel sits in the bottom left corner of what the UI is laid out for.
    """

    def __init__(self, container: DIContainer) -> None:
        """Initialize the event monitor."""
        super().__init__("event_monitor", container)
        self._dispatcher = container.get(EventDispatcher)
        self._log: deque[str] = deque(
            maxlen=(_PANEL_HEIGHT - _TITLE_HEIGHT) // _LINE_HEIGHT
        )

        # Subscribe to interesting events. The (type, handler) pairs are kept
        # so on_removed() can undo every one -- an EventMonitor that is
        # unregistered must stop receiving events, not keep appending to a
        # log nobody renders. (MouseMotion omitted to avoid spamming.)
        self._subscriptions: list[tuple[type, Any]] = [
            (OnRawKeyEvent, self._on_key_down),
            (OnActionEvent, self._on_action),
            (QuitEvent, self._on_quit),
        ]
        self._dispatcher.subscribe(
            OnRawKeyEvent, self._on_key_down, filter_func=lambda e: e.is_down
        )
        self._dispatcher.subscribe(OnActionEvent, self._on_action)
        self._dispatcher.subscribe(QuitEvent, self._on_quit)

    def on_removed(self) -> None:
        """Drop every dispatcher subscription this monitor made."""
        for event_type, handler in self._subscriptions:
            self._dispatcher.unsubscribe(event_type, handler)
        self._subscriptions.clear()

    def _log_msg(self, category: str, msg: str) -> None:
        """Add a formatted message to the log.

        Args:
            category: Event category (e.g., INPUT).
            msg: The detail message.
        """
        timestamp = time.strftime("%H:%M:%S")
        self._log.append(f"[{timestamp}] [{category}] {msg}")

    def _on_key_down(self, event: OnRawKeyEvent) -> None:
        self._log_msg("KEY", f"Down: {event.key_code}")

    def _on_action(self, event: OnActionEvent) -> None:
        self._log_msg("ACTION", f"{event.action_name} ({event.value})")

    def _on_quit(self, event: QuitEvent) -> None:
        self._log_msg("SYSTEM", "Quit Requested")

    def update(self, dt: float) -> None:
        """No update logic needed."""
        pass

    def render(self, renderer: UIRenderer) -> None:
        """Render the event log console.

        Args:
            renderer: UI Backend.
        """
        _, height = self._container.get(UIManager).screen_size
        panel = Rect(
            _MARGIN,
            max(0, height - _PANEL_HEIGHT - _MARGIN),
            _PANEL_WIDTH,
            _PANEL_HEIGHT,
        )
        renderer.draw_rect(panel, Color(20, 20, 20, 200), 0)
        renderer.draw_rect(panel, Color(100, 200, 100), 2)

        # Title
        renderer.draw_text(
            "Event Monitor",
            Vector2(panel.x + 10, panel.y + 10),
            Color(100, 200, 100),
            18,
        )

        # Log Lines
        x = panel.x + 10
        y = panel.y + _TITLE_HEIGHT

        # Draw newest last
        for line in self._log:
            renderer.draw_text(line, Vector2(x, y), Color(200, 200, 200), 14)
            y += _LINE_HEIGHT
