"""Gamepad/Controller management system."""

import contextlib
import math

from pyguara.events.dispatcher import EventDispatcher
from pyguara.input.events import (
    GamepadAxisEvent,
    GamepadButtonEvent,
    GamepadDisconnectedEvent,
)
from pyguara.input.protocols import IInputBackend, IJoystick
from pyguara.input.types import (
    GamepadAxis,
    GamepadButton,
    GamepadConfig,
    GamepadState,
)
from pyguara.log import get_logger

logger = get_logger(__name__)

_OTHER_AXIS = {
    GamepadAxis.LEFT_STICK_X: GamepadAxis.LEFT_STICK_Y,
    GamepadAxis.LEFT_STICK_Y: GamepadAxis.LEFT_STICK_X,
    GamepadAxis.RIGHT_STICK_X: GamepadAxis.RIGHT_STICK_Y,
    GamepadAxis.RIGHT_STICK_Y: GamepadAxis.RIGHT_STICK_X,
}
"""Each stick axis, and the one that makes a stick of it."""


def past_deadzone(value: float, deadzone: float) -> float:
    """Return how far `value` goes beyond a deadzone, on a scale up to 1.

    It starts from 0 at the edge, so nothing jumps there.

    Args:
        value: From -1 to 1. Anything not finite counts as 0.
        deadzone: From 0 up to 1, which leaves nothing.
    """
    if not math.isfinite(value) or abs(value) <= deadzone or deadzone >= 1.0:
        return 0.0
    felt = min(1.0, (abs(value) - deadzone) / (1.0 - deadzone))
    return math.copysign(felt, value)


class GamepadManager:
    """Manages gamepad/controller input with hot-plug support and multi-controller tracking.

    Features:
    - Automatic device detection and hot-plug support
    - Multiple simultaneous controllers (up to 4+)
    - Configurable deadzone for analog inputs
    - Event-driven button and axis changes
    - Rumble/vibration support (where available)
    - Thread-safe state access

    Example:
        >>> gamepad_mgr = GamepadManager(event_dispatcher, input_backend, config)
        >>> gamepad_mgr.update()
        >>> if gamepad_mgr.get_button(0, GamepadButton.A):
        >>>     print("Player 1 pressed A!")
    """

    def __init__(
        self,
        event_dispatcher: EventDispatcher,
        input_backend: IInputBackend,
        config: GamepadConfig | None = None,
    ) -> None:
        """Initialize the gamepad manager.

        Args:
            event_dispatcher: Event dispatcher for firing gamepad events.
            input_backend: Backend for joystick subsystem access and enumeration.
            config: Optional configuration for deadzone, vibration, etc.
        """
        self._event_dispatcher = event_dispatcher
        self._config = config or GamepadConfig()
        self._input_backend = input_backend
        # Controllers are keyed by a stable `controller_id` -- a small slot
        # number ("Player 1") that stays pinned to one physical device for as
        # long as it is plugged in. It is NOT the pygame device index: SDL
        # renumbers the remaining devices when one in the middle unplugs, so
        # indexing by it flags the wrong controller as gone. `_instance_ids`
        # maps our slot to SDL's stable instance id, which is what a scan
        # reconciles against.
        self._controllers: dict[int, GamepadState] = {}
        self._joysticks: dict[int, IJoystick] = {}
        self._instance_ids: dict[int, int] = {}

        # The live pads, put aside while a replay is feeding its own.
        self._aside: dict[int, GamepadState] | None = None

        if self._config.enabled:
            self._open()

    @property
    def config(self) -> GamepadConfig:
        """The settings in use. A change holds from the next `update()`."""
        return self._config

    def _open(self) -> None:
        """Start watching for pads, and take in those already there."""
        if not self._input_backend.is_initialized():
            self._input_backend.init_joysticks()
        self._scan_devices()

    def begin_replay(self) -> None:
        """Answer queries from what a replay feeds, not from the live pads."""
        if self._aside is None:
            self._aside = self._controllers
        self._controllers = {}

    def end_replay(self) -> None:
        """Go back to the live pads. What changed meanwhile fires on `update()`."""
        if self._aside is not None:
            self._controllers = self._aside
            self._aside = None

    def feed_button(
        self, controller_id: int, button: GamepadButton, down: bool
    ) -> None:
        """Set a button of a replayed pad."""
        self._fed(controller_id).button_states[button] = down

    def feed_axis(self, controller_id: int, axis: GamepadAxis, value: float) -> float:
        """Set an axis of a replayed pad.

        Returns:
            What it was.
        """
        values = self._fed(controller_id).axis_values
        previous, values[axis] = values[axis], value
        return previous

    def feed_disconnected(self, controller_id: int) -> None:
        """Unplug a replayed pad."""
        self._controllers.pop(controller_id, None)

    def _fed(self, controller_id: int) -> GamepadState:
        """Return a replayed pad, which its first event plugs in."""
        return self._controllers.setdefault(
            controller_id,
            GamepadState(controller_id, instance_id=-1, name="replayed gamepad"),
        )

    def _allocate_controller_id(self) -> int:
        """Return the lowest slot number not currently assigned to a controller."""
        candidate = 0
        while candidate in self._controllers:
            candidate += 1
        return candidate

    def _scan_devices(self) -> None:
        """Reconcile tracked controllers against the devices SDL reports now.

        Enumeration is by SDL instance id, not device index: a fresh handle is
        taken for every present device each scan (device indices may have
        shifted), and controllers whose instance id is no longer present are
        disconnected.
        """
        joystick_count = self._input_backend.get_joystick_count()

        present: dict[int, IJoystick] = {}
        for i in range(joystick_count):
            try:
                joystick = self._input_backend.get_joystick(i)
                joystick.init()
                present[joystick.get_instance_id()] = joystick
            except Exception as e:
                logger.error(
                    "Failed to query joystick at device index %d: %s",
                    i,
                    e,
                    exc_info=True,
                )

        # Disconnect controllers whose device is no longer present.
        for controller_id in list(self._controllers):
            if self._instance_ids.get(controller_id) not in present:
                self._disconnect_controller(controller_id)

        # Connect devices we are not already tracking; refresh handles for the
        # ones we are (their device index, and thus the old handle, may have
        # moved).
        instance_to_slot = {iid: cid for cid, iid in self._instance_ids.items()}
        for instance_id, joystick in present.items():
            existing_slot = instance_to_slot.get(instance_id)
            if existing_slot is not None:
                self._joysticks[existing_slot] = joystick
                continue

            try:
                controller_id = self._allocate_controller_id()
                state = GamepadState(
                    controller_id=controller_id,
                    instance_id=instance_id,
                    name=joystick.get_name(),
                    is_connected=True,
                )
                self._joysticks[controller_id] = joystick
                self._controllers[controller_id] = state
                self._instance_ids[controller_id] = instance_id
                logger.info(
                    "Connected: %s (slot %d, instance %d)",
                    state.name,
                    controller_id,
                    instance_id,
                )
            except Exception as e:
                logger.error(
                    "Failed to initialize controller (instance %d): %s",
                    instance_id,
                    e,
                    exc_info=True,
                )

    def _disconnect_controller(self, controller_id: int) -> None:
        """Mark a controller as disconnected and release its handle.

        The `GamepadState` is dropped, so the slot is free for reuse; a caller
        that queried it will see it as an unknown controller from here on.

        Args:
            controller_id: The controller ID to disconnect.
        """
        if controller_id in self._controllers:
            state = self._controllers[controller_id]
            logger.info(
                "Disconnected: %s (slot %d, instance %d)",
                state.name,
                controller_id,
                self._instance_ids.get(controller_id, -1),
            )
            del self._controllers[controller_id]
            self._event_dispatcher.dispatch(
                GamepadDisconnectedEvent(controller_id=controller_id, source=self)
            )

        if controller_id in self._joysticks:
            with contextlib.suppress(Exception):
                self._joysticks[controller_id].quit()
            del self._joysticks[controller_id]

        self._instance_ids.pop(controller_id, None)

    def update(self) -> None:
        """Update all controller states and fire events for changes.

        Call this once per frame, typically from InputManager.update().
        """
        if not self._config.enabled:
            if self._joysticks:
                self._close()
            return

        # Check for hot-plug events
        self._open()

        # Update each connected controller
        for controller_id, joystick in self._joysticks.items():
            if controller_id not in self._controllers:
                continue

            state = self._controllers[controller_id]

            # Update button states
            self._update_buttons(controller_id, joystick, state)

            # Update axis states
            self._update_axes(controller_id, joystick, state)

    def _update_buttons(
        self,
        controller_id: int,
        joystick: IJoystick,
        state: GamepadState,
    ) -> None:
        """Update button states and fire events for changes.

        Args:
            controller_id: The controller ID.
            joystick: The joystick handle.
            state: The current gamepad state.
        """
        num_buttons = joystick.get_numbuttons()

        for button in GamepadButton:
            button_index = button.value

            # Skip buttons that don't exist on this controller
            if button_index >= num_buttons:
                continue

            # Get current button state
            is_pressed = joystick.get_button(button_index)
            was_pressed = state.button_states.get(button, False)

            # Fire event if state changed
            if is_pressed != was_pressed:
                state.button_states[button] = is_pressed

                event = GamepadButtonEvent(
                    controller_id=controller_id,
                    button=button,
                    is_pressed=is_pressed,
                    source=self,
                )
                self._event_dispatcher.dispatch(event)

    def _update_axes(
        self,
        controller_id: int,
        joystick: IJoystick,
        state: GamepadState,
    ) -> None:
        """Update axis states with deadzone application and fire events for changes.

        Args:
            controller_id: The controller ID.
            joystick: The joystick handle.
            state: The current gamepad state.
        """
        num_axes = joystick.get_numaxes()
        raw = {
            axis: joystick.get_axis(axis.value)
            for axis in GamepadAxis
            if axis.value < num_axes
        }

        for axis, processed_value in self._processed(raw).items():
            previous_value = state.axis_values.get(axis, 0.0)

            # A small move is not worth an event, except the last one: a
            # stick let go of slowly would rest just off the centre for ever.
            if abs(processed_value - previous_value) > 0.01 or (
                processed_value != previous_value and abs(processed_value) in (0.0, 1.0)
            ):
                state.axis_values[axis] = processed_value

                event = GamepadAxisEvent(
                    controller_id=controller_id,
                    axis=axis,
                    value=processed_value,
                    previous_value=previous_value,
                    source=self,
                )
                self._event_dispatcher.dispatch(event)

    def _processed(self, raw: dict[GamepadAxis, float]) -> dict[GamepadAxis, float]:
        """Apply the deadzones and the sensitivity to a pad's axes.

        A stick's deadzone is a circle, measured over both its axes, so it is
        as easy to push diagonally as straight.

        Args:
            raw: What the pad reports.

        Returns:
            The same axes, each from -1 to 1 and 0 inside the deadzone.
        """
        scales = {
            axis: past_deadzone(value, self._config.trigger_deadzone)
            for axis, value in raw.items()
            if axis not in _OTHER_AXIS
        }
        for axis, other in _OTHER_AXIS.items():
            if axis not in raw:
                continue
            x, y = raw[axis], raw.get(other, 0.0)
            pushed = math.hypot(x, y)
            felt = past_deadzone(pushed, self._config.deadzone)
            scales[axis] = x * (felt / pushed) if felt > 0.0 else 0.0
        return {
            axis: max(-1.0, min(1.0, scales[axis] * self._config.axis_sensitivity))
            for axis in raw
        }

    def get_button(self, controller_id: int, button: GamepadButton) -> bool:
        """Check if a button is currently pressed.

        Args:
            controller_id: The controller ID (0-based).
            button: The button to check.

        Returns:
            True if the button is pressed, False otherwise.
        """
        if controller_id not in self._controllers:
            return False

        state = self._controllers[controller_id]
        return state.button_states.get(button, False)

    def get_axis(self, controller_id: int, axis: GamepadAxis) -> float:
        """Get the current value of an analog axis.

        Args:
            controller_id: The controller ID (0-based).
            axis: The axis to query.

        Returns:
            The axis value (-1.0 to 1.0 for sticks, 0.0 to 1.0 for triggers).
        """
        if controller_id not in self._controllers:
            return 0.0

        state = self._controllers[controller_id]
        return state.axis_values.get(axis, 0.0)

    def is_connected(self, controller_id: int) -> bool:
        """Check if a controller is currently connected.

        Args:
            controller_id: The controller ID to check.

        Returns:
            True if the controller is connected, False otherwise.
        """
        if controller_id not in self._controllers:
            return False
        return self._controllers[controller_id].is_connected

    def get_controller_name(self, controller_id: int) -> str | None:
        """Get the name of a connected controller.

        Args:
            controller_id: The controller ID.

        Returns:
            The controller name, or None if not connected.
        """
        if controller_id not in self._controllers:
            return None
        return self._controllers[controller_id].name

    def get_connected_controllers(self) -> list[int]:
        """Get a list of all connected controller IDs.

        Returns:
            List of controller IDs (0-based indices).
        """
        return [
            controller_id
            for controller_id, state in self._controllers.items()
            if state.is_connected
        ]

    def rumble(
        self,
        controller_id: int,
        low_frequency: float = 0.0,
        high_frequency: float = 0.0,
        duration_ms: int = 0,
    ) -> bool:
        """Trigger controller rumble/vibration (if supported).

        Args:
            controller_id: The controller ID.
            low_frequency: Low frequency motor intensity (0.0 to 1.0).
            high_frequency: High frequency motor intensity (0.0 to 1.0).
            duration_ms: Duration in milliseconds (0 = infinite, stopped by next call).

        Returns:
            True if rumble was triggered, False if not supported or failed.
        """
        if not self._config.vibration_enabled:
            return False

        if controller_id not in self._joysticks:
            return False

        joystick = self._joysticks[controller_id]

        try:
            return joystick.rumble(low_frequency, high_frequency, duration_ms)
        except Exception:
            logger.warning("Gamepad %d could not rumble", controller_id, exc_info=True)
            return False

    def stop_rumble(self, controller_id: int) -> bool:
        """Stop controller rumble/vibration.

        Args:
            controller_id: The controller ID.

        Returns:
            True if rumble was stopped, False if not supported or failed.
        """
        return self.rumble(controller_id, 0.0, 0.0, 0)

    def shutdown(self) -> None:
        """Let go of every pad and of the backend. Safe to call twice."""
        self.end_replay()
        self._close()
        if self._input_backend.is_initialized():
            self._input_backend.quit_joysticks()

    def _close(self) -> None:
        """Disconnect every pad, its rumble stopped."""
        for controller_id in list(self._joysticks):
            self.stop_rumble(controller_id)
            self._disconnect_controller(controller_id)
