"""An input event as a replay keeps it."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any

from pyguara.common.fields import (
    read_list,
    read_mapping,
    read_number,
    read_pair,
    read_text,
    read_whole,
)


class InputEventType(Enum):
    """Types of input events that can be recorded."""

    KEY_DOWN = auto()
    KEY_UP = auto()
    MOUSE_DOWN = auto()
    MOUSE_UP = auto()
    MOUSE_MOVE = auto()
    GAMEPAD_BUTTON_DOWN = auto()
    GAMEPAD_BUTTON_UP = auto()
    GAMEPAD_AXIS = auto()
    ACTION = auto()  # High-level action events
    TEXT_INPUT = auto()
    MOUSE_WHEEL = auto()
    GAMEPAD_DISCONNECTED = auto()


@dataclass
class RecordedInputEvent:
    """A single recorded input event.

    Attributes:
        event_type: Type of input event.
        device: Device type string (keyboard, mouse, gamepad).
        code: Key/button code or axis index.
        value: Event value (1.0 for press, 0.0 for release, or axis value).
        action: Optional action name if this is an action event.
        position: Optional mouse position for mouse events.
        modifiers: Held modifier key codes (shift/ctrl/alt) at event time, for
            keyboard and mouse events. Empty for other devices.
        controller_id: Which gamepad produced the event, for gamepad events;
            None for every other device. `InputManager` routes a pad to a
            player by this, so without it a replay of a local co-op session
            resolves every pad to one player and both sets of inputs arrive
            on the same character. Absent in replays recorded before the
            field existed, which read as None.
        text: The text of a text event.
        delta: How far the pointer moved, or the wheel turned.
    """

    event_type: InputEventType
    device: str
    code: int
    value: float = 1.0
    action: str | None = None
    position: tuple[float, float] | None = None
    modifiers: list[int] = field(default_factory=list)
    controller_id: int | None = None
    text: str | None = None
    delta: tuple[float, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert to serializable dictionary."""
        data: dict[str, Any] = {
            "event_type": self.event_type.name,
            "device": self.device,
            "code": self.code,
            "value": self.value,
        }
        if self.action is not None:
            data["action"] = self.action
        if self.position is not None:
            data["position"] = list(self.position)
        if self.modifiers:
            data["modifiers"] = list(self.modifiers)
        if self.controller_id is not None:
            data["controller_id"] = self.controller_id
        if self.text is not None:
            data["text"] = self.text
        if self.delta is not None:
            data["delta"] = list(self.delta)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RecordedInputEvent:
        """Create from dictionary.

        Raises:
            ValueError: If a field is missing or is not what it should be.
        """
        read_mapping(data, "an event")
        name = read_text(data, "event_type")
        if name not in InputEventType.__members__:
            raise ValueError(f"unknown event_type {name!r}")
        return cls(
            event_type=InputEventType[name],
            device=read_text(data, "device"),
            code=read_whole(data, "code"),
            value=read_number(data, "value", 1.0),
            action=None if data.get("action") is None else read_text(data, "action"),
            position=read_pair(data, "position"),
            modifiers=[
                read_whole({"modifiers": m}, "modifiers")
                for m in read_list(data, "modifiers")
            ],
            controller_id=(
                None
                if data.get("controller_id") is None
                else read_whole(data, "controller_id")
            ),
            text=None if data.get("text") is None else read_text(data, "text"),
            delta=read_pair(data, "delta"),
        )
