"""Which element a pointer, a key or a stick reaches, and which it does not.

A widget that cannot be seen cannot be used: scrolled out of its viewport,
hidden, disabled, or behind an open modal. And one that has no use for a
click lets it through to what is behind.
"""

from __future__ import annotations

from typing import Any

import pytest

from pyguara.common.types import Rect, Vector2
from pyguara.events.dispatcher import EventDispatcher
from pyguara.events.input import MouseWheelEvent, TextInputEvent
from pyguara.graphics.backends.headless_renderer import HeadlessUIRenderer
from pyguara.input import keys
from pyguara.input.backends.null_backend import NullInputBackend
from pyguara.input.events import (
    GamepadAxisEvent,
    GamepadButtonEvent,
    GamepadDisconnectedEvent,
    OnActionEvent,
    OnMouseEvent,
    OnRawKeyEvent,
)
from pyguara.input.manager import InputManager
from pyguara.input.types import (
    ActionType,
    GamepadAxis,
    GamepadButton,
    InputDevice,
)
from pyguara.ui.base import UIElement
from pyguara.ui.components.button import Button
from pyguara.ui.components.panel import Panel
from pyguara.ui.components.slider import Slider
from pyguara.ui.components.text import Label
from pyguara.ui.components.text_input import TextInput
from pyguara.ui.layout import BoxContainer, ScrollContainer
from pyguara.ui.manager import UIManager
from pyguara.ui.types import UIElementState, UILayer

pytestmark = pytest.mark.unit


@pytest.fixture
def events() -> EventDispatcher:
    return EventDispatcher()


@pytest.fixture
def ui(events: EventDispatcher) -> UIManager:
    manager = UIManager(events)
    manager.set_screen_size(800, 600)
    return manager


def _button(x: int = 0, y: int = 0, width: int = 100, height: int = 40) -> Any:
    """A button that counts its clicks."""
    button: Any = Button("b", Vector2(x, y), Vector2(width, height))
    button.clicks = 0

    def count(_: UIElement) -> None:
        button.clicks += 1

    button.on_click = count
    return button


def _mouse(
    events: EventDispatcher,
    x: int,
    y: int,
    *,
    down: bool | None = None,
    button: int = 1,
) -> OnMouseEvent:
    """Move to a point, or press or release there."""
    event = OnMouseEvent(
        position=(x, y),
        button=0 if down is None else button,
        is_down=bool(down),
        is_motion=down is None,
    )
    events.dispatch(event)
    return event


def _click(events: EventDispatcher, x: int, y: int, button: int = 1) -> OnMouseEvent:
    press = _mouse(events, x, y, down=True, button=button)
    _mouse(events, x, y, down=False, button=button)
    return press


def _key(
    events: EventDispatcher, code: int, *modifiers: int, down: bool = True
) -> OnRawKeyEvent:
    event = OnRawKeyEvent(key_code=code, is_down=down, modifiers=set(modifiers))
    events.dispatch(event)
    return event


# -- viewports --


def _scrolled_list(ui: UIManager) -> tuple[ScrollContainer, list[Any]]:
    """Five 40 px buttons in an 80 px viewport at y=100: two of them show."""
    scroll = ScrollContainer(Vector2(0, 100), Vector2(100, 80), scroll_speed=40)
    buttons = [_button() for _ in range(5)]
    for button in buttons:
        scroll.add_child(button)
    ui.add_element(scroll)
    ui.render(HeadlessUIRenderer())
    return scroll, buttons


def test_what_is_scrolled_out_of_view_cannot_be_clicked(
    ui: UIManager, events: EventDispatcher
) -> None:
    scroll, buttons = _scrolled_list(ui)
    below = _button(y=200)
    ui.add_element(below, UILayer.BACKDROP)

    _click(events, 50, 220)  # where the third button would be, below the view

    assert below.clicks == 1
    assert [button.clicks for button in buttons] == [0] * 5
    assert scroll.hit_test(Vector2(50, 220)) is scroll
    assert scroll.hit_test(Vector2(50, 110)) is buttons[0]


def test_what_scrolls_into_view_can_be_clicked(
    ui: UIManager, events: EventDispatcher
) -> None:
    _, buttons = _scrolled_list(ui)
    _mouse(events, 50, 110)
    events.dispatch(MouseWheelEvent(x=0, y=-2))
    ui.render(HeadlessUIRenderer())

    _click(events, 50, 110)

    assert [button.clicks for button in buttons] == [0, 0, 1, 0, 0]


def test_a_child_is_not_hovered_outside_the_viewport(
    ui: UIManager, events: EventDispatcher
) -> None:
    _, buttons = _scrolled_list(ui)
    _mouse(events, 50, 170)
    assert buttons[1].state == UIElementState.HOVERED

    _mouse(events, 50, 190)  # the third button's rect, clipped away

    assert {button.state for button in buttons} == {UIElementState.NORMAL}


def test_a_slider_dragged_out_of_its_viewport_still_follows(
    ui: UIManager, events: EventDispatcher
) -> None:
    scroll = ScrollContainer(Vector2(0, 0), Vector2(100, 40))
    slider = Slider(Vector2(0, 0), width=100)
    scroll.add_child(slider)
    ui.add_element(scroll)
    ui.render(HeadlessUIRenderer())

    _mouse(events, 10, 10, down=True)
    _mouse(events, 80, 300)
    assert slider.value == pytest.approx(0.8)

    _mouse(events, 80, 300, down=False)
    _mouse(events, 20, 10)
    assert slider.value == pytest.approx(0.8)


# -- elements with no use for a click --


@pytest.mark.parametrize(
    "front",
    [
        BoxContainer(Vector2(0, 0), Vector2(800, 600)),
        Label("title", Vector2(0, 0), width=800),
    ],
)
def test_a_click_passes_through_what_has_no_use_for_it(
    ui: UIManager, events: EventDispatcher, front: UIElement
) -> None:
    button = _button()
    ui.add_element(button)
    front.rect = Rect(0, 0, 800, 600)
    ui.add_element(front)

    _click(events, 20, 20)

    assert button.clicks == 1
    assert ui.focused_element is button


def test_a_panel_keeps_a_click_from_what_is_behind(
    ui: UIManager, events: EventDispatcher
) -> None:
    button = _button()
    ui.add_element(button)
    ui.add_element(Panel(Vector2(0, 0), Vector2(200, 200)))

    assert _click(events, 20, 20).consumed
    assert button.clicks == 0


def test_a_label_over_a_button_does_not_take_its_focus(
    ui: UIManager, events: EventDispatcher
) -> None:
    box = BoxContainer(Vector2(0, 0), Vector2(100, 40))
    button = _button()
    label = Label("caption", Vector2(0, 0), width=100)
    box.add_child(button)
    box.add_child(label)
    ui.add_element(box)
    label.rect = Rect(0, 0, 100, 40)

    _click(events, 20, 20)

    assert ui.focused_element is button


# -- modals --


def test_a_modal_keeps_the_pointer_from_what_is_behind(
    ui: UIManager, events: EventDispatcher
) -> None:
    hud = _button()
    ui.add_element(hud, UILayer.HUD)
    _mouse(events, 20, 20)
    assert hud.state == UIElementState.HOVERED

    dialog = _button(x=300)
    ui.add_element(dialog, UILayer.OVERLAY)
    _mouse(events, 21, 21)
    assert hud.state == UIElementState.NORMAL

    # The click does nothing, in the game behind either.
    assert _click(events, 20, 20).consumed
    assert hud.clicks == 0

    ui.remove_element(dialog)
    _click(events, 20, 20)
    assert hud.clicks == 1


def test_a_press_is_let_go_of_when_a_modal_opens(
    ui: UIManager, events: EventDispatcher
) -> None:
    slider = Slider(Vector2(0, 0), width=100)
    held = _button(y=100)
    ui.add_element(slider)
    ui.add_element(held)
    _mouse(events, 50, 10, down=True)
    dialog = _button(x=300)
    ui.add_element(dialog, UILayer.OVERLAY)

    _mouse(events, 90, 10)
    ui.remove_element(dialog)
    _mouse(events, 10, 10)

    assert slider.value == pytest.approx(0.5)


def test_a_field_behind_a_modal_hears_no_keys_and_no_text(
    ui: UIManager, events: EventDispatcher
) -> None:
    field = TextInput(Vector2(0, 0))
    ui.add_element(field)
    ui.set_focus(field)
    events.dispatch(TextInputEvent(text="ab"))
    dialog = _button(x=300)
    ui.add_element(dialog, UILayer.OVERLAY)

    events.dispatch(TextInputEvent(text="c"))
    _key(events, keys.BACKSPACE)
    assert field.text == "ab"

    ui.remove_element(dialog)
    events.dispatch(TextInputEvent(text="c"))
    assert field.text == "abc"


def test_a_field_on_the_hud_is_typed_into_while_no_modal_is_open(
    ui: UIManager, events: EventDispatcher
) -> None:
    """The keyboard walks past the HUD, but a clicked chat line is wanted."""
    field = TextInput(Vector2(0, 0))
    ui.add_element(field, UILayer.HUD)
    # A notice over it that nobody can answer is not a modal.
    ui.add_element(Label("saved", Vector2(300, 0)), UILayer.OVERLAY)

    _click(events, 20, 10)
    events.dispatch(TextInputEvent(text="hi"))

    assert field.text == "hi"


# -- focus on what is gone, hidden or disabled --


def test_removing_a_container_drops_the_focus_inside_it(
    ui: UIManager, events: EventDispatcher
) -> None:
    box = BoxContainer(Vector2(0, 0), Vector2(200, 200))
    field = TextInput(Vector2(0, 0))
    box.add_child(field)
    ui.add_element(box)
    ui.set_focus(field)

    ui.remove_element(box)

    assert ui.focused_element is None
    assert not field.active


@pytest.mark.parametrize("attribute", ["visible", "enabled"])
def test_a_hidden_or_disabled_field_takes_nothing(
    ui: UIManager, events: EventDispatcher, attribute: str
) -> None:
    box = BoxContainer(Vector2(0, 0), Vector2(200, 40))
    field = TextInput(Vector2(0, 0))
    box.add_child(field)
    ui.add_element(box)
    ui.set_focus(field)

    for off in (box, field):
        setattr(off, attribute, False)
        events.dispatch(TextInputEvent(text="x"))
        _key(events, keys.HOME)
        setattr(off, attribute, True)
    assert field.text == ""

    ui.set_focus(None)
    setattr(field, attribute, False)
    _click(events, 20, 10)
    assert ui.focused_element is None
    assert not field.active
    assert not field.insert_text("x")


def test_only_the_left_button_works_a_field_or_a_slider(
    ui: UIManager, events: EventDispatcher
) -> None:
    field = TextInput(Vector2(0, 0))
    slider = Slider(Vector2(0, 100), width=100)
    ui.add_element(field)
    ui.add_element(slider)
    field.set_text("hello")
    field.select_all()

    _mouse(events, 20, 10, down=True, button=3)
    _mouse(events, 60, 110, down=True, button=3)
    _mouse(events, 90, 110)

    assert field.selected_text == "hello"
    assert slider.value == 0.0


# -- modifiers --


def test_a_held_shift_arrow_goes_on_selecting(
    ui: UIManager, events: EventDispatcher
) -> None:
    field = TextInput(Vector2(0, 0))
    ui.add_element(field)
    ui.set_focus(field)
    field.insert_text("abcdef")
    _key(events, keys.L_SHIFT)  # as winit sends it: not in its own modifiers
    _key(events, keys.LEFT, keys.MOD_SHIFT)

    ui.update(0.5)
    ui.update(0.2)
    assert field.selected_text == "def"

    # Letting go of shift, and not of the arrow, moves the caret again.
    _key(events, keys.L_SHIFT, keys.MOD_SHIFT, down=False)
    ui.update(0.2)
    assert field.selected_text == ""


def test_ctrl_is_not_shift_and_altgr_types(
    ui: UIManager, events: EventDispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("pyguara.ui.components.text_input._SHORTCUT", keys.MOD_CTRL)
    field = TextInput(Vector2(0, 0))
    ui.add_element(field)
    ui.set_focus(field)
    field.insert_text("abc")

    _key(events, keys.LEFT, keys.MOD_ALT)
    assert field.selected_text == ""
    _key(events, keys.A, keys.MOD_CTRL, keys.MOD_ALT)
    assert field.selected_text == ""
    _key(events, keys.A, keys.MOD_CTRL)
    assert field.selected_text == "abc"


# -- sticks --


def _stick(events: EventDispatcher, value: float) -> bool:
    event = GamepadAxisEvent(
        controller_id=0, axis=GamepadAxis.LEFT_STICK_Y, value=value
    )
    events.dispatch(event)
    return event.consumed


def test_a_stick_that_moves_the_focus_is_the_menus_until_let_go(
    ui: UIManager, events: EventDispatcher
) -> None:
    first, second = _button(), _button(y=50)
    ui.add_element(first)
    ui.add_element(second)
    ui.set_focus(first)

    assert not _stick(events, 0.3)
    assert _stick(events, 0.9)
    assert ui.focused_element is second
    ui.clear()  # the menu closes with the stick still pushed
    assert _stick(events, 0.95)
    assert _stick(events, 0.2)
    assert not _stick(events, 0.0)
    assert not _stick(events, 0.9)


def test_a_stick_the_menu_uses_does_not_drive_the_game(
    ui: UIManager, events: EventDispatcher
) -> None:
    game = InputManager(events, NullInputBackend())
    game.register_action("walk", ActionType.ANALOG)
    game.bind_input(InputDevice.GAMEPAD, GamepadAxis.LEFT_STICK_Y, "walk")
    walked: list[float] = []
    events.subscribe(OnActionEvent, lambda event: walked.append(event.value))

    ui.add_element(_button())
    _stick(events, 0.9)
    assert set(walked) <= {0.0}

    ui.clear()
    _stick(events, 0.0)
    _stick(events, 0.9)
    assert walked[-1] == pytest.approx(0.9)


def test_an_unplugged_pad_stops_moving_the_focus(
    ui: UIManager, events: EventDispatcher
) -> None:
    buttons = [_button(y=50 * row) for row in range(4)]
    for button in buttons:
        ui.add_element(button)
    ui.set_focus(buttons[0])

    for hold in (
        GamepadAxisEvent(controller_id=0, axis=GamepadAxis.LEFT_STICK_Y, value=1.0),
        GamepadButtonEvent(
            controller_id=0, button=GamepadButton.DPAD_DOWN, is_pressed=True
        ),
    ):
        events.dispatch(hold)
        moved_to = ui.focused_element
        events.dispatch(GamepadDisconnectedEvent(controller_id=0))
        ui.update(5.0)
        assert ui.focused_element is moved_to


# -- dispose --


def test_a_disposed_manager_hears_nothing(
    ui: UIManager, events: EventDispatcher
) -> None:
    button = _button()
    ui.add_element(button)
    ui.shutdown()
    ui.shutdown()
    assert ui.elements() == []

    ui.add_element(button)
    _click(events, 20, 20)
    _key(events, keys.TAB)
    _stick(events, 1.0)

    assert button.clicks == 0
    assert ui.focused_element is None
