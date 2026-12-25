"""Core Window management module."""

from collections.abc import Iterable
from typing import Any

from pyguara.common.types import Color
from pyguara.config.types import WindowConfig
from pyguara.graphics.protocols import (
    IDisplayControl,
    IWindowBackend,
    IWindowChrome,
)
from pyguara.log import get_logger

logger = get_logger(__name__)


class Window:
    """The high-level manager for the application window.

    Encapsulates the lifecycle (create, destroy, present) of the OS window.
    """

    def __init__(self, config: WindowConfig, backend: IWindowBackend) -> None:
        """Initialize the Window wrapper."""
        self._config = config
        self._backend = backend
        self._native_handle: Any | None = None
        self._is_open: bool = False

    def create(self) -> None:
        """Initialize the actual OS window via the backend.

        Raises:
            RuntimeError: If the backend fails to open the window.
        """
        if self._is_open:
            return

        if self._backend.open(self._config):
            logger.info("Window opened successfully")
        else:
            raise RuntimeError("Failed to initialize window backend")

        self._native_handle = self._backend.get_screen()

        self._is_open = True

    def close(self) -> None:
        """Destroy the window."""
        if self._is_open:
            self._backend.close()
            self._native_handle = None
            self._is_open = False

    def clear(self, color: Color | None = None) -> None:
        """Fill the window with a colour.

        Args:
            color: Colour to fill with. When None, the backend uses the
                `default_color` it took from `WindowConfig` at open time.
        """
        self._backend.clear(color)

    def present(self) -> None:
        """Update the window with the latest rendered frame."""
        self._backend.present()

    def poll_events(self) -> Iterable[Any]:
        """Pump the OS event queue and return this frame's engine events.

        Returns:
            Engine events (`pyguara.events.input` / `.lifecycle` / `.window`) --
            `QuitEvent`, `KeyDownEvent`, `KeyUpEvent`, `MouseButtonEvent`,
            `MouseMotionEvent`, `WindowResizeEvent`. The backend translates its
            native events into these, so no caller touches SDL.
        """
        return self._backend.poll_events()

    def post_event(self, event: object) -> None:
        """Deliver an engine event with the next `poll_events`, as if real.

        How a tool drives a game: `agent_view`'s clicks, a test's keys. The
        event takes the path a real one does -- editor first, then input.

        Args:
            event: An engine event, such as a `KeyDownEvent`.
        """
        self._backend.post_event(event)

    @property
    def backend(self) -> IWindowBackend:
        """The backend this window drives, for a tool that captures its frame."""
        return self._backend

    @property
    def chrome(self) -> Any | None:
        """The backend's window controls, or None where it has none.

        A backend that cannot minimise, maximise or move its window is
        perfectly usable -- it simply cannot host a borderless editor, and
        the caller falls back to the operating system's title bar.

        Returns:
            Something satisfying `IWindowChrome`, or None.
        """
        if isinstance(self._backend, IWindowChrome):
            return self._backend
        return None

    def set_title(self, title: str) -> None:
        """Update the window title dynamically."""
        self._config.title = title
        self._backend.set_caption(title)

    @property
    def fullscreen(self) -> bool:
        """Whether the window covers its monitor."""
        if isinstance(self._backend, IDisplayControl) and self._is_open:
            return self._backend.fullscreen
        return self._config.fullscreen

    @property
    def monitor_size(self) -> tuple[int, int] | None:
        """The size in pixels of the window's monitor, or None if unknown."""
        display = self._display("monitor_size")
        return None if display is None else display.monitor_size

    @property
    def scale_factor(self) -> float | None:
        """Physical pixels to each the desktop lays out by, or None if unknown."""
        display = self._display("scale_factor")
        return None if display is None else display.scale_factor

    def set_fullscreen(self, fullscreen: bool) -> None:
        """Cover the monitor, borderless, or go back to a window.

        A `WindowResizeEvent` follows, as it does for `set_size`. Like the
        others here this changes the open window, not the saved settings:
        write those through `ConfigManager`.
        """
        if (display := self._display("set_fullscreen")) is not None:
            display.set_fullscreen(fullscreen)

    def set_size(self, width: int, height: int) -> None:
        """Ask for a drawable size in pixels.

        The window system has the last word, and a fullscreen window keeps
        its monitor's size.

        Raises:
            ValueError: If either is not positive.
        """
        if width <= 0 or height <= 0:
            raise ValueError(f"a window cannot be {width}x{height}")
        if (display := self._display("set_size")) is not None:
            display.set_size(width, height)

    def set_vsync(self, vsync: bool) -> None:
        """Wait for the display's refresh when presenting, or do not."""
        if (display := self._display("set_vsync")) is not None:
            display.set_vsync(vsync)

    def set_cursor_visible(self, visible: bool) -> None:
        """Show the pointer over the window, or hide it."""
        if (display := self._display("set_cursor_visible")) is not None:
            display.set_cursor_visible(visible)

    def _display(self, asked: str) -> IDisplayControl | None:
        """The backend's display controls, or None, logged, where there are none.

        Raises:
            RuntimeError: If the window is not open.
        """
        if not self._is_open:
            raise RuntimeError(f"Window.{asked} needs an open window")
        if isinstance(self._backend, IDisplayControl):
            return self._backend
        logger.warning(f"This window backend has no {asked}; ignored.")
        return None

    @property
    def native_handle(self) -> Any:
        """Retrieve the raw underlying window object/surface.

        Raises:
            RuntimeError: If the window has not been created.
        """
        if self._native_handle is None:
            raise RuntimeError("Window not created. Call create() first.")
        return self._native_handle

    @property
    def width(self) -> int:
        """The drawable width in pixels.

        Reported by the backend once the window exists, since the OS need not
        grant the size that was asked for -- a fullscreen window is commonly
        given the desktop resolution instead. Falls back to the configured
        width before `create()`.

        Returning the configured value unconditionally is what fed a wrong
        screen size to `SceneManager.set_screen_size()`, and from there to
        transitions and viewport calculations, whenever the two differed.
        """
        if self._is_open:
            return self._backend.width
        return self._config.screen_width

    @property
    def height(self) -> int:
        """The drawable height in pixels.

        Backend-reported once the window exists; see `width`.
        """
        if self._is_open:
            return self._backend.height
        return self._config.screen_height

    @property
    def is_open(self) -> bool:
        """Check if the window has been created and is active."""
        return self._is_open
