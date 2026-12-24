"""Type definitions for the replay system.

Provides data structures for recording and playing back input events
for deterministic replay.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any

from pyguara.random.service import RandomService

FORMAT_VERSION = 4
"""The replay format this engine writes, and the newest one it reads.

An older file loads as it is, with what it lacks at the defaults below:

- 2 added `RecordedInputEvent.controller_id`.
- 3 added `ReplayMetadata.native_store`.
- 4 added `ReplayData.start`, `InputFrame.simulated_time` and `checksum`,
  and the text, wheel and unplugging events.
"""


def _number(data: dict[str, Any], key: str, default: float) -> float:
    """Read a finite number.

    Raises:
        ValueError: If it is anything else.
    """
    value = data.get(key, default)
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value)
    except OverflowError:
        pass
    raise ValueError(f"{key} must be a finite number, got {value!r:.40}")


def _duration(data: dict[str, Any], key: str, default: float) -> float:
    """Read a number of seconds, 0 or more.

    Raises:
        ValueError: If it is anything else.
    """
    value = _number(data, key, default)
    if value < 0:
        raise ValueError(f"{key} cannot be negative, got {value!r}")
    return value


def _whole(data: dict[str, Any], key: str, default: int | None = None) -> int:
    """Read a whole number.

    Raises:
        ValueError: If it is anything else, or absent without a default.
    """
    value = data.get(key, default)
    if type(value) is not int:
        raise ValueError(f"{key} must be a whole number, got {value!r}")
    return value


def _text(data: dict[str, Any], key: str, default: str | None = None) -> str:
    """Read a string.

    Raises:
        ValueError: If it is anything else, or absent without a default.
    """
    value = data.get(key, default)
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string, got {value!r}")
    return value


def _pair(data: dict[str, Any], key: str) -> tuple[float, float] | None:
    """Read two finite numbers, or None when absent.

    Raises:
        ValueError: If it is anything else.
    """
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"{key} must be two numbers, got {value!r}")
    x, y = value
    return _number({key: x}, key, 0.0), _number({key: y}, key, 0.0)


def _list(data: dict[str, Any], key: str) -> list[Any]:
    """Read a list, empty when absent.

    Raises:
        ValueError: If it is anything else.
    """
    value = data.get(key, [])
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{key} must be a list, got {type(value).__name__}")
    return list(value)


def _mapping(value: Any, what: str) -> dict[str, Any]:
    """Return `value` if it is a dictionary.

    Raises:
        ValueError: If it is not.
    """
    if not isinstance(value, dict):
        raise ValueError(f"{what} must be an object, got {type(value).__name__}")
    return value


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
        _mapping(data, "an event")
        name = _text(data, "event_type")
        if name not in InputEventType.__members__:
            raise ValueError(f"unknown event_type {name!r}")
        return cls(
            event_type=InputEventType[name],
            device=_text(data, "device"),
            code=_whole(data, "code"),
            value=_number(data, "value", 1.0),
            action=None if data.get("action") is None else _text(data, "action"),
            position=_pair(data, "position"),
            modifiers=[
                _whole({"modifiers": m}, "modifiers") for m in _list(data, "modifiers")
            ],
            controller_id=(
                None
                if data.get("controller_id") is None
                else _whole(data, "controller_id")
            ),
            text=None if data.get("text") is None else _text(data, "text"),
            delta=_pair(data, "delta"),
        )


@dataclass
class InputFrame:
    """A single frame of recorded input.

    Attributes:
        frame_id: Sequential frame number.
        timestamp: Time in seconds from start of recording.
        delta_time: Time since previous frame.
        events: List of input events that occurred this frame.
        simulated_time: How much game time the frame ran, which slow motion
            and pausing make differ from `delta_time`. None in a replay that
            did not record it: the same.
        checksum: What the world came to after the frame, if it was taken.
    """

    frame_id: int
    timestamp: float
    delta_time: float = 0.0
    events: list[RecordedInputEvent] = field(default_factory=list)
    simulated_time: float | None = None
    checksum: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert to serializable dictionary."""
        data: dict[str, Any] = {
            "frame_id": self.frame_id,
            "timestamp": self.timestamp,
            "delta_time": self.delta_time,
            "events": [e.to_dict() for e in self.events],
        }
        if self.simulated_time is not None and self.simulated_time != self.delta_time:
            data["simulated_time"] = self.simulated_time
        if self.checksum is not None:
            data["checksum"] = self.checksum
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> InputFrame:
        """Create from dictionary.

        Raises:
            ValueError: If a field is missing or is not what it should be.
        """
        _mapping(data, "a frame")
        return cls(
            frame_id=_whole(data, "frame_id"),
            timestamp=_number(data, "timestamp", math.nan),
            delta_time=_duration(data, "delta_time", 0.0),
            events=[RecordedInputEvent.from_dict(e) for e in _list(data, "events")],
            simulated_time=(
                None
                if data.get("simulated_time") is None
                else _duration(data, "simulated_time", 0.0)
            ),
            checksum=(
                None if data.get("checksum") is None else _text(data, "checksum")
            ),
        )


@dataclass
class ReplayMetadata:
    """Metadata about a replay recording.

    Attributes:
        version: Replay format version.
        seed: Random seed used for the session.
        start_scene: Name of the starting scene.
        engine_version: PyGuara version used.
        recorded_at: ISO timestamp of recording.
        duration: Total duration in seconds.
        frame_count: Total number of frames.
        description: Optional description of the replay.
        native_store: Which implementation ran the simulation, `"native"`
            or `"python"` -- see `pyguara.native.store_name()`. The two
            are not bit-identical (a spatial query's candidates come back
            in a different order), so a replay made under one store is
            refused under the other. Empty means "unknown" and is not
            refused. Matching stores is necessary for a replay to
            reproduce, not sufficient.
    """

    version: int = 1
    seed: int = 0
    start_scene: str = ""
    engine_version: str = "0.0.0"
    recorded_at: str = ""
    duration: float = 0.0
    frame_count: int = 0
    description: str = ""
    native_store: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Convert to serializable dictionary."""
        return {
            "version": self.version,
            "seed": self.seed,
            "start_scene": self.start_scene,
            "engine_version": self.engine_version,
            "recorded_at": self.recorded_at,
            "duration": self.duration,
            "frame_count": self.frame_count,
            "description": self.description,
            "native_store": self.native_store,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReplayMetadata:
        """Create from dictionary.

        Raises:
            ValueError: If a field is not what it should be.
        """
        _mapping(data, "metadata")
        return cls(
            version=_whole(data, "version", 1),
            seed=_whole(data, "seed", 0),
            start_scene=_text(data, "start_scene", ""),
            engine_version=_text(data, "engine_version", "0.0.0"),
            recorded_at=_text(data, "recorded_at", ""),
            duration=_duration(data, "duration", 0.0),
            frame_count=_whole(data, "frame_count", 0),
            description=_text(data, "description", ""),
            native_store=_text(data, "native_store", ""),
        )


@dataclass
class ReplayStart:
    """What the engine itself was in the middle of when recording began.

    Attributes:
        accumulator: Game time not yet simulated by a fixed update.
        random_state: `RandomService.get_state()` at that moment.
        input_time: `InputManager.time` at that moment.
    """

    accumulator: float = 0.0
    random_state: dict[str, Any] = field(default_factory=dict)
    input_time: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Convert to serializable dictionary."""
        return {
            "accumulator": self.accumulator,
            "random_state": self.random_state,
            "input_time": self.input_time,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReplayStart:
        """Create from dictionary.

        Raises:
            ValueError: If a field is not what it should be, or the state is
                not one a `RandomService` can be put in.
        """
        _mapping(data, "start")
        state = _mapping(data.get("random_state"), "random_state")
        try:
            RandomService(0).restore_state(state)
        except (KeyError, TypeError, AttributeError, OverflowError) as error:
            raise ValueError(f"random_state cannot be restored: {error}") from error
        return cls(
            accumulator=_duration(data, "accumulator", 0.0),
            random_state=state,
            input_time=_duration(data, "input_time", 0.0),
        )


@dataclass
class ReplayData:
    """Complete replay data structure.

    Attributes:
        metadata: Replay metadata.
        frames: List of input frames.
        start: Where the engine was when recording began. None in a replay
            that did not record it: at the seed, with nothing accumulated.
    """

    metadata: ReplayMetadata = field(default_factory=ReplayMetadata)
    frames: list[InputFrame] = field(default_factory=list)
    start: ReplayStart | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert to serializable dictionary."""
        data: dict[str, Any] = {
            "metadata": self.metadata.to_dict(),
            "frames": [f.to_dict() for f in self.frames],
        }
        if self.start is not None:
            data["start"] = self.start.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReplayData:
        """Create from dictionary.

        Raises:
            ValueError: If any part of it is not what it should be.
        """
        _mapping(data, "a replay")
        start = data.get("start")
        return cls(
            metadata=ReplayMetadata.from_dict(data.get("metadata", {})),
            frames=[InputFrame.from_dict(f) for f in _list(data, "frames")],
            start=None if start is None else ReplayStart.from_dict(start),
        )


class ReplayState(Enum):
    """Current state of the replay system."""

    IDLE = auto()  # Not recording or playing
    RECORDING = auto()  # Currently recording input
    PLAYING = auto()  # Currently playing back input
    PAUSED = auto()  # Playback is paused
