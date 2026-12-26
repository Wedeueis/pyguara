"""Core input processing system."""

import math
from dataclasses import dataclass
from typing import Any

from pyguara.common.types import Vector2
from pyguara.events.dispatcher import EventDispatcher
from pyguara.events.input import (
    KeyDownEvent,
    KeyUpEvent,
    MouseButtonEvent,
    MouseMotionEvent,
    MouseWheelEvent,
    TextInputEvent,
)
from pyguara.input.binding import InputCode, KeyBindingManager
from pyguara.input.coop import PlayerRouter
from pyguara.input.events import (
    BindingCaptureEndedEvent,
    GamepadAxisEvent,
    GamepadButtonEvent,
    GamepadDisconnectedEvent,
    InputContextChangedEvent,
    OnActionEvent,
    OnMouseEvent,
    OnRawKeyEvent,
)
from pyguara.input.gamepad import GamepadManager, past_deadzone
from pyguara.input.gestures import ActionTracker, Fired, Gesture
from pyguara.input.keys import ESCAPE
from pyguara.input.protocols import IInputBackend, InputRecorder
from pyguara.input.recorded import InputEventType, RecordedInputEvent
from pyguara.input.types import (
    ActionType,
    BindingConflict,
    ConflictResolution,
    GamepadAxis,
    GamepadButton,
    GamepadConfig,
    InputAction,
    InputContext,
    InputDevice,
    RebindResult,
)
from pyguara.log import get_logger

logger = get_logger(__name__)


def _replayed_position(event: RecordedInputEvent) -> tuple[int, int]:
    """Return the recorded pointer position as ints, or (0, 0) if none was captured."""
    if event.position is None:
        return (0, 0)
    return (int(event.position[0]), int(event.position[1]))


@dataclass(frozen=True, slots=True)
class _Capture:
    """A binding capture waiting for its press."""

    action: str
    context: InputContext
    devices: frozenset[InputDevice]
    resolution: ConflictResolution
    cancel_key: int | None
    player: int | None


@dataclass(frozen=True, slots=True)
class _Driven:
    """What a key or button that is down drives, since it went down."""

    player: int
    context: str
    actions: list[str]


class InputManager:
    """Translates Hardware Events (Keyboard/Mouse/Gamepad) into Actions.

    Attributes:
        mouse_sensitivity: What `OnMouseEvent.motion` is multiplied by.
    """

    def __init__(
        self,
        dispatcher: EventDispatcher,
        input_backend: IInputBackend,
        gamepad_config: GamepadConfig | None = None,
        player_router: PlayerRouter | None = None,
    ) -> None:
        """Initialize input manager and bindings.

        Args:
            dispatcher: Event dispatcher for firing input events.
            input_backend: Backend for joystick subsystem access, shared with
                the owned `GamepadManager`.
            gamepad_config: Optional gamepad configuration (deadzone, vibration, etc.).
            player_router: Local co-op routing. When given, every dispatched
                `OnActionEvent` is stamped with the player its source device
                resolves to, and input from a device the router has no
                assignment for is dropped rather than dispatched -- an
                unassigned second gamepad does nothing until it joins.
                Without one (the default), everything dispatches as player 0,
                exactly like before this existed.
        """
        self._dispatcher = dispatcher
        self._bindings = KeyBindingManager(self._is_analog)
        self._input_backend = input_backend
        self._player_router = player_router

        self._context = InputContext.GAMEPLAY
        self._registered_actions: dict[str, InputAction] = {}
        self._recorder: InputRecorder | None = None

        # Input time, in seconds, moved by advance(); what buffering, holds
        # and gestures measure against.
        self._time = 0.0
        self._tracker = ActionTracker()

        # The binding being captured, if any, and the sources whose press it
        # took, so their release is taken too.
        self._capture: _Capture | None = None
        self._taken: set[tuple[InputDevice, int, int | None]] = set()

        # What the UI used the press of, so its release drives no action.
        self._used: set[tuple[InputDevice, int, int | None]] = set()
        # What the window reported down, so losing focus can let go of it.
        self._window_down: dict[tuple[InputDevice, int], tuple[int, int]] = {}
        # Analog actions as they stand, for `get_vector`.
        self._values: dict[tuple[int, str], float] = {}
        # What each key or button down is driving, and each axis off centre,
        # so that letting go of it reaches the same place.
        self._driven: dict[tuple[InputDevice, int, int | None], _Driven] = {}
        self._axes: dict[tuple[int | None, int], dict[tuple[int, str], str]] = {}
        self.mouse_sensitivity = 1.0

        # GamepadManager owns hot-plug, per-button/axis state, and deadzone
        # filtering; bound gamepad Actions are driven off the
        # GamepadButtonEvent/GamepadAxisEvent it fires on state changes.
        self._gamepad_manager = GamepadManager(
            dispatcher, input_backend, gamepad_config
        )
        self._dispatcher.subscribe(GamepadButtonEvent, self._on_gamepad_button)
        self._dispatcher.subscribe(GamepadAxisEvent, self._on_gamepad_axis)
        self._dispatcher.subscribe(
            GamepadDisconnectedEvent, self._on_gamepad_disconnected
        )

    @property
    def gamepad(self) -> GamepadManager:
        """Access the gamepad manager for direct controller queries.

        Returns:
            The GamepadManager instance.
        """
        return self._gamepad_manager

    @property
    def bindings(self) -> KeyBindingManager:
        """The binding table, for rebinding, conflict queries and persistence.

        Returns:
            The `KeyBindingManager` this manager resolves inputs against.
        """
        return self._bindings

    @property
    def context(self) -> InputContext:
        """The input context bindings are currently resolved against.

        Only bindings registered for this context fire. Starts at
        `InputContext.GAMEPLAY`.

        Returns:
            The active `InputContext`.
        """
        return self._context

    @context.setter
    def context(self, context: InputContext) -> None:
        """Switch the active input context.

        A game sets this when it changes mode -- opening a menu, focusing a
        text field, entering a debug overlay -- so the same physical key can
        drive `InputContext.GAMEPLAY` "jump" and `InputContext.MENU` "confirm".
        Setting the context it already holds is a no-op and fires no event.

        What is held stays held for the context it was pressed in, until it
        is let go of. An axis changes over when it next moves.

        Args:
            context: The context to make active.
        """
        if context == self._context:
            return

        old_context = self._context
        self._context = context
        self._dispatcher.dispatch(
            InputContextChangedEvent(
                old_context=old_context.value,
                new_context=context.value,
                source=self,
            )
        )

    def set_context(self, context: InputContext) -> None:
        """Switch the active input context (imperative alias for `context`).

        Args:
            context: The context to make active.
        """
        self.context = context

    @property
    def time(self) -> float:
        """Input time in seconds: the sum of every `advance` so far."""
        return self._time

    def advance(self, seconds: float) -> None:
        """Move input time on by one frame, and fire any hold that is due.

        `Application` calls this once a frame with the frame's real,
        unscaled duration, and with each recorded duration during a replay,
        so buffering and gestures replay exactly. Code driving an
        `InputManager` without `Application` must call it itself.

        Args:
            seconds: The frame's duration.

        Raises:
            ValueError: If `seconds` is negative or not finite.
        """
        if not (math.isfinite(seconds) and seconds >= 0.0):
            raise ValueError(f"input time moves on by 0 or more seconds, got {seconds}")
        self._time += seconds
        self._tracker.begin_frame()
        self._dispatch_gestures(self._tracker.advance(self._time))

    def reset_timing(self) -> None:
        """Forget what is held, buffered and part-way through a gesture.

        Nothing is told that it was let go of; `let_go()` does that. The
        gestures themselves are kept.
        """
        self._tracker.reset()
        self._driven.clear()
        self._axes.clear()
        self._used.clear()
        self._values.clear()

    def let_go(self) -> None:
        """Release every action that is held, as if each input came up now.

        Keys, buttons and axes alike, so whoever was told that an action is
        held is told that it no longer is.
        """
        for device, code, controller_id in list(self._driven):
            self._handle_input(device, code, False, controller_id)
        for controller_id, axis in list(self._axes):
            self._let_go_of_axis(controller_id, axis)

    def begin_replay(self) -> None:
        """Get ready to be driven by a replay, from its first frame.

        Nothing pressed before carries into it: what is held is let go of,
        and a waiting binding capture is cancelled. Until `end_replay()`,
        `gamepad` answers from the recording.
        """
        self.cancel_capture()
        self._let_go_of_everything()
        self._gamepad_manager.begin_replay()

    def restore_time(self, seconds: float) -> None:
        """Set input time to what it was when a recording began.

        Holds and gestures compare times, and so come out the same to the
        last bit only when they start from the same one.
        """
        self._time = seconds

    def end_replay(self) -> None:
        """Take input from the player again, with nothing held."""
        self._let_go_of_everything()
        self._gamepad_manager.end_replay()

    def _let_go_of_everything(self) -> None:
        """Let go of what is held, and forget what the window said is down."""
        self.let_go()
        self.reset_timing()
        self._taken.clear()
        self._window_down.clear()

    def shutdown(self) -> None:
        """Let go of the gamepads. Safe to call twice."""
        self._gamepad_manager.shutdown()

    def begin_fixed_step(self) -> None:
        """Start a fixed update: `just_pressed()` counts from the last one.

        `Application` calls this and `end_fixed_step()` around each, so a
        press is new to exactly one of them, however many a frame has.
        """
        self._tracker.begin_step()

    def end_fixed_step(self) -> None:
        """End a fixed update. Also drops the presses no fixed update saw."""
        self._tracker.end_step()

    def just_pressed(self, action: str, player: int = 0) -> bool:
        """Whether `player` pressed `action`, or made that gesture, just now.

        In `update()` that is this frame; in `fixed_update()`, since the
        last fixed update. `was_pressed_within()` gives a press more time.

        Raises:
            KeyError: If there is no action or gesture of that name.
        """
        self._require_known(action)
        return self._tracker.just_pressed(action, player)

    def just_released(self, action: str, player: int = 0) -> bool:
        """Whether `player` let go of `action` just now, as `just_pressed()`.

        Raises:
            KeyError: If there is no action or gesture of that name.
        """
        self._require_known(action)
        return self._tracker.just_released(action, player)

    def _require_known(self, action: str) -> None:
        """Refuse a name that is neither an action nor a gesture.

        Raises:
            KeyError: If it is not.
        """
        if action not in self._registered_actions and all(
            gesture.name != action for gesture in self._tracker.gestures
        ):
            raise KeyError(f"no action named {action!r}; see register_action()")

    def add_gesture(self, gesture: Gesture) -> None:
        """Start recognising a hold, tap, double-tap, chord or sequence.

        When the gesture is made, an `OnActionEvent` named after it is
        dispatched for the player who made it, and it is buffered like a
        press of an action.

        Args:
            gesture: The gesture. The actions it watches must be registered.

        Raises:
            ValueError: If an action it watches is not registered, its name
                is a registered action's, or a gesture already has its name.
        """
        missing = [
            name for name in gesture.watches if name not in self._registered_actions
        ]
        if missing:
            raise ValueError(
                f"gesture {gesture.name!r} watches unregistered actions {missing}; "
                "register them first"
            )
        if gesture.name in self._registered_actions:
            raise ValueError(
                f"gesture {gesture.name!r} has the name of a registered action"
            )
        self._tracker.add(gesture)

    def remove_gesture(self, name: str) -> None:
        """Stop recognising the gesture `name`.

        Raises:
            KeyError: If no gesture has that name.
        """
        self._tracker.remove(name)

    @property
    def gestures(self) -> tuple[Gesture, ...]:
        """The gestures being recognised, in the order they were added."""
        return self._tracker.gestures

    def was_pressed_within(self, action: str, seconds: float, player: int = 0) -> bool:
        """Whether `player` pressed `action`, or made that gesture, in the last `seconds`.

        The press stays buffered until it is too old or `consume_press`
        takes it, so this alone answers the same press more than once.

        Raises:
            ValueError: If `seconds` is negative or not finite.
        """
        if not (math.isfinite(seconds) and seconds >= 0.0):
            raise ValueError(f"a buffer window is 0 or more seconds, got {seconds}")
        pressed = self._tracker.last_press(action, player)
        return pressed is not None and self._time - pressed <= seconds

    def consume_press(self, action: str, seconds: float, player: int = 0) -> bool:
        """Take a press of `action` made in the last `seconds`, if there is one.

        Pressing jump just before landing and calling this on landing jumps
        once: a taken press is not reported again.

        Raises:
            ValueError: If `seconds` is negative or not finite.
        """
        if not self.was_pressed_within(action, seconds, player):
            return False
        self._tracker.forget_press(action, player)
        return True

    def is_held(self, action: str, player: int = 0) -> bool:
        """Whether any key or button is holding `action` down for `player`."""
        return self._tracker.is_held(action, player)

    def held_for(self, action: str, player: int = 0) -> float:
        """Seconds `player` has held `action` down, or 0 while it is up."""
        return self._tracker.held_for(action, player, self._time)

    def capture_binding(
        self,
        action: str,
        context: InputContext = InputContext.GAMEPLAY,
        *,
        devices: tuple[InputDevice, ...] = (
            InputDevice.KEYBOARD,
            InputDevice.MOUSE,
            InputDevice.GAMEPAD,
        ),
        resolution: ConflictResolution = ConflictResolution.SWAP,
        cancel_key: int | None = ESCAPE,
        player: int | None = None,
    ) -> None:
        """Bind `action` to the next key or button pressed, for a settings screen.

        The press replaces the action's binding on that device only, and
        reaches nothing else, nor does its release. `cancel_key` ends the
        capture unbound. Either way a `BindingCaptureEndedEvent` follows.
        Starting a capture while one is waiting cancels the first.

        Args:
            action: The registered action to bind.
            context: The context the binding is for.
            devices: The devices a press is taken from; others pass through.
            resolution: What happens to an action the key was bound to.
            cancel_key: The keyboard key that cancels, or None for none.
            player: Take presses only from this player's devices, or None.

        Raises:
            ValueError: If the action is not registered, `devices` is empty
                or names `GAMEPAD_AXIS`, or `resolution` is `ERROR`.
        """
        if action not in self._registered_actions:
            raise ValueError(f"cannot capture a binding for unregistered {action!r}")
        if not devices:
            raise ValueError("a capture needs at least one device to listen to")
        if InputDevice.GAMEPAD_AXIS in devices:
            raise ValueError("a capture takes a press, and an axis has none")
        if resolution == ConflictResolution.ERROR:
            raise ValueError(
                "a capture cannot raise on a conflict mid-frame; "
                "choose SWAP, UNBIND or ALLOW"
            )
        self.cancel_capture()
        self._capture = _Capture(
            action, context, frozenset(devices), resolution, cancel_key, player
        )

    @property
    def capturing(self) -> str | None:
        """The action a binding is being captured for, or None."""
        return None if self._capture is None else self._capture.action

    def cancel_capture(self) -> bool:
        """End a waiting capture unbound; False if there was none."""
        capture = self._capture
        if capture is None:
            return False
        self._end_capture(capture, None, None, None, None)
        return True

    def attach_recorder(self, recorder: InputRecorder) -> None:
        """Start feeding every processed input event to `recorder`.

        Args:
            recorder: An already-`start_recording()`-ed `ReplayRecorder`.
        """
        self._recorder = recorder

    def detach_recorder(self) -> None:
        """Stop feeding input events to any attached recorder."""
        self._recorder = None

    def process_replayed_event(self, event: RecordedInputEvent) -> None:
        """Feed a recorded input event through the same handling as a live one.

        Drives both the bound-action path (`_handle_input`/`_handle_axis`) and
        the raw `OnRawKeyEvent`/`OnMouseEvent` stream, with the recorded pointer
        position and modifier keys, so a replay reproduces what the UI layer and
        pointer-aimed game code saw -- not just the actions.

        Args:
            event: A single event from a loaded `ReplayData` frame.
        """
        if event.event_type in (InputEventType.KEY_DOWN, InputEventType.KEY_UP):
            is_down = event.event_type == InputEventType.KEY_DOWN
            self._key(event.code, is_down, set(event.modifiers))
        elif event.event_type in (InputEventType.MOUSE_DOWN, InputEventType.MOUSE_UP):
            is_down = event.event_type == InputEventType.MOUSE_DOWN
            self._mouse_button(
                event.code, is_down, _replayed_position(event), set(event.modifiers)
            )
        elif event.event_type == InputEventType.MOUSE_MOVE:
            self._mouse_move(_replayed_position(event), event.delta or (0.0, 0.0))
        elif event.event_type == InputEventType.MOUSE_WHEEL:
            x, y = event.delta or (0.0, 0.0)
            self._dispatcher.dispatch(MouseWheelEvent(x=x, y=y, source=self))
        elif event.event_type == InputEventType.TEXT_INPUT:
            self._dispatcher.dispatch(TextInputEvent(event.text or "", source=self))
        elif event.event_type in (
            InputEventType.GAMEPAD_BUTTON_DOWN,
            InputEventType.GAMEPAD_BUTTON_UP,
        ):
            is_down = event.event_type == InputEventType.GAMEPAD_BUTTON_DOWN
            if event.controller_id is None:
                # An old recording of one pad, which it did not number.
                self._handle_input(InputDevice.GAMEPAD, event.code, is_down)
                return
            # The event a live pad raises, so the UI hears it too. This
            # manager is one of its handlers.
            button = GamepadButton(event.code)
            self._gamepad_manager.feed_button(event.controller_id, button, is_down)
            self._dispatcher.dispatch(
                GamepadButtonEvent(
                    controller_id=event.controller_id,
                    button=button,
                    is_pressed=is_down,
                    source=self,
                )
            )
        elif event.event_type == InputEventType.GAMEPAD_AXIS:
            if event.controller_id is None:
                self._handle_axis(event.code, event.value)
                return
            axis = GamepadAxis(event.code)
            previous = self._gamepad_manager.feed_axis(
                event.controller_id, axis, event.value
            )
            self._dispatcher.dispatch(
                GamepadAxisEvent(
                    controller_id=event.controller_id,
                    axis=axis,
                    value=event.value,
                    previous_value=previous,
                    source=self,
                )
            )
        elif (
            event.event_type == InputEventType.GAMEPAD_DISCONNECTED
            and event.controller_id is not None
        ):
            self._gamepad_manager.feed_disconnected(event.controller_id)
            self._dispatcher.dispatch(
                GamepadDisconnectedEvent(event.controller_id, source=self)
            )
        elif event.event_type == InputEventType.ACTION and event.action is not None:
            # A recorded synthetic action (ReplayRecorder.record_action())
            # was never tied to a physical device even at record time, so
            # there is nothing to resolve a player from -- dispatch directly
            # as player 0 rather than routing through _dispatch_action().
            self._dispatcher.dispatch(
                OnActionEvent(
                    action_name=event.action,
                    context=self._context.value,
                    value=event.value,
                    source=self,
                )
            )

    def update(self) -> None:
        """Update input state. Call this once per frame before processing events.

        This updates the gamepad manager which handles:
        - Hot-plug detection
        - Button state tracking
        - Axis state tracking with deadzone
        - Event firing for changes
        """
        self._gamepad_manager.update()

    def _on_gamepad_button(self, event: GamepadButtonEvent) -> None:
        """Translate a GamepadManager button-state change into bound Actions."""
        if self._captured(
            InputDevice.GAMEPAD,
            event.button.value,
            event.is_pressed,
            event.controller_id,
        ):
            return
        self._drive(
            InputDevice.GAMEPAD,
            event.button.value,
            event.is_pressed,
            event.consumed,
            event.controller_id,
        )
        if self._recorder is not None and self._recorder.is_recording:
            self._recorder.record_gamepad_button(
                event.button.value, event.is_pressed, event.controller_id
            )

    def _on_gamepad_disconnected(self, event: GamepadDisconnectedEvent) -> None:
        """Let go of every action an unplugged pad was holding.

        For the player it drove when it was pressed: `PlayerRouter` may have
        taken the pad off that player already.
        """
        pad = event.controller_id
        for source in [s for s in self._driven if s[2] == pad]:
            self._handle_input(source[0], source[1], False, pad)
        for controller_id, axis in [key for key in self._axes if key[0] == pad]:
            self._let_go_of_axis(controller_id, axis)
        self._used = {source for source in self._used if source[2] != pad}
        self._taken = {source for source in self._taken if source[2] != pad}
        if self._recorder is not None:
            self._recorder.record_gamepad_disconnected(pad)

    def _on_gamepad_axis(self, event: GamepadAxisEvent) -> None:
        """Translate a GamepadManager axis-state change into bound Actions."""
        self._handle_axis(
            event.axis.value,
            0.0 if event.consumed else event.value,
            controller_id=event.controller_id,
        )
        if self._recorder is not None and self._recorder.is_recording:
            self._recorder.record_gamepad_axis(
                event.axis.value, event.value, event.controller_id
            )

    def register_action(
        self, name: str, action_type: ActionType, deadzone: float = 0.0
    ) -> None:
        """Register a new action definition.

        Args:
            name: Unique name (e.g., "Jump").
            action_type: Behavior (PRESS, RELEASE, HOLD, ANALOG).
            deadzone: How far an axis must go before an analog action feels
                it, on top of the gamepad's own deadzone. What is left
                starts from 0 there.

        Raises:
            ValueError: If `deadzone` is not from 0 up to 1.
        """
        if not 0.0 <= deadzone < 1.0:
            raise ValueError(f"a deadzone is from 0 up to 1, got {deadzone}")
        self._registered_actions[name] = InputAction(name, action_type, deadzone)

    def bind_input(
        self,
        device: InputDevice,
        code: InputCode,
        action: str,
        context: InputContext = InputContext.GAMEPLAY,
    ) -> None:
        """Bind a physical key, button or axis to an action.

        Args:
            device: KEYBOARD, MOUSE or GAMEPAD.
            code: A key code or mouse button, or a `GamepadButton` or
                `GamepadAxis`.
            action: The action name to trigger.
            context: The input context for this binding.

        Raises:
            ValueError: If the device has no such button or axis, or an
                analog action is given a bare number on a gamepad, which may
                mean either.
        """
        if (
            device is InputDevice.GAMEPAD
            and isinstance(code, int)
            and self._is_analog(action)
        ):
            raise ValueError(
                f"{action!r} is analog, and gamepad code {code} may be a button "
                f"or an axis; pass a GamepadButton or a GamepadAxis"
            )
        self._bindings.bind(device, code, action, context)

    def _is_analog(self, action: str) -> bool:
        """Whether an action is registered as an analog one."""
        known = self._registered_actions.get(action)
        return known is not None and known.action_type == ActionType.ANALOG

    def process_event(self, event: Any) -> None:
        """Ingest one engine input event from the window backend.

        Accepts `KeyDownEvent` / `KeyUpEvent` / `MouseButtonEvent` /
        `MouseMotionEvent`; anything else is ignored. The backend has already
        translated SDL into these (see `graphics/backends/pygame/events.py`),
        so this method -- and everything downstream -- is pygame-free.
        """
        recorder = self._recorder
        if recorder is not None and not recorder.is_recording:
            recorder = None

        if isinstance(event, (TextInputEvent, MouseWheelEvent)):
            # Forwarded as they are: neither is a press of anything a binding
            # could name.
            if recorder is not None:
                if isinstance(event, TextInputEvent):
                    recorder.record_text(event.text)
                else:
                    recorder.record_mouse_wheel(event.x, event.y)
            self._dispatcher.dispatch(event)
            return

        if isinstance(event, (KeyDownEvent, KeyUpEvent)):
            is_down = isinstance(event, KeyDownEvent)
            self._note_down(InputDevice.KEYBOARD, event.key_code, is_down, (0, 0))
            if self._captured(InputDevice.KEYBOARD, event.key_code, is_down, None):
                return
            modifiers = set(event.modifiers)
            if recorder is not None:
                record_key = (
                    recorder.record_key_down if is_down else recorder.record_key_up
                )
                record_key(event.key_code, sorted(modifiers))
            self._key(event.key_code, is_down, modifiers)

        elif isinstance(event, MouseButtonEvent):
            self._note_down(InputDevice.MOUSE, event.button, event.is_down, event.pos)
            if self._captured(InputDevice.MOUSE, event.button, event.is_down, None):
                return
            if recorder is not None:
                record_mouse = (
                    recorder.record_mouse_down
                    if event.is_down
                    else recorder.record_mouse_up
                )
                record_mouse(event.button, event.pos, sorted(event.modifiers))
            self._mouse_button(
                event.button, event.is_down, event.pos, set(event.modifiers)
            )

        elif isinstance(event, MouseMotionEvent):
            motion = (
                event.rel_x * self.mouse_sensitivity,
                event.rel_y * self.mouse_sensitivity,
            )
            if recorder is not None:
                recorder.record_mouse_move(event.pos, motion)
            self._mouse_move(event.pos, motion)

        # Gamepad input isn't read from window events at all: GamepadManager
        # polls device/button/axis state directly (see update(), called once
        # per frame from Application.run() before poll_events()), and its
        # GamepadButtonEvent/GamepadAxisEvent drive bound Actions via
        # _on_gamepad_button()/_on_gamepad_axis() above.

    def release_all(self) -> None:
        """Let go of every key and mouse button, as if each came up now.

        The window hears nothing while another has the keyboard, so what was
        held when it lost focus would stay held. `Application` calls this.
        """
        for (device, code), position in list(self._window_down.items()):
            if device == InputDevice.KEYBOARD:
                self.process_event(KeyUpEvent(key_code=code))
            else:
                x, y = position
                self.process_event(
                    MouseButtonEvent(button=code, x=x, y=y, is_down=False)
                )

    def get_axis(self, negative: str, positive: str, player: int = 0) -> float:
        """How far two opposite actions are held, from -1 to 1.

        Args:
            negative: The action that pulls towards -1.
            positive: The action that pulls towards 1.
            player: Whose actions to read.

        Returns:
            Their difference. A key or button counts as 1. An axis counts
            for the action it is pushed towards, so one stick axis is bound
            to both.

        Raises:
            KeyError: If either action is not registered.
        """
        return self._strength(positive, 1.0, player) - self._strength(
            negative, -1.0, player
        )

    def get_vector(
        self, left: str, right: str, up: str, down: str, player: int = 0
    ) -> Vector2:
        """The direction four actions point in, y down, no longer than 1.

        Holding two at once is no faster than holding one, and a stick
        pushed halfway gives half.

        Args:
            left: The action for -x.
            right: The action for +x.
            up: The action for -y.
            down: The action for +y.
            player: Whose actions to read.

        Returns:
            The direction, zero when nothing is held.

        Raises:
            KeyError: If an action is not registered.
        """
        x = self.get_axis(left, right, player)
        y = self.get_axis(up, down, player)
        length = math.hypot(x, y)
        return Vector2(x / length, y / length) if length > 1.0 else Vector2(x, y)

    def _strength(self, action: str, towards: float, player: int) -> float:
        """How far an action is held, from 0 to 1, by its keys or its axis.

        Raises:
            KeyError: If the action is not registered.
        """
        if action not in self._registered_actions:
            raise KeyError(f"no action named {action!r}; see register_action()")
        if self._tracker.is_held(action, player):
            return 1.0
        return max(0.0, towards * self._values.get((player, action), 0.0))

    def _note_down(
        self, device: InputDevice, code: int, is_down: bool, position: tuple[int, int]
    ) -> None:
        """Keep track of what the window says is down, whoever uses it."""
        if is_down:
            self._window_down[device, code] = position
        else:
            self._window_down.pop((device, code), None)

    def _key(self, code: int, is_down: bool, modifiers: set[int]) -> None:
        """Offer a key to the UI and the game's raw handlers, then to actions."""
        raw = OnRawKeyEvent(
            key_code=code, is_down=is_down, modifiers=modifiers, source=self
        )
        self._dispatcher.dispatch(raw)
        self._drive(InputDevice.KEYBOARD, code, is_down, raw.consumed)

    def _mouse_button(
        self,
        button: int,
        is_down: bool,
        position: tuple[int, int],
        modifiers: set[int],
    ) -> None:
        """Offer a click to the UI and the game's raw handlers, then to actions."""
        raw = OnMouseEvent(
            position=position,
            button=button,
            is_down=is_down,
            modifiers=modifiers,
            source=self,
        )
        self._dispatcher.dispatch(raw)
        self._drive(InputDevice.MOUSE, button, is_down, raw.consumed)

    def _mouse_move(
        self, position: tuple[int, int], motion: tuple[float, float]
    ) -> None:
        """Tell the UI and the game's raw handlers that the mouse moved."""
        self._dispatcher.dispatch(
            OnMouseEvent(position=position, is_motion=True, motion=motion, source=self)
        )

    def _drive(
        self,
        device: InputDevice,
        code: int,
        is_down: bool,
        consumed: bool,
        controller_id: int | None = None,
    ) -> None:
        """Drive the bound actions, unless something used the press already.

        A release follows its press: one that was used stays out of the game,
        and one the game heard is never kept from it.
        """
        source = (device, code, controller_id)
        if is_down and consumed:
            self._used.add(source)
            return
        if not is_down and source in self._used:
            self._used.discard(source)
            return
        self._handle_input(device, code, is_down, controller_id)

    def _handle_input(
        self,
        device: InputDevice,
        code: int,
        is_down: bool,
        controller_id: int | None = None,
    ) -> None:
        """Handle binary inputs (Buttons/Keys).

        A release goes where its press went: to the same actions, player and
        context, whatever has changed in between. A second press is the key
        repeating if it drives the same; if not, the release was missed.
        """
        source = (device, code, controller_id)
        driven = self._driven.get(source)
        fired: Fired = []
        if not is_down:
            if driven is None:
                return
            del self._driven[source]
            fired = self._tracker.release(source, self._time)
        else:
            player = self._player_of(device, controller_id)
            if player is None:
                return
            pressed = _Driven(
                player,
                self._context.value,
                [
                    name
                    for name in self._bindings.get_actions(device, code, self._context)
                    if name in self._registered_actions
                ],
            )
            if driven is not None and driven != pressed:
                self._handle_input(device, code, False, controller_id)
            self._driven[source] = driven = pressed
            fired = self._tracker.press(source, player, driven.actions, self._time)

        for name in driven.actions:
            held = self._tracker.is_held(name, driven.player)
            if self._player_router is not None:
                self._player_router.set_state(name, driven.player, float(held))
            action_type = self._registered_actions[name].action_type
            if (
                action_type in (ActionType.PRESS, ActionType.HOLD)
                if is_down
                # Another key may hold it still.
                else action_type == ActionType.RELEASE
                or (action_type == ActionType.HOLD and not held)
            ):
                self._dispatch_action(
                    name, float(is_down), driven.player, driven.context
                )
        self._dispatch_gestures(fired)

    def _handle_axis(
        self, axis_index: int, value: float, controller_id: int | None = None
    ) -> None:
        """Handle analog inputs (Sticks and triggers).

        What the axis drove before and does not now, because the context
        changed or the pad has another player, goes back to 0.
        """
        source = (controller_id, axis_index)
        before = self._axes.pop(source, {})
        now: dict[tuple[int, str], str] = {}
        player = self._player_of(InputDevice.GAMEPAD, controller_id)
        if player is not None:
            for name in self._bindings.get_actions(
                InputDevice.GAMEPAD_AXIS, axis_index, self._context
            ):
                if not self._is_analog(name):
                    continue
                felt = past_deadzone(value, self._registered_actions[name].deadzone)
                before.pop((player, name), None)
                if felt != 0.0:
                    now[player, name] = self._context.value
                self._values[player, name] = felt
                self._dispatch_action(name, felt, player, self._context.value)
        if now:
            self._axes[source] = now
        self._centre(before)

    def _let_go_of_axis(self, controller_id: int | None, axis_index: int) -> None:
        """Send whatever an axis drives back to 0."""
        self._centre(self._axes.pop((controller_id, axis_index), {}))

    def _centre(self, driven: dict[tuple[int, str], str]) -> None:
        """Send analog actions back to 0, each in the context it was driven in."""
        for (player, name), context in driven.items():
            self._values.pop((player, name), None)
            self._dispatch_action(name, 0.0, player, context)

    def _dispatch_action(
        self, name: str, value: float, player: int, context: str
    ) -> None:
        """Emit the semantic event of an action."""
        self._dispatcher.dispatch(
            OnActionEvent(
                action_name=name,
                context=context,
                value=value,
                player=player,
                source=self,
            )
        )

    def _player_of(self, device: InputDevice, controller_id: int | None) -> int | None:
        """The player a device drives: 0 with no router, None if unassigned."""
        if self._player_router is None:
            return 0
        return self._player_router.player_for(device, controller_id)

    def _dispatch_gestures(self, fired: Fired) -> None:
        """Dispatch an `OnActionEvent` for each gesture just made."""
        for player, name in fired:
            self._dispatch_action(name, 1.0, player, self._context.value)
            if self._player_router is not None:
                # Made, not held: there is no release to come.
                self._player_router.set_state(name, player, 0.0)

    def _captured(
        self, device: InputDevice, code: int, is_down: bool, controller_id: int | None
    ) -> bool:
        """Take a press for a waiting capture, or the release of one taken."""
        source = (device, code, controller_id)
        if not is_down:
            if source in self._taken:
                self._taken.discard(source)
                return True
            return False
        capture = self._capture
        if capture is None or self._tracker.is_source_down(source):
            return False
        if device == InputDevice.KEYBOARD and code == capture.cancel_key:
            self._taken.add(source)
            self._end_capture(capture, None, None, None, None)
            return True
        if device not in capture.devices:
            return False
        if (
            capture.player is not None
            and self._player_of(device, controller_id) != capture.player
        ):
            return False
        self._taken.add(source)
        result, conflict = self._bindings.rebind(
            capture.action,
            device,
            code,
            capture.context,
            capture.resolution,
            device_only=True,
        )
        self._end_capture(capture, device, code, result, conflict)
        return True

    def _end_capture(
        self,
        capture: _Capture,
        device: InputDevice | None,
        code: int | None,
        result: RebindResult | None,
        conflict: BindingConflict | None,
    ) -> None:
        """Clear the capture and announce how it ended."""
        self._capture = None
        self._dispatcher.dispatch(
            BindingCaptureEndedEvent(
                action=capture.action,
                context=capture.context.value,
                device=device,
                code=code,
                result=result,
                conflict=conflict,
                source=self,
            )
        )
