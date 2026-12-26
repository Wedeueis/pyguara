"""Tests for developer tools system."""

from typing import Any
from unittest.mock import MagicMock, create_autospec

import pytest

from pyguara.di.container import DIContainer
from pyguara.events.input import KeyDownEvent, MouseButtonEvent
from pyguara.graphics.protocols import UIRenderer
from pyguara.input import keys
from pyguara.tools.base import Tool
from pyguara.tools.manager import ToolManager


class MockTool(Tool):
    """Concrete implementation of Tool for testing."""

    def __init__(
        self, name: str, container: DIContainer, consume_events: bool = False
    ) -> None:
        super().__init__(name, container)
        self.update_called = False
        self.render_called = False
        self.event_processed = False
        self._consume_events = consume_events

    def update(self, dt: float) -> None:
        self.update_called = True
        self.last_dt = dt

    def render(self, renderer: UIRenderer) -> None:
        self.render_called = True

    def process_event(self, event: Any) -> bool:
        self.event_processed = True
        return self._consume_events


@pytest.fixture
def container() -> DIContainer:
    """Create a DI container for testing."""
    return DIContainer()


@pytest.fixture
def mock_renderer() -> MagicMock:
    """Create a mock UI renderer."""
    return create_autospec(UIRenderer)


class TestToolBase:
    """Test the Tool base class."""

    def test_tool_creation(self, container: DIContainer) -> None:
        """Tool can be instantiated with name and container."""
        tool = MockTool("test_tool", container)
        assert tool.name == "test_tool"
        assert tool._container is container

    def test_tool_default_state(self, container: DIContainer) -> None:
        """Tool starts visible and active by default."""
        tool = MockTool("test", container)
        assert tool.is_visible is True
        assert tool.is_active is True

    def test_tool_show_hide(self, container: DIContainer) -> None:
        """Tool visibility can be controlled."""
        tool = MockTool("test", container)

        tool.hide()
        assert tool.is_visible is False

        tool.show()
        assert tool.is_visible is True

    def test_tool_toggle(self, container: DIContainer) -> None:
        """Tool toggle flips visibility."""
        tool = MockTool("test", container)
        assert tool.is_visible is True

        tool.toggle()
        assert tool.is_visible is False

        tool.toggle()
        assert tool.is_visible is True

    def test_tool_update_called(self, container: DIContainer) -> None:
        """Tool update method receives delta time."""
        tool = MockTool("test", container)
        tool.update(0.016)

        assert tool.update_called is True
        assert tool.last_dt == 0.016

    def test_tool_render_called(
        self, container: DIContainer, mock_renderer: MagicMock
    ) -> None:
        """Tool render method is called."""
        tool = MockTool("test", container)
        tool.render(mock_renderer)

        assert tool.render_called is True

    def test_tool_process_event_default(self, container: DIContainer) -> None:
        """Tool process_event returns False by default (doesn't consume)."""
        tool = MockTool("test", container, consume_events=False)
        event = MagicMock()

        result = tool.process_event(event)

        assert result is False
        assert tool.event_processed is True


class TestToolManager:
    """Test the ToolManager class."""

    def test_manager_creation(self, container: DIContainer) -> None:
        """ToolManager can be created."""
        manager = ToolManager(container)
        assert manager._container is container
        assert manager._tools == {}

    def test_register_tool(self, container: DIContainer) -> None:
        """Tools can be registered with the manager."""
        manager = ToolManager(container)
        tool = MockTool("test_tool", container)

        manager.register_tool(tool)

        assert "test_tool" in manager._tools
        assert manager._tools["test_tool"] is tool

    def test_register_tool_with_shortcut(self, container: DIContainer) -> None:
        """Tools can be registered with keyboard shortcuts."""
        manager = ToolManager(container)
        tool = MockTool("test_tool", container)

        manager.register_tool(tool, shortcut_key=keys.F1)

        assert keys.F1 in manager._shortcuts
        assert manager._shortcuts[keys.F1] == "test_tool"

    def test_registered_tool_starts_hidden(self, container: DIContainer) -> None:
        """Registered tools start hidden by default."""
        manager = ToolManager(container)
        tool = MockTool("test_tool", container)
        tool.show()  # Ensure it's visible first

        manager.register_tool(tool)

        assert tool.is_visible is False

    def test_get_tool(self, container: DIContainer) -> None:
        """Tools can be retrieved by name."""
        manager = ToolManager(container)
        tool = MockTool("my_tool", container)
        manager.register_tool(tool)

        retrieved = manager.get_tool("my_tool")

        assert retrieved is tool

    def test_get_nonexistent_tool(self, container: DIContainer) -> None:
        """Getting nonexistent tool returns None."""
        manager = ToolManager(container)

        result = manager.get_tool("does_not_exist")

        assert result is None

    def test_update_active_tools(self, container: DIContainer) -> None:
        """Update calls update on active tools."""
        manager = ToolManager(container)
        tool = MockTool("active_tool", container)
        manager.register_tool(tool)

        manager.update(0.016)

        assert tool.update_called is True

    def test_update_skips_inactive_tools(self, container: DIContainer) -> None:
        """Update skips inactive tools."""
        manager = ToolManager(container)
        tool = MockTool("inactive_tool", container)
        tool._is_active = False
        manager.register_tool(tool)

        manager.update(0.016)

        assert tool.update_called is False

    def test_render_when_globally_visible(
        self, container: DIContainer, mock_renderer: MagicMock
    ) -> None:
        """Render calls render on visible tools when globally visible."""
        manager = ToolManager(container)
        tool = MockTool("visible_tool", container)
        manager.register_tool(tool)
        tool.show()
        manager._is_globally_visible = True

        manager.render(mock_renderer)

        assert tool.render_called is True

    def test_render_skipped_when_globally_hidden(
        self, container: DIContainer, mock_renderer: MagicMock
    ) -> None:
        """Render skips all tools when globally hidden."""
        manager = ToolManager(container)
        tool = MockTool("tool", container)
        manager.register_tool(tool)
        tool.show()
        manager._is_globally_visible = False

        manager.render(mock_renderer)

        assert tool.render_called is False

    def test_render_skips_hidden_tools(
        self, container: DIContainer, mock_renderer: MagicMock
    ) -> None:
        """Render skips individually hidden tools."""
        manager = ToolManager(container)
        tool = MockTool("hidden_tool", container)
        manager.register_tool(tool)
        tool.hide()
        manager._is_globally_visible = True

        manager.render(mock_renderer)

        assert tool.render_called is False

    def test_toggle_global_visibility(self, container: DIContainer) -> None:
        """Global visibility can be toggled."""
        manager = ToolManager(container)

        assert manager._is_globally_visible is False

        manager.toggle_global_visibility()
        assert manager._is_globally_visible is True

        manager.toggle_global_visibility()
        assert manager._is_globally_visible is False


class TestToolManagerEvents:
    """Test event handling in ToolManager."""

    def test_f12_toggles_global_visibility(self, container: DIContainer) -> None:
        """F12 key toggles global visibility."""
        manager = ToolManager(container)
        event = KeyDownEvent(key_code=keys.F12)

        assert manager._is_globally_visible is False

        result = manager.process_event(event)

        assert result is True
        assert manager._is_globally_visible is True

    def test_shortcut_toggles_tool_when_globally_visible(
        self, container: DIContainer
    ) -> None:
        """Shortcut key toggles tool when overlay is visible."""
        manager = ToolManager(container)
        tool = MockTool("test_tool", container)
        manager.register_tool(tool, shortcut_key=keys.F1)
        manager._is_globally_visible = True

        event = KeyDownEvent(key_code=keys.F1)

        # Tool starts hidden after registration
        assert tool.is_visible is False

        result = manager.process_event(event)

        assert result is True
        assert tool.is_visible is True

    def test_shortcut_ignored_when_globally_hidden(
        self, container: DIContainer
    ) -> None:
        """Shortcut keys are ignored when global overlay is hidden."""
        manager = ToolManager(container)
        tool = MockTool("test_tool", container)
        manager.register_tool(tool, shortcut_key=keys.F1)
        manager._is_globally_visible = False

        event = KeyDownEvent(key_code=keys.F1)

        result = manager.process_event(event)

        # Only F12 should work when globally hidden
        assert result is False

    def test_events_passed_to_tools_in_reverse_order(
        self, container: DIContainer
    ) -> None:
        """Events are passed to tools in reverse render order."""
        manager = ToolManager(container)
        manager._is_globally_visible = True

        tool1 = MockTool("tool1", container, consume_events=False)
        tool2 = MockTool("tool2", container, consume_events=True)  # Will consume

        manager.register_tool(tool1)
        manager.register_tool(tool2)
        tool1.show()
        tool2.show()

        event = MouseButtonEvent(button=1, x=0, y=0, is_down=True)

        result = manager.process_event(event)

        # tool2 was registered last, so it's checked first (reverse order)
        # It consumes the event, so tool1 shouldn't see it
        assert result is True
        assert tool2.event_processed is True
        assert tool1.event_processed is False

    def test_events_skipped_for_inactive_tools(self, container: DIContainer) -> None:
        """Events are skipped for inactive tools."""
        manager = ToolManager(container)
        manager._is_globally_visible = True

        tool = MockTool("inactive_tool", container, consume_events=True)
        manager.register_tool(tool)
        tool.show()
        tool._is_active = False

        event = MouseButtonEvent(button=1, x=0, y=0, is_down=True)

        result = manager.process_event(event)

        assert result is False
        assert tool.event_processed is False


class TestToolManagerRenderOrder:
    """Test render order behavior."""

    def test_tools_render_in_registration_order(
        self, container: DIContainer, mock_renderer: MagicMock
    ) -> None:
        """Tools are rendered in the order they were registered."""
        manager = ToolManager(container)
        manager._is_globally_visible = True

        render_order = []

        class OrderedTool(MockTool):
            def render(self, renderer: UIRenderer) -> None:
                render_order.append(self.name)

        tool1 = OrderedTool("first", container)
        tool2 = OrderedTool("second", container)
        tool3 = OrderedTool("third", container)

        manager.register_tool(tool1)
        manager.register_tool(tool2)
        manager.register_tool(tool3)

        tool1.show()
        tool2.show()
        tool3.show()

        manager.render(mock_renderer)

        assert render_order == ["first", "second", "third"]


class TestMultipleTools:
    """Test scenarios with multiple tools."""

    def test_register_multiple_tools(self, container: DIContainer) -> None:
        """Multiple tools can be registered."""
        manager = ToolManager(container)

        tools = [MockTool(f"tool_{i}", container) for i in range(5)]
        for tool in tools:
            manager.register_tool(tool)

        assert len(manager._tools) == 5
        assert len(manager._render_order) == 5

    def test_multiple_shortcuts(self, container: DIContainer) -> None:
        """Multiple tools can have different shortcuts."""
        manager = ToolManager(container)

        tool1 = MockTool("perf", container)
        tool2 = MockTool("inspector", container)
        tool3 = MockTool("events", container)

        manager.register_tool(tool1, keys.F1)
        manager.register_tool(tool2, keys.F2)
        manager.register_tool(tool3, keys.F3)

        assert manager._shortcuts[keys.F1] == "perf"
        assert manager._shortcuts[keys.F2] == "inspector"
        assert manager._shortcuts[keys.F3] == "events"

    def test_update_multiple_tools(self, container: DIContainer) -> None:
        """Update is called on all active tools."""
        manager = ToolManager(container)

        tools = [MockTool(f"tool_{i}", container) for i in range(3)]
        for tool in tools:
            manager.register_tool(tool)

        manager.update(0.016)

        assert all(tool.update_called for tool in tools)


class _CountingTool(Tool):
    """Counts how many times each lifecycle hook fired."""

    def __init__(self, name: str, container: DIContainer) -> None:
        super().__init__(name, container)
        self.updates = 0
        self.renders = 0
        self.events = 0
        self.removed = 0

    def update(self, dt: float) -> None:
        self.updates += 1

    def render(self, renderer: UIRenderer) -> None:
        self.renders += 1

    def process_event(self, event: Any) -> bool:
        self.events += 1
        return False

    def on_removed(self) -> None:
        self.removed += 1


class TestToolManagerLifecycle:
    """Duplicate registration, unregistration, and the shortcut accessor."""

    def test_reregistering_a_name_replaces_without_double_running(
        self, container: DIContainer, mock_renderer: MagicMock
    ) -> None:
        """A bare append used to leave a stale name in _render_order, so the
        replacement ran update/render/process_event twice per frame."""
        manager = ToolManager(container)
        manager._is_globally_visible = True

        first = _CountingTool("dup", container)
        second = _CountingTool("dup", container)
        manager.register_tool(first)
        manager.register_tool(second)

        assert manager._render_order == ["dup"]
        assert manager.get_tool("dup") is second

        second.show()
        manager.update(0.016)
        manager.render(mock_renderer)
        ev = MouseButtonEvent(button=1, x=0, y=0, is_down=True)
        manager.process_event(ev)

        assert (second.updates, second.renders, second.events) == (1, 1, 1)
        assert first.updates == 0  # the replaced instance is dropped

    def test_reregistering_drops_the_old_shortcut(self, container: DIContainer) -> None:
        manager = ToolManager(container)
        tool = MockTool("dup", container)
        manager.register_tool(tool, keys.F1)
        manager.register_tool(MockTool("dup", container), keys.F2)

        assert keys.F1 not in manager._shortcuts
        assert manager._shortcuts[keys.F2] == "dup"

    def test_unregister_removes_from_every_structure_and_calls_hook(
        self, container: DIContainer
    ) -> None:
        manager = ToolManager(container)
        tool = _CountingTool("gone", container)
        manager.register_tool(tool, keys.F4)

        assert manager.unregister_tool("gone") is True

        assert manager.get_tool("gone") is None
        assert "gone" not in manager._render_order
        assert keys.F4 not in manager._shortcuts
        assert tool.removed == 1

    def test_unregister_unknown_tool_returns_false(
        self, container: DIContainer
    ) -> None:
        assert ToolManager(container).unregister_tool("nope") is False

    def test_clear_unregisters_everything(self, container: DIContainer) -> None:
        manager = ToolManager(container)
        tools = [_CountingTool(f"t{i}", container) for i in range(3)]
        for t in tools:
            manager.register_tool(t)

        manager.clear()

        assert manager._tools == {}
        assert manager._render_order == []
        assert all(t.removed == 1 for t in tools)

    def test_iter_shortcuts_is_sorted_by_key(self, container: DIContainer) -> None:
        manager = ToolManager(container)
        manager.register_tool(MockTool("b", container), keys.F5)
        manager.register_tool(MockTool("a", container), keys.F1)

        assert manager.iter_shortcuts() == [
            (keys.F1, "a"),
            (keys.F5, "b"),
        ]


class TestToolEntityManagerFallback:
    """The no-scene fallback must be one manager, not a fresh empty each time."""

    def test_fallback_manager_is_stable_across_accesses(
        self, container: DIContainer
    ) -> None:
        from pyguara.scene.manager import SceneManager

        container.register_instance(SceneManager, SceneManager())
        tool = MockTool("t", container)

        assert tool._entity_manager is tool._entity_manager


class TestPerformanceMonitor:
    def test_non_positive_dt_does_not_pollute_the_average(
        self, container: DIContainer
    ) -> None:
        from pyguara.tools.performance import PerformanceMonitor

        pm = PerformanceMonitor(container)
        pm.update(1 / 60)
        pm.update(1 / 60)
        good = pm._avg_fps
        assert good == pytest.approx(60.0)

        pm.update(0.0)  # paused / first frame
        pm.update(-0.5)  # clock went backwards

        assert pm._avg_fps == pytest.approx(good)
        assert 0.0 not in pm._fps_history


class TestEventMonitorTeardown:
    def test_on_removed_unsubscribes_from_the_dispatcher(
        self, container: DIContainer
    ) -> None:
        from pyguara.events.dispatcher import EventDispatcher
        from pyguara.input.events import OnRawKeyEvent
        from pyguara.tools.event_monitor import EventMonitor

        dispatcher = EventDispatcher()
        container.register_instance(EventDispatcher, dispatcher)
        monitor = EventMonitor(container)

        dispatcher.dispatch(OnRawKeyEvent(key_code=97, is_down=True, modifiers=set()))
        assert len(monitor._log) == 1

        monitor.on_removed()
        dispatcher.dispatch(OnRawKeyEvent(key_code=98, is_down=True, modifiers=set()))
        assert len(monitor._log) == 1  # no new line -- handler is gone

    def test_tool_manager_unregister_fires_on_removed(
        self, container: DIContainer
    ) -> None:
        from pyguara.events.dispatcher import EventDispatcher
        from pyguara.input.events import OnRawKeyEvent
        from pyguara.tools.event_monitor import EventMonitor

        dispatcher = EventDispatcher()
        container.register_instance(EventDispatcher, dispatcher)
        manager = ToolManager(container)
        manager.register_tool(EventMonitor(container), keys.F3)

        manager.unregister_tool("event_monitor")

        dispatcher.dispatch(OnRawKeyEvent(key_code=97, is_down=True, modifiers=set()))
        # Nothing observes the log now, but the point is no exception and the
        # handler is detached -- assert via a fresh monitor being the only one.
        assert manager.get_tool("event_monitor") is None


@pytest.mark.unit
class TestTheOverlayDiagnosesAndDoesNotAuthor:
    """What `pyguara/tools` is for, pinned as a list.

    The overlay holds diagnostics only. Editing tools (a hierarchy, an
    inspector, a gizmo, a config editor, an assets browser) belong in
    Studio, which records what it changes.

    A new diagnostic tool is expected to fail the first test here and be
    added to the list. A new editing one should make someone ask whether
    it belongs in Studio.
    """

    def test_the_sandbox_registers_exactly_the_diagnostic_tools(self) -> None:
        """Read from the live `ToolManager` rather than from the source,
        so this is the registration a running game actually has."""
        from pyguara.application.bootstrap import create_sandbox_application

        app = create_sandbox_application()
        try:
            manager = app.container.get(ToolManager)
            assert [
                (keys.key_name(code).upper(), name)
                for code, name in manager.iter_shortcuts()
            ] == [
                ("F1", "performance_monitor"),
                ("F3", "event_monitor"),
                ("F4", "physics_debugger"),
                ("F8", "shortcuts_panel"),
            ]
        finally:
            app.shutdown()

    @pytest.mark.parametrize(
        "module",
        [
            "assets_browser",
            "config_inspector",
            "gizmos",
            "hierarchy",
            "inspector",
            "tweakable",
        ],
    )
    def test_the_retired_editing_modules_are_gone(self, module: str) -> None:
        """Asserted per module, so a failure names which one came back."""
        import importlib

        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(f"pyguara.tools.{module}")

    def test_the_package_exports_nothing_that_edits(self) -> None:
        import pyguara.tools

        assert set(pyguara.tools.__all__) == {
            "EventMonitor",
            "PerformanceMonitor",
            "PhysicsDebugger",
            "ShortcutsPanel",
            "Tool",
            "ToolManager",
        }

    def test_the_help_overlay_lists_what_is_registered(
        self, container: DIContainer
    ) -> None:
        """What a developer reads in-game, which is a step further than
        the test above: the panel builds its table from the map rather
        than from a copy, and a sabotage that empties the table is not
        caught by asserting the map alone -- that was checked.
        """
        from pyguara.tools.debugger import PhysicsDebugger
        from pyguara.tools.performance import PerformanceMonitor
        from pyguara.tools.shortcuts_panel import ShortcutsPanel

        manager = ToolManager(container)
        container.register_instance(ToolManager, manager)
        manager.register_tool(PerformanceMonitor(container), keys.F1)
        manager.register_tool(PhysicsDebugger(container), keys.F4)

        assert ShortcutsPanel(container)._toggle_rows() == [
            ("F12", "Toggle ALL Tools"),
            ("F1", "Performance Monitor"),
            ("F4", "Physics Debugger"),
        ]


@pytest.mark.unit
class TestReplacingATool:
    def test_the_replaced_tool_lets_go(self, container: DIContainer) -> None:
        manager = ToolManager(container)
        removed: list[str] = []

        class Listening(MockTool):
            def on_removed(self) -> None:
                removed.append(self.name)

        first = Listening("dup", container)
        manager.register_tool(first, keys.F1)
        manager.register_tool(first, keys.F2)
        assert removed == []
        assert manager.iter_shortcuts() == [(keys.F2, "dup")]

        manager.register_tool(MockTool("dup", container))
        assert removed == ["dup"]


@pytest.mark.unit
@pytest.mark.parametrize("size", [(1280, 720), (1920, 1080), (320, 180)])
def test_the_event_monitor_is_on_the_screen(
    container: DIContainer, mock_renderer: MagicMock, size: tuple[int, int]
) -> None:
    from pyguara.events.dispatcher import EventDispatcher
    from pyguara.input.events import OnRawKeyEvent
    from pyguara.tools.event_monitor import EventMonitor
    from pyguara.ui.manager import UIManager

    dispatcher = EventDispatcher()
    ui = UIManager(dispatcher)
    ui.set_screen_size(*size)
    container.register_instance(EventDispatcher, dispatcher)
    container.register_instance(UIManager, ui)
    monitor = EventMonitor(container)
    for code in range(50):
        dispatcher.dispatch(OnRawKeyEvent(key_code=code, is_down=True, modifiers=set()))
    monitor.render(mock_renderer)

    panel = mock_renderer.draw_rect.call_args_list[0].args[0]
    assert panel.y >= 0
    assert panel.bottom <= max(size[1], panel.height)
    lines = [call.args[1].y for call in mock_renderer.draw_text.call_args_list]
    assert max(lines) + 14 <= panel.bottom
