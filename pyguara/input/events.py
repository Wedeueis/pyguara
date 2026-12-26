"""Input event definitions."""

import time
from dataclasses import dataclass, field
from typing import Any

from pyguara.events.protocols import Event
from pyguara.input.types import (
    BindingConflict,
    GamepadAxis,
    GamepadButton,
    InputDevice,
    RebindResult,
)

# `timestamp` uses `default_factory=time.time` rather than a `0.0` default:
# the engine's other event dataclasses (`pyguara/events/*.py`) settled on this
# after the events audit found a `0.0`-plus-`__post_init__` idiom made a genuine
# timestamp of 0.0 inexpressible and left every unstamped event reading 0.0.


@dataclass
class OnActionEvent(Event):
    """Fired when a semantic action is triggered (e.g., 'Jump')."""

    action_name: str
    context: str
    value: float = 1.0  # 1.0 for press, 0.0 for release, or analog value
    player: int = 0  # Which local player produced this; see PlayerRouter.
    timestamp: float = field(default_factory=time.time)
    source: Any = None


@dataclass
class OnRawKeyEvent(Event):
    """Fired when a physical key is pressed/released (low-level).

    `consumed` is set by a handler that used the press, such as the UI for a
    click on a button. A press that was used drives no action.
    """

    key_code: int
    is_down: bool
    modifiers: set[int]
    timestamp: float = field(default_factory=time.time)
    source: Any = None
    consumed: bool = False


@dataclass
class OnMouseEvent(Event):
    """Fired on mouse activity.

    `consumed` is set by a handler that used the press, such as the UI for a
    click on a button. A press that was used drives no action.
    """

    position: tuple[int, int]
    button: int = 0
    is_down: bool = False
    is_motion: bool = False
    # How far it moved, times the player's `input.mouse_sensitivity`.
    motion: tuple[float, float] = (0.0, 0.0)
    modifiers: set[int] = field(default_factory=set)
    timestamp: float = field(default_factory=time.time)
    source: Any = None
    consumed: bool = False


@dataclass
class InputContextChangedEvent(Event):
    """Fired when `InputManager`'s active input context changes.

    Lets UI, HUD and gameplay code react to a mode switch (e.g. hiding a
    reticle when the game pauses into `MENU`) without polling
    `InputManager.context` every frame.
    """

    old_context: str
    new_context: str
    timestamp: float = field(default_factory=time.time)
    source: Any = None


@dataclass
class GamepadButtonEvent(Event):
    """Fired when a gamepad button is pressed or released.

    `consumed` is set by a handler that used the press, such as the UI for a
    click on a button. A press that was used drives no action.
    """

    controller_id: int  # Which controller (0-3)
    button: GamepadButton
    is_pressed: bool  # True for press, False for release
    timestamp: float = field(default_factory=time.time)
    source: Any = None
    consumed: bool = False


@dataclass
class GamepadAxisEvent(Event):
    """Fired when a gamepad analog axis changes value.

    `consumed` is set by a handler that is using the axis, such as the UI for
    a stick moving the focus. An axis that is used drives actions at 0.
    """

    controller_id: int  # Which controller (0-3)
    axis: GamepadAxis
    value: float  # -1.0 to 1.0 for sticks, 0.0 to 1.0 for triggers
    previous_value: float = 0.0
    timestamp: float = field(default_factory=time.time)
    source: Any = None
    consumed: bool = False


@dataclass
class GamepadDisconnectedEvent(Event):
    """Fired when a previously-connected gamepad's device disappears.

    `GamepadManager` already detected hot-unplug internally (it frees the
    controller's slot so it can be reused) but never told anyone; this is
    what lets `PlayerRouter` free the player slot a disconnected controller
    held, matching how the analogous join flow already fires
    `PlayerJoinedEvent`.
    """

    controller_id: int
    timestamp: float = field(default_factory=time.time)
    source: Any = None


@dataclass
class PlayerJoinedEvent(Event):
    """Fired by `PlayerRouter` when a device is newly assigned to a player.

    Fires for `PlayerRouter.assign()` (explicit, e.g. keyboard at startup)
    and for a gamepad's own join-button press (dynamic co-op join) alike --
    both are "this device now drives this player", just triggered
    differently.
    """

    player: int
    device: InputDevice
    controller_id: int | None
    timestamp: float = field(default_factory=time.time)
    source: Any = None


@dataclass
class PlayerLeftEvent(Event):
    """Fired by `PlayerRouter` when an assigned device stops driving a player.

    Fires when a gamepad is unplugged, presses the router's leave button,
    or is taken off its slot with `PlayerRouter.release()`. Reassigning a
    device with `PlayerRouter.assign()` does not fire it for the player
    the device held before.
    """

    player: int
    device: InputDevice
    controller_id: int | None
    timestamp: float = field(default_factory=time.time)
    source: Any = None


@dataclass
class BindingCaptureEndedEvent(Event):
    """Fired when `InputManager.capture_binding` ends, bound or cancelled.

    `result` is None when it was cancelled, and `device` and `code` then
    say nothing. `conflict` names the actions that lost or swapped the key.
    """

    action: str
    context: str
    device: InputDevice | None
    code: int | None
    result: RebindResult | None
    conflict: BindingConflict | None = None
    timestamp: float = field(default_factory=time.time)
    source: Any = None
