"""Type definitions for the replay system.

Provides data structures for recording and playing back input events
for deterministic replay.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any

from pyguara.common.fields import (
    read_duration,
    read_list,
    read_mapping,
    read_number,
    read_text,
    read_whole,
)
from pyguara.input.recorded import InputEventType as InputEventType
from pyguara.input.recorded import RecordedInputEvent as RecordedInputEvent
from pyguara.random.service import RandomService

FORMAT_VERSION = 4
"""The replay format this engine writes, and the newest one it reads.

An older file loads as it is, with what it lacks at the defaults below:

- 2 added `RecordedInputEvent.controller_id`.
- 3 added `ReplayMetadata.native_store`.
- 4 added `ReplayData.start`, `InputFrame.simulated_time` and `checksum`,
  and the text, wheel and unplugging events.
"""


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
        read_mapping(data, "a frame")
        return cls(
            frame_id=read_whole(data, "frame_id"),
            timestamp=read_number(data, "timestamp", math.nan),
            delta_time=read_duration(data, "delta_time", 0.0),
            events=[RecordedInputEvent.from_dict(e) for e in read_list(data, "events")],
            simulated_time=(
                None
                if data.get("simulated_time") is None
                else read_duration(data, "simulated_time", 0.0)
            ),
            checksum=(
                None if data.get("checksum") is None else read_text(data, "checksum")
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
        read_mapping(data, "metadata")
        return cls(
            version=read_whole(data, "version", 1),
            seed=read_whole(data, "seed", 0),
            start_scene=read_text(data, "start_scene", ""),
            engine_version=read_text(data, "engine_version", "0.0.0"),
            recorded_at=read_text(data, "recorded_at", ""),
            duration=read_duration(data, "duration", 0.0),
            frame_count=read_whole(data, "frame_count", 0),
            description=read_text(data, "description", ""),
            native_store=read_text(data, "native_store", ""),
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
        read_mapping(data, "start")
        state = read_mapping(data.get("random_state"), "random_state")
        try:
            RandomService(0).restore_state(state)
        except (KeyError, TypeError, AttributeError, OverflowError) as error:
            raise ValueError(f"random_state cannot be restored: {error}") from error
        return cls(
            accumulator=read_duration(data, "accumulator", 0.0),
            random_state=state,
            input_time=read_duration(data, "input_time", 0.0),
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
        read_mapping(data, "a replay")
        start = data.get("start")
        return cls(
            metadata=ReplayMetadata.from_dict(data.get("metadata", {})),
            frames=[InputFrame.from_dict(f) for f in read_list(data, "frames")],
            start=None if start is None else ReplayStart.from_dict(start),
        )


class ReplayState(Enum):
    """Current state of the replay system."""

    IDLE = auto()  # Not recording or playing
    RECORDING = auto()  # Currently recording input
    PLAYING = auto()  # Currently playing back input
    PAUSED = auto()  # Playback is paused
