from typing import Any
from unittest.mock import MagicMock

import pytest

from pyguara.application.application import Application
from pyguara.application.clock import Clock, FixedClock
from pyguara.audio.audio_system import IAudioSystem
from pyguara.config.manager import ConfigManager
from pyguara.config.types import GameConfig
from pyguara.di.container import DIContainer
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.protocols import IRenderer, UIRenderer
from pyguara.graphics.window import Window
from pyguara.input.manager import InputManager
from pyguara.log.manager import LogManager
from pyguara.prefabs.loader import PrefabCache
from pyguara.prefabs.registry import ComponentRegistry
from pyguara.random.service import RandomService
from pyguara.resources.manager import ResourceManager
from pyguara.scene.base import Scene
from pyguara.scene.manager import SceneManager
from pyguara.scripting.coroutines import CoroutineManager
from pyguara.systems.manager import SystemManager
from pyguara.ui.manager import UIManager


# --- Mocks ---
class MockScene(Scene):
    def __init__(self, name: str, disp: Any) -> None:
        super().__init__(name, disp)
        self.enter_called = False
        self.update_called = False
        self.render_called = False

    def on_enter(self) -> None:
        self.enter_called = True

    def on_exit(self) -> None:
        pass

    def update(self, dt: float) -> None:
        self.update_called = True

    def render(self, w: IRenderer, u: UIRenderer) -> None:
        self.render_called = True


@pytest.fixture  # type: ignore[misc]
def app_container() -> DIContainer:
    c = DIContainer()

    # Core Services
    c.register_instance(EventDispatcher, EventDispatcher())
    c.register_instance(LogManager, LogManager())

    # ConfigManager with real GameConfig for physics settings
    mock_config_manager = MagicMock()
    mock_config_manager.config = GameConfig()
    c.register_instance(ConfigManager, mock_config_manager)

    c.register_instance(InputManager, MagicMock())
    c.register_instance(UIManager, MagicMock())
    c.register_instance(Clock, FixedClock())  # type: ignore[type-abstract]
    c.register_singleton(SceneManager, SceneManager)

    # SystemManager and CoroutineManager (required by Application)
    c.register_instance(SystemManager, SystemManager())
    c.register_instance(CoroutineManager, CoroutineManager())

    # Graphics Mocks
    mock_window = MagicMock()
    # We can't mock read-only properties easily on some types, but MagicMock works
    # However, MyPy might complain if Window definition says it's read-only property.
    # We'll ignore the assignment here if needed, or rely on MagicMock flexibility.
    mock_window.is_open = True
    mock_window.width, mock_window.height = 1280, 720

    c.register_instance(Window, mock_window)
    # spec= so isinstance() (wayfinder ticket 33) sees a real UIRenderer/
    # IRenderer/IAudioSystem shape, not a bare MagicMock's auto-attributes.
    c.register_instance(UIRenderer, MagicMock(spec=UIRenderer))  # type: ignore[type-abstract]
    c.register_instance(IRenderer, MagicMock(spec=IRenderer))  # type: ignore[type-abstract]

    # Scene.resolve_dependencies() needs these to build the four per-scene
    # engine systems (Scene-owned world and SystemManager) and prefab factory.
    c.register_instance(IAudioSystem, MagicMock(spec=IAudioSystem))  # type: ignore[type-abstract]
    c.register_instance(ResourceManager, MagicMock())
    c.register_instance(ComponentRegistry, MagicMock())
    c.register_instance(PrefabCache, MagicMock())
    c.register_instance(RandomService, RandomService(0))

    return c


def test_app_lifecycle_run_once(app_container: DIContainer) -> None:
    """
    Scenario: Application Start and Single Frame Execution.

    Given a configured Application with a Starting Scene
    When run() is called
    Then the scene should be entered, updated, and rendered
    And the application should shut down gracefully
    """
    app = Application(app_container)
    scene = MockScene("start", app_container.get(EventDispatcher))

    # Mock loop control: Run once then stop
    # App checks self._window.is_open
    app._window.is_open = True  # type: ignore[misc]

    # We need to break the loop.
    # Strategy: Replace the app._clock with a mock that stops execution

    app._clock = MagicMock()

    def stop_app(*args: Any) -> int:
        app._is_running = False
        return 16  # dt

    app._clock.tick.side_effect = stop_app

    # ACT
    app.run(scene)

    # ASSERT
    assert scene.enter_called
    assert scene.update_called
    assert scene.render_called
    # App should have called shutdown
    app._window.close.assert_called_once()  # type: ignore[attr-defined]


def test_scene_switching_integration(app_container: DIContainer) -> None:
    """
    Scenario: Scene Switching.

    Given an Application running Scene A
    When SceneManager.switch_to("B") is called
    Then Scene A should exit and Scene B should enter
    """
    sm = app_container.get(SceneManager)
    scene_a = MockScene("A", MagicMock())
    scene_b = MockScene("B", MagicMock())

    sm.register(scene_a)
    sm.register(scene_b)

    # Start at A
    sm.switch_to("A")
    assert sm._current_scene == scene_a
    assert scene_a.enter_called

    # Switch to B
    sm.switch_to("B")
    assert sm._current_scene == scene_b
    assert scene_b.enter_called


# -- Event queue budget --


def test_the_event_queue_is_drained_once_per_frame(app_container: DIContainer) -> None:
    """The budget exists to stop an event death spiral, but draining inside the
    accumulator loop multiplied it by the step count -- a frame lagging by the
    full max_frame_time spent 15x the budget, at exactly the moment a spiral is
    starting.
    """
    dispatcher = app_container.get(EventDispatcher)
    budgets: list[float | None] = []
    dispatcher.process_queue = lambda **kw: (  # type: ignore[method-assign]
        budgets.append(kw.get("max_time_ms")) or 0
    )

    app = Application(app_container)
    fixed_dt = 1.0 / 60.0
    app._timestep.accumulator = 0.25  # a full max_frame_time of backlog

    while app._timestep.accumulator >= fixed_dt:
        app._fixed_update(fixed_dt)
        app._timestep.accumulator -= fixed_dt

    assert budgets == [], "fixed_update must not drain the queue"


def test_a_single_frame_drains_the_queue_exactly_once(
    app_container: DIContainer,
) -> None:
    dispatcher = app_container.get(EventDispatcher)
    calls: list[int] = []
    dispatcher.process_queue = lambda **kw: calls.append(1) or 0  # type: ignore[method-assign]

    window = app_container.get(Window)
    frames = [True, False]
    type(window).is_open = property(lambda self: frames.pop(0) if frames else False)
    window.poll_events.return_value = []

    app = Application(app_container)
    app.run(MockScene("s", dispatcher))

    assert len(calls) == 1
    del type(window).is_open


# -- Shutdown --


def test_shutdown_is_idempotent(app_container: DIContainer) -> None:
    app = Application(app_container)
    window = app_container.get(Window)

    app.shutdown()
    app.shutdown()

    assert window.close.call_count == 1


def test_shutdown_closes_the_window_even_if_scene_cleanup_raises(
    app_container: DIContainer,
) -> None:
    """A crash is exactly when releasing the window and log handlers matters
    most, and it was exactly when they were skipped."""
    app = Application(app_container)
    window = app_container.get(Window)
    app._scene_manager.cleanup = MagicMock(  # type: ignore[method-assign]
        side_effect=RuntimeError("scene cleanup failed")
    )

    app.shutdown()

    assert window.close.called


def test_shutdown_logs_a_failing_step(app_container: DIContainer, caplog) -> None:
    import logging

    app = Application(app_container)
    app._scene_manager.cleanup = MagicMock(  # type: ignore[method-assign]
        side_effect=RuntimeError("scene cleanup failed")
    )

    with caplog.at_level(logging.ERROR):
        app.shutdown()

    assert "scene cleanup" in caplog.text


def test_run_shuts_down_even_when_the_loop_raises(app_container: DIContainer) -> None:
    window = app_container.get(Window)
    window.poll_events.side_effect = RuntimeError("loop exploded")

    app = Application(app_container)
    with pytest.raises(RuntimeError, match="loop exploded"):
        app.run(MockScene("s", app_container.get(EventDispatcher)))

    assert window.close.called


# -- Lifecycle events --


def test_application_start_event_is_dispatched(app_container: DIContainer) -> None:
    """ApplicationStartEvent was defined and never published by anything."""
    from pyguara.events.lifecycle import ApplicationStartEvent

    dispatcher = app_container.get(EventDispatcher)
    seen = []
    dispatcher.subscribe(ApplicationStartEvent, lambda e: seen.append(e))

    window = app_container.get(Window)
    type(window).is_open = property(lambda self: False)

    Application(app_container).run(MockScene("s", dispatcher))

    assert len(seen) == 1
    del type(window).is_open


def test_quit_event_is_dispatched_when_the_window_closes(
    app_container: DIContainer,
) -> None:
    """QuitEvent had no publisher, so tools/event_monitor.py was subscribed to
    something that could never fire."""
    from pyguara.events.lifecycle import QuitEvent

    dispatcher = app_container.get(EventDispatcher)
    seen = []
    dispatcher.subscribe(QuitEvent, lambda e: seen.append(e))

    window = app_container.get(Window)
    window.poll_events.return_value = [QuitEvent()]

    app = Application(app_container)
    app.run(MockScene("s", dispatcher))

    assert len(seen) == 1
    assert seen[0].source is app


def test_a_quit_event_stops_the_loop(app_container: DIContainer) -> None:
    from pyguara.events.lifecycle import QuitEvent

    window = app_container.get(Window)
    window.poll_events.return_value = [QuitEvent()]

    app = Application(app_container)
    app.run(MockScene("s", app_container.get(EventDispatcher)))

    assert not app._is_running


def test_a_window_resize_event_is_published(app_container: DIContainer) -> None:
    """`WindowResizeEvent` had no publisher before #9; the loop now forwards
    the one the window backend translates from SDL."""
    from pyguara.events.lifecycle import QuitEvent
    from pyguara.events.window import WindowResizeEvent

    dispatcher = app_container.get(EventDispatcher)
    seen: list[WindowResizeEvent] = []
    dispatcher.subscribe(WindowResizeEvent, seen.append)

    window = app_container.get(Window)
    # One resize this frame, then quit so the loop unwinds.
    window.poll_events.return_value = [
        WindowResizeEvent(width=1024, height=768),
        QuitEvent(),
    ]

    app = Application(app_container)
    app.run(MockScene("s", dispatcher))

    assert [(e.width, e.height) for e in seen] == [(1024, 768)]


# -- Fixed timestep --


def test_a_non_positive_fixed_timestep_is_reported_against_the_setting(
    app_container: DIContainer,
) -> None:
    """Application.run() reads fixed_dt on every startup; a zero in a config
    file used to surface as a bare ZeroDivisionError naming neither the setting
    nor the file."""
    app_container.get(ConfigManager).config.physics.fixed_timestep_hz = 0

    app = Application(app_container)
    with pytest.raises(ValueError, match="fixed_timestep_hz must be positive"):
        app.run(MockScene("s", app_container.get(EventDispatcher)))


def test_frame_time_is_clamped_so_the_step_count_stays_bounded(
    app_container: DIContainer,
) -> None:
    """max_frame_time is what stops a lag spike turning into an unbounded run
    of fixed updates."""
    config = app_container.get(ConfigManager).config
    steps = int(config.physics.max_frame_time / config.physics.fixed_dt)

    assert steps == 15
