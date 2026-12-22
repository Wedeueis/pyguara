"""What the UI uses stays out of the game, and a menu works without a mouse."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from pyguara.application.bootstrap import create_headless_application
from pyguara.common.types import Vector2
from pyguara.events.dispatcher import EventDispatcher
from pyguara.events.input import (
    KeyDownEvent,
    KeyUpEvent,
    MouseButtonEvent,
    MouseWheelEvent,
    TextInputEvent,
)
from pyguara.events.window import WindowFocusEvent
from pyguara.input import keys
from pyguara.input.events import GamepadAxisEvent, GamepadButtonEvent, OnActionEvent
from pyguara.input.manager import InputManager
from pyguara.input.types import ActionType, GamepadAxis, GamepadButton, InputDevice
from pyguara.ui.components.button import Button
from pyguara.ui.components.checkbox import Checkbox
from pyguara.ui.components.panel import Panel
from pyguara.ui.components.slider import Slider
from pyguara.ui.components.text import Label
from pyguara.ui.components.text_input import TextInput
from pyguara.ui.manager import UIManager
from pyguara.ui.types import UILayer

W, A, D = ord("w"), ord("a"), ord("d")


class _Game:
    """A running application, its input as a player gives it, and what it heard."""

    def __init__(self) -> None:
        self.app = create_headless_application()
        self.input = self.app.container.get(InputManager)
        self.ui = self.app.container.get(UIManager)
        self.window = self.app._window
        self.heard: list[tuple[str, float]] = []
        self.app.container.get(EventDispatcher).subscribe(OnActionEvent, self._hear)
        for name, device, code in (
            ("fire", InputDevice.MOUSE, 1),
            ("aim", InputDevice.MOUSE, 3),
            ("jump", InputDevice.KEYBOARD, keys.SPACE),
            ("jump", InputDevice.GAMEPAD, GamepadButton.A.value),
            ("left", InputDevice.KEYBOARD, A),
            ("right", InputDevice.KEYBOARD, D),
            ("up", InputDevice.KEYBOARD, W),
            ("down", InputDevice.KEYBOARD, keys.DOWN),
        ):
            self.input.register_action(name, ActionType.HOLD)
            self.input.bind_input(device, code, name)

    def _hear(self, event: OnActionEvent) -> None:
        self.heard.append((event.action_name, event.value))

    def send(self, *events: object) -> None:
        for event in events:
            self.window.post_event(event)
        self.app._process_input(1 / 60)

    def click(self, x: int, y: int, button: int = 1) -> None:
        self.send(
            MouseButtonEvent(button=button, x=x, y=y, is_down=True),
            MouseButtonEvent(button=button, x=x, y=y, is_down=False),
        )

    def key(self, code: int) -> None:
        self.send(KeyDownEvent(key_code=code), KeyUpEvent(key_code=code))

    def pad(self, button: GamepadButton, down: bool) -> None:
        self.app.container.get(EventDispatcher).dispatch(
            GamepadButtonEvent(controller_id=0, button=button, is_pressed=down)
        )

    def stick(self, axis: GamepadAxis, value: float) -> None:
        self.app.container.get(EventDispatcher).dispatch(
            GamepadAxisEvent(controller_id=0, axis=axis, value=value)
        )

    def button(self, name: str, x: int, y: int, layer: int = UILayer.CONTENT) -> Button:
        button = Button(name, Vector2(x, y), Vector2(100, 40))
        self.ui.add_element(button, layer)
        return button


@pytest.fixture
def game() -> Iterator[_Game]:
    running = _Game()
    yield running
    running.app.shutdown()


# -- Clicks and keys -----------------------------------------------------------


def test_a_click_on_a_hud_button_does_not_fire(game: _Game) -> None:
    clicked: list[object] = []
    game.button("pause", 0, 0, UILayer.HUD).on_click = clicked.append
    game.click(10, 10)
    assert (len(clicked), game.heard) == (1, [])

    game.click(300, 300)
    assert (len(clicked), game.heard) == (1, [("fire", 1.0), ("fire", 0.0)])


def test_a_right_click_on_a_panel_does_not_aim(game: _Game) -> None:
    game.ui.add_element(Panel(Vector2(0, 0), Vector2(200, 200)), UILayer.HUD)
    game.click(50, 50, button=3)

    assert game.heard == []


def test_a_click_goes_through_a_label(game: _Game) -> None:
    label = Label("score", Vector2(0, 0))
    label.rect.width, label.rect.height = 800, 40
    game.ui.add_element(label, UILayer.HUD)
    game.click(50, 10)

    assert game.heard == [("fire", 1.0), ("fire", 0.0)]


def test_a_shot_let_go_over_a_button_still_ends(game: _Game) -> None:
    game.button("pause", 0, 0, UILayer.HUD)
    game.send(MouseButtonEvent(button=1, x=300, y=300, is_down=True))
    game.send(MouseButtonEvent(button=1, x=10, y=10, is_down=False))

    assert game.heard == [("fire", 1.0), ("fire", 0.0)]


def test_space_jumps_after_a_hud_button_was_clicked(game: _Game) -> None:
    clicked: list[object] = []
    game.button("pause", 0, 0, UILayer.HUD).on_click = clicked.append
    game.click(10, 10)
    game.key(keys.SPACE)

    assert (len(clicked), game.heard) == (1, [("jump", 1.0), ("jump", 0.0)])


def test_space_on_a_menus_button_only_presses_it(game: _Game) -> None:
    pressed: list[object] = []
    button = game.button("play", 0, 0)
    button.on_click = pressed.append
    game.ui.set_focus(button)
    game.key(keys.SPACE)

    assert (len(pressed), game.heard) == (1, [])


def test_typing_a_name_does_not_walk(game: _Game) -> None:
    field = TextInput(Vector2(0, 0), 200)
    game.ui.add_element(field)
    game.ui.set_focus(field)
    game.send(TextInputEvent(text="d"), KeyDownEvent(key_code=D))
    game.send(KeyUpEvent(key_code=D))

    assert (field.text, game.heard) == ("d", [])


def test_the_wheel_reaches_what_listens_for_it(game: _Game) -> None:
    turns: list[float] = []
    game.app.container.get(EventDispatcher).subscribe(
        MouseWheelEvent, lambda event: turns.append(event.y)
    )
    game.send(MouseWheelEvent(x=0.0, y=1.0))

    assert turns == [1.0]


# -- Losing the window -----------------------------------------------------------


def test_losing_focus_lets_go_and_tells_the_game(game: _Game) -> None:
    focus: list[bool] = []
    game.app.container.get(EventDispatcher).subscribe(
        WindowFocusEvent, lambda event: focus.append(event.focused)
    )
    game.send(
        KeyDownEvent(key_code=D), MouseButtonEvent(button=1, x=9, y=9, is_down=True)
    )
    game.send(WindowFocusEvent(focused=False))

    assert game.heard[2:] == [("right", 0.0), ("fire", 0.0)]
    assert not game.input.is_held("right")
    game.send(WindowFocusEvent(focused=True))
    assert focus == [False, True]


# -- A pad ----------------------------------------------------------------------


def test_a_pad_moves_through_a_menu_and_presses(game: _Game) -> None:
    pressed: list[str] = []
    for index, name in enumerate(("play", "options", "quit")):
        game.button(name, 0, 50 * index).on_click = lambda b: pressed.append(b.text)
    for button in (GamepadButton.DPAD_DOWN, GamepadButton.DPAD_DOWN, GamepadButton.A):
        game.pad(button, True)
        game.pad(button, False)

    assert (pressed, game.heard) == (["options"], [])


def test_a_pad_plays_when_only_the_hud_is_up(game: _Game) -> None:
    game.button("pause", 0, 0, UILayer.HUD)
    game.pad(GamepadButton.DPAD_DOWN, True)
    game.pad(GamepadButton.A, True)

    assert game.ui.focused_element is None
    assert game.heard == [("jump", 1.0)]


def test_a_held_stick_steps_once_then_repeats(game: _Game) -> None:
    rows = [game.button(str(index), 0, 50 * index) for index in range(6)]
    game.ui.set_focus(rows[0])
    for value in (0.5, 0.8, 1.0):
        game.stick(GamepadAxis.LEFT_STICK_Y, value)
    assert game.ui.focused_element is rows[1]

    for _ in range(int(0.5 * 60)):
        game.ui.update(1 / 60)
    assert game.ui.focused_element is rows[2]
    game.stick(GamepadAxis.LEFT_STICK_Y, 0.0)
    for _ in range(60):
        game.ui.update(1 / 60)
    assert game.ui.focused_element is rows[2]


def test_arrows_move_by_where_things_are(game: _Game) -> None:
    grid = {
        (column, row): game.button(f"{column}{row}", 110 * column, 50 * row)
        for row in range(3)
        for column in range(3)
    }
    game.ui.set_focus(grid[1, 1])
    for code, cell in (
        (keys.UP, (1, 0)),
        (keys.RIGHT, (2, 0)),
        (keys.DOWN, (2, 1)),
        (keys.DOWN, (2, 2)),
        (keys.DOWN, (2, 0)),
        (keys.LEFT, (1, 0)),
    ):
        game.key(code)
        assert game.ui.focused_element is grid[cell]


def test_a_pad_works_a_slider_and_a_checkbox(game: _Game) -> None:
    slider = Slider(Vector2(0, 0), step=0.25)
    box = Checkbox("vsync", Vector2(0, 50))
    game.ui.add_element(slider)
    game.ui.add_element(box)
    game.ui.set_focus(slider)
    slider.set_value(0.5)
    game.pad(GamepadButton.DPAD_RIGHT, True)
    game.pad(GamepadButton.DPAD_RIGHT, False)
    assert slider.value == 0.75

    game.pad(GamepadButton.DPAD_DOWN, True)
    game.pad(GamepadButton.A, True)
    assert box.checked


# -- Movement --------------------------------------------------------------------


def test_the_vector_of_four_keys(game: _Game) -> None:
    def vector() -> tuple[float, float]:
        found = game.input.get_vector("left", "right", "up", "down")
        return found.x, found.y

    assert vector() == (0.0, 0.0)
    game.send(KeyDownEvent(key_code=D))
    assert vector() == (1.0, 0.0)
    game.send(KeyDownEvent(key_code=W))
    assert vector() == pytest.approx((0.7071, -0.7071), abs=1e-3)
    game.send(KeyDownEvent(key_code=A))
    assert vector() == (0.0, -1.0)


def test_the_vector_of_a_stick(game: _Game) -> None:
    for name, axis in (
        ("walk_left", GamepadAxis.LEFT_STICK_X),
        ("walk_right", GamepadAxis.LEFT_STICK_X),
        ("walk_up", GamepadAxis.LEFT_STICK_Y),
        ("walk_down", GamepadAxis.LEFT_STICK_Y),
    ):
        game.input.register_action(name, ActionType.ANALOG)
        game.input.bind_input(InputDevice.GAMEPAD, axis.value, name)
    game.stick(GamepadAxis.LEFT_STICK_X, -0.5)
    names = ("walk_left", "walk_right", "walk_up", "walk_down")
    assert game.input.get_vector(*names) == Vector2(-0.5, 0.0)

    # The pad's A has the number of the stick's X, and is not a walk.
    game.stick(GamepadAxis.LEFT_STICK_X, 0.0)
    game.pad(GamepadButton.A, True)
    assert game.input.get_vector(*names) == Vector2(0.0, 0.0)


def test_an_action_nobody_registered_is_named(game: _Game) -> None:
    with pytest.raises(KeyError, match="dance"):
        game.input.get_axis("left", "dance")
