"""What a person does in the editor: menus, keys, fields, Play and Stop."""

from __future__ import annotations

import enum
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("imgui_bundle")

from imgui_bundle import imgui  # noqa: E402

from pyguara.common.components import Transform  # noqa: E402
from pyguara.common.types import Vector2  # noqa: E402
from pyguara.ecs.component import BaseComponent  # noqa: E402
from pyguara.ecs.manager import EntityManager  # noqa: E402
from pyguara.events.input import KeyDownEvent, KeyUpEvent  # noqa: E402
from pyguara.graphics.components.camera import Camera2D  # noqa: E402
from pyguara.input import keys  # noqa: E402
from pyguara.prefabs.registry import ComponentRegistry  # noqa: E402
from pyguara.studio.agent.journal import Actor  # noqa: E402
from pyguara.studio.commands.entity import SetEnabled, SetField  # noqa: E402
from pyguara.studio.input import feed_event  # noqa: E402
from pyguara.studio.menu import StudioMenus  # noqa: E402
from pyguara.studio.ops.builtin import default_registry  # noqa: E402
from pyguara.studio.panels.base import PanelContext  # noqa: E402
from pyguara.studio.panels.history import HistoryPanel  # noqa: E402
from pyguara.studio.panels.inspector import InspectorPanel  # noqa: E402
from pyguara.studio.panels.journal import JournalPanel  # noqa: E402
from pyguara.studio.panels.palette import CommandPalette  # noqa: E402
from pyguara.studio.panels.play import PlayControlsPanel  # noqa: E402
from pyguara.studio.panels.widgets import ValueEditor  # noqa: E402
from pyguara.studio.selection import Selection  # noqa: E402
from pyguara.studio.session import (  # noqa: E402
    ApprovalMode,
    EditorMode,
    StudioSession,
)
from pyguara.studio.viewport.gizmo import TransformGizmo  # noqa: E402
from pyguara.studio.viewport.panel import ViewportPanel  # noqa: E402

pytestmark = pytest.mark.unit


class Mood(enum.Enum):
    CALM = "calm"
    ANGRY = "angry"


@dataclass
class Temper(BaseComponent):
    """One field of each kind the Inspector treats differently."""

    mood: Mood = Mood.CALM
    speed: float = 1.0
    label: str = "x"
    _private: int = field(default=7, repr=False)


class SceneIO:
    """Two saves, and what was opened."""

    open_name: str | None = None

    def __init__(self) -> None:
        self.opened: list[str] = []
        self.saved: list[str] = []

    def saves(self) -> list[str]:
        return ["cave", "town"]

    def exists(self, name: str) -> bool:
        return name in self.saves()

    def left_out(self, name: str) -> tuple[str, ...]:
        return ()

    def load(self, name: str) -> bool:
        self.opened.append(name)
        return True

    def save(self, name: str) -> bool:
        self.saved.append(name)
        return True


class Application:
    paused = True
    time_scale = 1.0


@pytest.fixture
def gui() -> Iterator[None]:
    context = imgui.create_context()
    imgui.set_current_context(context)
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1280, 720)
    io.delta_time = 1.0 / 60.0
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures.value
    io.set_ini_filename("")
    yield
    imgui.destroy_context(context)


@pytest.fixture
def registry(core_registry: ComponentRegistry) -> ComponentRegistry:
    core_registry.register(Temper)
    return core_registry


class Editor:
    """An attachment whose session can be swapped, as a scene switch does."""

    def __init__(self, world: EntityManager, registry: ComponentRegistry) -> None:
        self.registry = registry
        self.operations = default_registry()
        self.session: StudioSession | None = self.open(world, "level")
        self.play = PlayControlsPanel(
            Application(), lambda: self.session, return_to_scene=self._return
        )
        self.returned_to: list[str] = []
        self.scenes = {"level": self.session}
        self.toasts: list[str] = []
        self.layer = SimpleNamespace(
            selection=Selection(),
            panels=[self.play],
            toasts=SimpleNamespace(error=self.toasts.append),
        )
        self.menus = StudioMenus(self)

    def open(self, world: EntityManager, name: str) -> StudioSession:
        return StudioSession(
            world,
            scene_name=name,
            component_registry=self.registry,
            scene_io=SceneIO(),
        )

    def _return(self, name: str) -> None:
        if name not in self.scenes:
            raise ValueError(f"Scene '{name}' not registered.")
        self.returned_to.append(name)
        self.session = self.scenes[name]

    def _application(self) -> Any:
        return self.play._application


@pytest.fixture
def editor(populated: EntityManager, registry: ComponentRegistry) -> Editor:
    return Editor(populated, registry)


def other_world() -> EntityManager:
    world = EntityManager()
    world.create_entity("root").add_component(Transform(position=Vector2(500, 0)))
    return world


def click_in(
    monkeypatch: pytest.MonkeyPatch, label: str, draw: Callable[[], None]
) -> list[str]:
    """Draw a menu as if `label` were clicked, and return every item shown."""
    shown: list[str] = []

    def simple(item: str, *_args: Any, **_kwargs: Any) -> bool:
        shown.append(item)
        return item == label

    monkeypatch.setattr(imgui, "menu_item_simple", simple)
    monkeypatch.setattr(imgui, "menu_item", lambda item, *a: (simple(item), False))
    monkeypatch.setattr(imgui, "begin_menu", lambda *_args: True)
    monkeypatch.setattr(imgui, "end_menu", lambda: None)
    for name in ("separator", "text_disabled"):
        monkeypatch.setattr(imgui, name, lambda *_args: None)
    draw()
    return shown


class TestMenus:
    def test_open_scene_lists_the_saves_and_opens_one(
        self, editor: Editor, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        shown = click_in(monkeypatch, "town", editor.menus._scene_menu)
        assert {"cave", "town"} <= set(shown)
        assert editor.session is not None
        assert editor.session.scene_io.opened == ["town"]
        assert editor.toasts == []

    def test_add_component_lists_the_components_and_adds_one(
        self, editor: Editor, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        editor.layer.selection.select("root")
        shown = click_in(monkeypatch, "Temper", editor.menus._entity_menu)
        assert "Transform" in shown
        assert editor.session is not None
        root = editor.session.world.get_entity("root")
        assert root is not None and root.has_component(Temper)


class TestShortcuts:
    @pytest.fixture
    def press(self, gui: None, editor: Editor) -> Callable[..., None]:
        def press(key: int, *held: int) -> None:
            for code in (*held, key):
                feed_event(KeyDownEvent(key_code=code))
            imgui.new_frame()
            editor.menus.handle_shortcuts()
            imgui.render()
            for code in (key, *held):
                feed_event(KeyUpEvent(key_code=code))
            for _ in range(3):
                imgui.new_frame()
                editor.menus.handle_shortcuts()
                imgui.render()

        return press

    @pytest.mark.parametrize(
        ("on_macos", "command"),
        [(False, keys.L_CTRL), (True, keys.L_GUI)],
        ids=["ctrl", "cmd"],
    )
    def test_the_edit_menus_keys_do_what_they_say(
        self,
        editor: Editor,
        press: Callable[..., None],
        on_macos: bool,
        command: int,
    ) -> None:
        imgui.get_io().config_mac_osx_behaviors = on_macos
        session = editor.session
        assert session is not None
        world = session.world
        session.apply(SetEnabled("root", False))

        press(keys.Z, command)
        assert world.is_entity_enabled("root") is True
        press(keys.Y, command)
        assert world.is_entity_enabled("root") is False

        editor.layer.selection.select("loose")
        press(keys.D, command)
        assert world.get_entity("loose_copy") is not None
        press(keys.DELETE)
        assert world.get_entity("loose") is None
        editor.layer.selection.select("root")
        press(keys.ESCAPE)
        assert editor.layer.selection.entity_id is None
        press(keys.S, command)
        assert session.scene_io.saved == ["level"]
        assert editor.toasts == []

    def test_a_letter_without_ctrl_is_not_a_shortcut(
        self, editor: Editor, press: Callable[..., None]
    ) -> None:
        press(keys.S)
        assert editor.session is not None
        assert editor.session.scene_io.saved == []

    def test_the_run_menus_keys_play_pause_step_and_stop(
        self, editor: Editor, press: Callable[..., None]
    ) -> None:
        application = editor.play._application
        press(keys.F5)
        assert editor.play.playing and not application.paused
        press(keys.F5)
        assert editor.play.playing and application.paused
        press(keys.F10)
        assert editor.play.pending_steps == 1
        press(keys.F5, keys.L_SHIFT)
        assert not editor.play.playing

    def test_while_playing_the_other_keys_are_the_games(
        self, editor: Editor, press: Callable[..., None]
    ) -> None:
        editor.play.play()
        editor.layer.selection.select("root")
        press(keys.ESCAPE)
        press(keys.DELETE)
        assert editor.layer.selection.entity_id == "root"
        assert editor.toasts == []


class TestPlayTakesACopyFirst:
    """Whatever starts the game, Stop must have a scene to go back to."""

    @pytest.mark.parametrize("start", ["play", "toggle_pause", "request_step"])
    def test_stop_restores_the_scene(self, editor: Editor, start: str) -> None:
        session = editor.session
        assert session is not None
        getattr(editor.play, start)()

        assert editor.play.playing
        assert session.mode is EditorMode.PLAY
        assert editor.play._application.paused is False
        root = session.world.get_entity("root")
        assert root is not None
        root.get_component(Transform).position = Vector2(999, 999)

        editor.play.stop()
        root = session.world.get_entity("root")
        assert root is not None
        assert root.get_component(Transform).position == Vector2(10, 20)

    def test_with_no_scene_open_nothing_runs(self, editor: Editor) -> None:
        editor.session = None
        editor.play.request_step()
        editor.play.toggle_pause()
        assert editor.play._application.paused is True
        assert editor.play.pending_steps == 0

    def test_stop_goes_back_to_the_scene_that_was_played(self, editor: Editor) -> None:
        """The game walked into the next level: the copy is not of that one."""
        level = editor.session
        assert level is not None
        editor.play.play()
        cave = editor.open(other_world(), "cave")
        cave.set_mode(EditorMode.PLAY)
        editor.session = cave

        editor.play.stop()

        assert editor.returned_to == ["level"]
        assert level.world.get_entity("grandchild") is not None
        assert cave.world.get_entity("grandchild") is None

    def test_a_scene_it_cannot_go_back_to_is_reported(self, editor: Editor) -> None:
        said: list[str] = []
        editor.play.report = lambda message, **_: said.append(message)  # type: ignore[method-assign]
        editor.play.play()
        editor.scenes.clear()
        cave = editor.open(other_world(), "cave")
        editor.session = cave
        editor.play.stop()
        assert "level" in said[-1]
        assert cave.world.get_entity("grandchild") is None


class TestPanelsFollowTheScene:
    @pytest.fixture
    def switched(self, editor: Editor) -> tuple[StudioSession, StudioSession]:
        """The session before a switch and after it, each with one edit."""
        old = editor.session
        assert old is not None
        new = editor.open(other_world(), "cave")
        for session in (old, new):
            session.apply(SetEnabled("root", False))
        editor.session = new
        return old, new

    def test_the_history_rewinds_the_scene_on_screen(
        self, editor: Editor, switched: tuple[StudioSession, StudioSession]
    ) -> None:
        old, new = switched
        HistoryPanel(lambda: editor.session)._undo_to(0)
        assert new.world.is_entity_enabled("root") is True
        assert old.world.is_entity_enabled("root") is False
        assert new.journal.tail(1)[0].action == "undo_to"

    def test_the_journal_approves_for_the_scene_on_screen(
        self, editor: Editor, switched: tuple[StudioSession, StudioSession]
    ) -> None:
        _, new = switched
        new.set_approval_mode(ApprovalMode.ASK)
        queued = new.apply(SetEnabled("root", True), actor=Actor.AGENT).pending_id
        assert queued is not None
        JournalPanel(lambda: editor.session)._approve(queued)
        assert new.world.is_entity_enabled("root") is True

    def test_the_palette_runs_on_the_scene_on_screen_as_the_person(
        self, editor: Editor, switched: tuple[StudioSession, StudioSession]
    ) -> None:
        old, new = switched
        palette = CommandPalette(lambda: editor.session, editor.operations)
        palette._selected = "set_enabled"
        palette._arguments = '{"entity_id": "root", "enabled": true}'
        with new.acting_as(Actor.AGENT):
            palette._run()
        assert new.world.is_entity_enabled("root") is True
        assert old.world.is_entity_enabled("root") is False
        assert new.journal.tail(1)[0].actor is Actor.HUMAN

    def test_the_panels_draw_with_no_scene(self, gui: None) -> None:
        context = PanelContext(entity_manager=None, selection=Selection())
        for panel in (HistoryPanel(lambda: None), JournalPanel(lambda: None)):
            imgui.new_frame()
            panel.draw(context)
            imgui.render()


class TestGizmo:
    @pytest.fixture
    def viewport(self, gui: None, editor: Editor) -> Callable[..., TransformGizmo]:
        camera = Camera2D(800, 600)
        gizmo = TransformGizmo(lambda: editor.session)
        panel = ViewportPanel(
            camera_provider=lambda: camera,
            texture_provider=lambda: (1, 800, 600),
            overlays=[gizmo],
        )
        editor.layer.selection.select("root")

        def frame(
            mouse: tuple[float, float], down: bool | None = None
        ) -> TransformGizmo:
            io = imgui.get_io()
            io.add_mouse_pos_event(*mouse)
            if down is not None:
                io.add_mouse_button_event(0, down)
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(640, 480))
            assert editor.session is not None
            panel.draw(
                PanelContext(
                    entity_manager=editor.session.world,
                    selection=editor.layer.selection,
                )
            )
            imgui.render()
            return gizmo

        def grab() -> TransformGizmo:
            """Hold the free handle of `root`, moved a little."""
            from pyguara.studio.viewport.picking import world_to_panel

            for _ in range(3):
                frame((600, 400))
            state = panel.state
            assert editor.session is not None
            root = editor.session.world.get_entity("root")
            assert root is not None
            at = world_to_panel(
                camera,
                root.get_component(Transform).position,
                state.content,
                state.target,
            )
            x, y = at.x + state.content.x, at.y + state.content.y
            frame((x, y))
            frame((x, y), True)
            return frame((x + 30, y + 30))

        grab.frame = frame  # type: ignore[attr-defined]
        return grab

    @staticmethod
    def _root(session: StudioSession) -> Transform:
        root = session.world.get_entity("root")
        assert root is not None
        return root.get_component(Transform)

    def test_nothing_is_grabbed_while_playing(
        self, editor: Editor, viewport: Callable[..., TransformGizmo]
    ) -> None:
        assert editor.session is not None
        editor.session.set_mode(EditorMode.PLAY)
        assert viewport().dragging is False
        assert self._root(editor.session).position == Vector2(10, 20)

    def test_play_puts_back_a_drag_that_was_going_on(
        self, editor: Editor, viewport: Callable[..., TransformGizmo]
    ) -> None:
        session = editor.session
        assert session is not None
        assert viewport().dragging
        assert self._root(session).position != Vector2(10, 20)
        session.set_mode(EditorMode.PLAY)
        gizmo = viewport.frame((300, 300))  # type: ignore[attr-defined]
        assert gizmo.dragging is False
        assert self._root(session).position == Vector2(10, 20)

    def test_a_switch_ends_a_drag_in_the_scene_it_began_in(
        self, editor: Editor, viewport: Callable[..., TransformGizmo]
    ) -> None:
        old = editor.session
        assert old is not None
        assert viewport().dragging
        new = editor.open(other_world(), "cave")
        editor.session = new
        gizmo = viewport.frame((300, 300))  # type: ignore[attr-defined]
        assert gizmo.dragging is False
        assert self._root(old).position == Vector2(10, 20)
        assert self._root(new).position == Vector2(500, 0)


class TestInspector:
    @pytest.fixture
    def draw(
        self, gui: None, editor: Editor, monkeypatch: pytest.MonkeyPatch
    ) -> Callable[[], list[str]]:
        """Draw the Inspector on `root` and return the text it showed."""
        assert editor.session is not None
        root = editor.session.world.get_entity("root")
        assert root is not None
        root.add_component(Temper())
        editor.layer.selection.select("root")
        monkeypatch.setattr(imgui, "collapsing_header", lambda *a, **k: True)
        shown: list[str] = []
        real = imgui.text_disabled
        monkeypatch.setattr(
            imgui, "text_disabled", lambda text: (shown.append(text), real(text))
        )
        panel = InspectorPanel(attachment=editor)

        def draw() -> list[str]:
            shown.clear()
            assert editor.session is not None
            imgui.new_frame()
            panel.draw(
                PanelContext(
                    entity_manager=editor.session.world,
                    selection=editor.layer.selection,
                )
            )
            imgui.render()
            return shown

        return draw

    def test_a_transform_is_edited(
        self,
        editor: Editor,
        draw: Callable[[], list[str]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            imgui,
            "drag_float2",
            lambda label, value, *a: (label == "position", [4.0, 5.0]),
        )
        draw()
        assert editor.session is not None
        root = editor.session.world.get_entity("root")
        assert root is not None
        assert root.get_component(Transform).position == Vector2(4, 5)

    def test_private_state_is_not_shown(self, draw: Callable[[], list[str]]) -> None:
        assert not [text for text in draw() if text.startswith("_")]

    def test_an_enum_is_picked_from_its_members(
        self,
        editor: Editor,
        draw: Callable[[], list[str]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        offered: list[list[str]] = []

        def combo(_label: str, _index: int, items: list[str]) -> tuple[bool, int]:
            offered.append(items)
            return True, 1

        monkeypatch.setattr(imgui, "combo", combo)
        draw()
        assert offered[0] == ["CALM", "ANGRY"]
        assert editor.session is not None
        root = editor.session.world.get_entity("root")
        assert root is not None
        assert root.get_component(Temper).mood is Mood.ANGRY

    def test_a_drag_is_one_entry_and_the_next_drag_another(
        self,
        editor: Editor,
        draw: Callable[[], list[str]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        grabbed = False
        dragged: list[float] = []

        def drag_float(label: str, value: float, *_args: Any) -> tuple[bool, float]:
            if label != "speed" or not dragged:
                return False, value
            return True, dragged.pop(0)

        monkeypatch.setattr(imgui, "drag_float", drag_float)
        monkeypatch.setattr(imgui, "is_item_activated", lambda: grabbed)
        for values in ([2.0, 3.0, 4.0], [5.0, 6.0]):
            dragged[:] = values
            grabbed = True
            draw()
            grabbed = False
            while dragged:
                draw()

        session = editor.session
        assert session is not None
        assert len(session.stack.undo_labels) == 2
        root = session.world.get_entity("root")
        assert root is not None
        session.undo()
        assert root.get_component(Temper).speed == 4.0
        session.undo()
        assert root.get_component(Temper).speed == 1.0

    def test_while_playing_it_says_so_and_does_not_edit(
        self, editor: Editor, draw: Callable[[], list[str]]
    ) -> None:
        assert editor.session is not None
        editor.session.set_mode(EditorMode.PLAY)
        assert "Playing. Press Stop to edit." in draw()


def test_a_real_field_holding_a_whole_number_takes_fractions(
    gui: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(imgui, "drag_float", lambda *_args: (True, 1.5))
    imgui.new_frame()
    edited = ValueEditor().draw("k", "speed", 1, real=True)
    imgui.render()
    assert edited is not None and edited.value == 1.5


def test_the_history_panel_refuses_while_playing(editor: Editor) -> None:
    session = editor.session
    assert session is not None
    session.apply(SetField("root", Transform, "rotation", 1.0))
    session.set_mode(EditorMode.PLAY)
    HistoryPanel(lambda: session)._undo_to(0)
    assert len(session.stack.undo_labels) == 1
