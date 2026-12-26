"""What is held is let go of, wherever it was pressed, and a stick is a stick."""

from __future__ import annotations

from typing import Any

import pytest

from pyguara.common.types import Vector2
from pyguara.events.dispatcher import EventDispatcher
from pyguara.events.input import (
    KeyDownEvent,
    KeyUpEvent,
    MouseButtonEvent,
    MouseMotionEvent,
)
from pyguara.input import keys
from pyguara.input.binding import KeyBindingManager
from pyguara.input.coop import PlayerRouter
from pyguara.input.events import (
    GamepadAxisEvent,
    OnActionEvent,
    OnMouseEvent,
    OnRawKeyEvent,
)
from pyguara.input.gamepad import GamepadManager
from pyguara.input.gestures import DoubleTap
from pyguara.input.manager import InputManager
from pyguara.input.types import (
    ActionType,
    ConflictResolution,
    GamepadAxis,
    GamepadButton,
    GamepadConfig,
    InputContext,
    InputDevice,
)

STICK_X = GamepadAxis.LEFT_STICK_X
STICK_Y = GamepadAxis.LEFT_STICK_Y


class Pad:
    """An `IJoystick` whose state a test sets."""

    def __init__(self, instance_id: int = 0) -> None:
        self.instance_id = instance_id
        self.down: set[GamepadButton] = set()
        self.axes: dict[GamepadAxis, float] = {}
        self.rumbles: list[tuple[float, float, int]] = []

    def init(self) -> None: ...
    def quit(self) -> None: ...

    def get_instance_id(self) -> int:
        return self.instance_id

    def get_name(self) -> str:
        return f"pad {self.instance_id}"

    def get_numbuttons(self) -> int:
        return len(GamepadButton)

    def get_numaxes(self) -> int:
        return len(GamepadAxis)

    def get_button(self, button_index: int) -> bool:
        return GamepadButton(button_index) in self.down

    def get_axis(self, axis_index: int) -> float:
        return self.axes.get(GamepadAxis(axis_index), 0.0)

    def rumble(self, low: float, high: float, duration_ms: int) -> bool:
        self.rumbles.append((low, high, duration_ms))
        return True


class Backend:
    """An `IInputBackend` with the pads a test plugs in."""

    def __init__(self, *pads: Pad) -> None:
        self.pads = list(pads)
        self.open = False
        self.counted = 0

    def init_joysticks(self) -> None:
        self.open = True

    def quit_joysticks(self) -> None:
        self.open = False

    def is_initialized(self) -> bool:
        return self.open

    def get_joystick_count(self) -> int:
        self.counted += 1
        return len(self.pads)

    def get_joystick(self, device_index: int) -> Pad:
        return self.pads[device_index]


class Rig:
    """An `InputManager` with one pad, and every action event it sends."""

    def __init__(self, *, router: bool = False, config: Any = None) -> None:
        self.dispatcher = EventDispatcher()
        self.pad = Pad()
        self.backend = Backend(self.pad)
        self.router = PlayerRouter(self.dispatcher) if router else None
        self.manager = InputManager(
            self.dispatcher, self.backend, config, player_router=self.router
        )
        self.sent: list[tuple[str, float]] = []
        self.dispatcher.subscribe(
            OnActionEvent, lambda e: self.sent.append((e.action_name, e.value))
        )

    def action(self, name: str, kind: ActionType, *codes: Any, **more: Any) -> None:
        """Register an action and bind it to keys, buttons or axes."""
        self.manager.register_action(name, kind)
        for code in codes:
            device = (
                InputDevice.KEYBOARD if isinstance(code, int) else InputDevice.GAMEPAD
            )
            self.manager.bind_input(device, code, name, **more)

    def key(self, code: int, down: bool) -> None:
        """Press or release a key."""
        event = KeyDownEvent if down else KeyUpEvent
        self.manager.process_event(event(key_code=code))

    def push(self, axis: GamepadAxis, value: float) -> None:
        """Move an axis of the pad, and read it."""
        self.pad.axes[axis] = value
        self.manager.update()

    def unplug(self) -> None:
        """Take the pad out, and notice."""
        self.backend.pads.clear()
        self.manager.update()


# --- buttons and axes ---------------------------------------------------------


def test_a_button_and_an_axis_of_one_number_are_two_bindings() -> None:
    """`A` is button 0 and the left stick is axis 0."""
    rig = Rig()
    rig.action("jump", ActionType.PRESS, GamepadButton.A)
    rig.action("steer", ActionType.ANALOG, STICK_X)

    rig.manager.bindings.rebind(
        "fire",
        InputDevice.GAMEPAD,
        GamepadButton.A,
        InputContext.GAMEPLAY,
        ConflictResolution.UNBIND,
    )

    rig.push(STICK_X, 1.0)
    assert rig.sent == [("steer", 1.0)]
    rig.pad.down.add(GamepadButton.A)
    rig.manager.update()
    assert rig.manager.is_held("steer") is False


def test_a_bare_number_for_an_analog_action_on_a_pad_is_refused() -> None:
    """It used to mean the axis; guessing would bind the button in silence."""
    rig = Rig()
    rig.manager.register_action("steer", ActionType.ANALOG)
    with pytest.raises(ValueError, match="GamepadAxis"):
        rig.manager.bind_input(InputDevice.GAMEPAD, 0, "steer")


@pytest.mark.parametrize(
    ("device", "code"),
    [(InputDevice.KEYBOARD, STICK_X), (InputDevice.MOUSE, GamepadButton.A)],
)
def test_a_device_without_such_a_control_is_refused(device: Any, code: Any) -> None:
    with pytest.raises(ValueError, match="has no"):
        KeyBindingManager().bind(device, code, "jump")


def test_bindings_saved_before_axes_were_told_apart_still_work() -> None:
    """Which one was meant follows from the action."""
    rig = Rig()
    rig.manager.register_action("steer", ActionType.ANALOG)
    rig.manager.register_action("jump", ActionType.PRESS)
    pad0 = [{"device": "GAMEPAD", "code": 0}]
    rig.manager.bindings.import_bindings(
        {"version": 1, "bindings": {"gameplay": {"steer": pad0, "jump": pad0}}}
    )

    rig.push(STICK_X, 1.0)
    rig.pad.down.add(GamepadButton.A)
    rig.manager.update()

    assert rig.sent == [("steer", 1.0), ("jump", 1.0)]
    saved = rig.manager.bindings.export_bindings()
    rig.manager.bindings.import_bindings(saved)
    assert rig.manager.bindings.export_bindings() == saved


def test_a_capture_does_not_wait_for_an_axis() -> None:
    rig = Rig()
    rig.manager.register_action("jump", ActionType.PRESS)
    with pytest.raises(ValueError, match="axis"):
        rig.manager.capture_binding("jump", devices=(InputDevice.GAMEPAD_AXIS,))


# --- letting go ---------------------------------------------------------------


def test_a_hold_ends_in_the_context_it_began_in() -> None:
    """Opening a menu with a key down does not leave the game walking."""
    rig = Rig()
    rig.action("walk", ActionType.HOLD, keys.D)
    contexts = []
    rig.dispatcher.subscribe(OnActionEvent, lambda e: contexts.append(e.context))

    rig.key(keys.D, True)
    rig.manager.context = InputContext.MENU
    rig.key(keys.D, False)

    assert rig.sent == [("walk", 1.0), ("walk", 0.0)]
    assert contexts == ["gameplay", "gameplay"]


def test_a_hold_on_two_keys_ends_with_the_last() -> None:
    rig = Rig()
    rig.action("walk", ActionType.HOLD, keys.D, keys.RIGHT)
    rig.key(keys.D, True)
    rig.key(keys.RIGHT, True)
    rig.key(keys.D, False)
    assert rig.sent == [("walk", 1.0), ("walk", 1.0)]
    rig.key(keys.RIGHT, False)
    assert rig.sent[-1] == ("walk", 0.0)


def test_a_second_press_means_the_release_was_missed() -> None:
    """Alt-tabbed out with the key down, and pressed again on return."""
    rig = Rig()
    rig.action("walk", ActionType.HOLD, keys.D)
    rig.action("pick", ActionType.PRESS, keys.D, context=InputContext.MENU)
    rig.key(keys.D, True)
    rig.manager.context = InputContext.MENU
    rig.key(keys.D, True)
    assert rig.sent == [("walk", 1.0), ("walk", 0.0), ("pick", 1.0)]


def test_a_stick_that_centres_in_a_menu_lets_go_of_the_game() -> None:
    rig = Rig()
    rig.action("right", ActionType.ANALOG, STICK_X)
    rig.manager.register_action("left", ActionType.ANALOG)
    rig.push(STICK_X, 1.0)
    rig.manager.context = InputContext.MENU
    rig.push(STICK_X, 0.0)
    rig.manager.context = InputContext.GAMEPLAY

    assert rig.sent == [("right", 1.0), ("right", 0.0)]
    assert rig.manager.get_axis("left", "right") == 0.0


@pytest.mark.parametrize("router", [False, True])
def test_unplugging_a_pad_centres_what_it_drove(router: bool) -> None:
    """The router hears of it first, and forgets whose pad it was."""
    rig = Rig(router=router)
    if rig.router is not None:
        rig.router.assign(InputDevice.GAMEPAD, 0, 0)
    rig.action("right", ActionType.ANALOG, STICK_X)
    rig.manager.register_action("left", ActionType.ANALOG)
    rig.action("aim", ActionType.HOLD, GamepadButton.LEFT_BUMPER)
    rig.pad.down.add(GamepadButton.LEFT_BUMPER)
    rig.push(STICK_X, 1.0)

    rig.unplug()

    assert rig.manager.get_vector("left", "right", "left", "left") == Vector2(0, 0)
    assert rig.sent[-2:] == [("aim", 0.0), ("right", 0.0)]


def test_one_deadzone_does_not_change_what_the_next_action_gets() -> None:
    """Two actions on one stick, the first with a wide deadzone."""
    rig = Rig()
    rig.manager.register_action("run", ActionType.ANALOG, deadzone=0.9)
    rig.manager.register_action("walk", ActionType.ANALOG)
    for name in ("run", "walk"):
        rig.manager.bind_input(InputDevice.GAMEPAD, STICK_X, name)

    rig.push(STICK_X, 0.6)

    assert rig.sent == [("run", 0.0), ("walk", pytest.approx(0.5))]


# --- players ------------------------------------------------------------------


def test_a_press_action_reads_released_once_it_is() -> None:
    rig = Rig(router=True)
    assert rig.router is not None
    rig.router.assign(InputDevice.KEYBOARD, None, 1)
    rig.action("jump", ActionType.PRESS, keys.SPACE)

    rig.key(keys.SPACE, True)
    assert rig.router.is_pressed("jump", 1)
    rig.key(keys.SPACE, False)
    assert not rig.router.is_pressed("jump", 1)
    assert rig.sent == [("jump", 1.0)]


def test_a_gesture_is_not_held() -> None:
    rig = Rig(router=True)
    assert rig.router is not None
    rig.router.assign(InputDevice.KEYBOARD, None, 0)
    rig.action("jump", ActionType.PRESS, keys.SPACE)
    rig.manager.add_gesture(DoubleTap("flip", "jump"))
    for down in (True, False, True, False):
        rig.key(keys.SPACE, down)
    assert ("flip", 1.0) in rig.sent
    assert not rig.router.is_pressed("flip", 0)


# --- just pressed -------------------------------------------------------------


def test_a_press_is_new_for_one_frame() -> None:
    rig = Rig()
    rig.action("jump", ActionType.PRESS, keys.SPACE)
    rig.manager.advance(0.016)
    rig.key(keys.SPACE, True)
    assert rig.manager.just_pressed("jump")
    assert not rig.manager.just_released("jump")

    rig.manager.advance(0.016)
    assert not rig.manager.just_pressed("jump")
    rig.key(keys.SPACE, False)
    assert rig.manager.just_released("jump")


def test_a_press_is_new_to_exactly_one_fixed_step() -> None:
    """However many steps a frame has, none and three among them."""
    rig = Rig()
    rig.action("jump", ActionType.PRESS, keys.SPACE)
    seen = []
    for steps in (1, 0, 3, 1):
        rig.manager.advance(0.016)
        if not seen or steps == 0:
            rig.key(keys.SPACE, steps == 0)
        for _ in range(steps):
            rig.manager.begin_fixed_step()
            seen.append(rig.manager.just_pressed("jump"))
            rig.manager.end_fixed_step()

    assert seen == [False, True, False, False, False]


def test_a_misspelt_action_is_not_quietly_unpressed() -> None:
    rig = Rig()
    with pytest.raises(KeyError, match="jmup"):
        rig.manager.just_pressed("jmup")
    with pytest.raises(KeyError, match="jmup"):
        rig.manager.just_released("jmup")


# --- sticks and settings ------------------------------------------------------


def _axis_events(rig: Rig) -> list[tuple[GamepadAxis, float]]:
    events: list[tuple[GamepadAxis, float]] = []
    rig.dispatcher.subscribe(
        GamepadAxisEvent, lambda e: events.append((e.axis, e.value))
    )
    return events


def test_the_deadzone_of_a_stick_is_round() -> None:
    """A diagonal push counts as far as it goes, not as each axis does."""
    rig = Rig(config=GamepadConfig(deadzone=0.2))
    rig.pad.axes = {STICK_X: 0.15, STICK_Y: 0.2}
    rig.manager.update()

    pad = rig.manager.gamepad
    pushed = Vector2(pad.get_axis(0, STICK_X), pad.get_axis(0, STICK_Y))
    assert pushed.length == pytest.approx((0.25 - 0.2) / 0.8)
    assert pushed.x / pushed.y == pytest.approx(0.75)


def test_a_stick_let_go_of_slowly_comes_to_rest_at_zero() -> None:
    """The last move is too small to matter, except that it is the last."""
    rig = Rig(config=GamepadConfig(deadzone=0.0))
    events = _axis_events(rig)
    for value in (0.02, 0.009, 0.0):
        rig.push(STICK_X, value)
    assert events[-1] == (STICK_X, 0.0)


def test_sensitivity_does_not_push_a_stick_past_its_end() -> None:
    rig = Rig(config=GamepadConfig(deadzone=0.0, axis_sensitivity=3.0))
    rig.push(STICK_X, -0.8)
    assert rig.manager.gamepad.get_axis(0, STICK_X) == -1.0


def test_a_pad_that_reports_nonsense_reads_as_centred() -> None:
    rig = Rig()
    rig.push(STICK_X, float("nan"))
    assert rig.manager.gamepad.get_axis(0, STICK_X) == 0.0


def test_pads_that_are_switched_off_are_not_read() -> None:
    """Off from the start, or while one is plugged in."""
    dispatcher = EventDispatcher()
    backend = Backend(Pad())
    config = GamepadConfig(enabled=False)
    pads = GamepadManager(dispatcher, backend, config)
    pads.update()
    assert (backend.open, backend.counted) == (False, 0)

    config.enabled = True
    pads.update()
    assert pads.get_connected_controllers() == [0]
    config.enabled = False
    pads.update()
    assert pads.get_connected_controllers() == []


def test_shutting_down_stops_the_rumble_and_closes_the_backend() -> None:
    rig = Rig()
    rig.manager.gamepad.rumble(0, 1.0, 1.0)
    rig.manager.shutdown()
    rig.manager.shutdown()
    assert rig.pad.rumbles == [(1.0, 1.0, 0), (0.0, 0.0, 0)]
    assert not rig.backend.open


def test_the_mouse_moves_as_far_as_the_player_set() -> None:
    rig = Rig()
    rig.manager.mouse_sensitivity = 0.5
    events: list[OnMouseEvent] = []
    rig.dispatcher.subscribe(OnMouseEvent, events.append)
    rig.manager.process_event(MouseMotionEvent(x=10, y=20, rel_x=4, rel_y=-6))
    rig.manager.process_event(
        MouseButtonEvent(button=1, x=1, y=2, is_down=True, modifiers={64})
    )
    assert (events[0].position, events[0].motion) == ((10, 20), (2.0, -3.0))
    assert events[1].modifiers == {64}


def test_a_key_held_into_a_replay_is_not_let_go_of_during_it() -> None:
    """Losing the window's focus lets go of what the window said was down."""
    rig = Rig()
    rig.action("walk", ActionType.HOLD, keys.D)
    heard: list[bool] = []
    rig.dispatcher.subscribe(OnRawKeyEvent, lambda e: heard.append(e.is_down))
    rig.key(keys.D, True)
    rig.manager.begin_replay()
    rig.sent.clear()
    heard.clear()

    rig.manager.release_all()

    assert rig.sent == [] and heard == []


def test_a_press_taken_before_a_replay_takes_nothing_in_it() -> None:
    """The release of a key pressed to be bound is swallowed, but only that one."""
    rig = Rig()
    rig.action("jump", ActionType.HOLD, keys.SPACE)
    rig.manager.capture_binding("jump")
    rig.key(keys.D, True)
    rig.manager.begin_replay()
    rig.sent.clear()

    rig.key(keys.D, True)
    rig.key(keys.D, False)

    assert rig.sent == [("jump", 1.0), ("jump", 0.0)]
