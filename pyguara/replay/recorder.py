"""Replay recorder for capturing input events.

Records input events frame-by-frame for later playback.
"""

from __future__ import annotations

import random
import time
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version

from pyguara import native
from pyguara.log import get_logger
from pyguara.replay.types import (
    FORMAT_VERSION,
    InputEventType,
    InputFrame,
    RecordedInputEvent,
    ReplayData,
    ReplayMetadata,
    ReplayStart,
    ReplayState,
)

logger = get_logger(__name__)


class ReplayRecorder:
    """Records input events for deterministic replay.

    Captures all input events during gameplay and stores them in frames
    that can be saved and played back later.

    Example:
        recorder = ReplayRecorder()
        recorder.start_recording(seed=12345, scene_name="main")

        # In game loop
        recorder.begin_frame(frame_id, timestamp, delta_time)
        recorder.record_event(event)
        recorder.end_frame()

        # When done
        replay_data = recorder.stop_recording()
    """

    try:
        _ENGINE_VERSION = version("pyguara")
    except PackageNotFoundError:  # pragma: no cover - editable/source checkout
        _ENGINE_VERSION = "0.0.0"

    def __init__(self, engine_version: str | None = None) -> None:
        """Initialize the recorder.

        Args:
            engine_version: Version string to stamp into the replay. Defaults to
                the installed ``pyguara`` package version.
        """
        self._engine_version = engine_version or self._ENGINE_VERSION
        self._state = ReplayState.IDLE
        self._data: ReplayData | None = None
        self._current_frame: InputFrame | None = None
        self._start_time: float = 0.0
        self._seed: int = 0

    @property
    def state(self) -> ReplayState:
        """Get current recorder state."""
        return self._state

    @property
    def is_recording(self) -> bool:
        """Check if currently recording."""
        return self._state == ReplayState.RECORDING

    @property
    def frame_count(self) -> int:
        """Get number of recorded frames."""
        if self._data:
            return len(self._data.frames)
        return 0

    @property
    def seed(self) -> int:
        """Get the random seed being used."""
        return self._seed

    def start_recording(
        self,
        seed: int | None = None,
        scene_name: str = "",
        description: str = "",
    ) -> int:
        """Start recording input.

        Args:
            seed: Random seed to use. Generates one if not provided.
            scene_name: Name of the starting scene.
            description: Optional description for the replay.

        Returns:
            The seed being used for this recording.

        Raises:
            RuntimeError: If already recording.
        """
        if self._state == ReplayState.RECORDING:
            raise RuntimeError("Already recording")

        # Generate seed if not provided
        self._seed = seed if seed is not None else random.randint(0, 2**32 - 1)

        # Initialize data structure
        self._data = ReplayData(
            metadata=ReplayMetadata(
                version=FORMAT_VERSION,
                seed=self._seed,
                start_scene=scene_name,
                engine_version=self._engine_version,
                recorded_at=datetime.now(timezone.utc).isoformat(),  # noqa: UP017
                description=description,
                native_store=native.store_name(),
            )
        )

        self._start_time = time.perf_counter()
        self._state = ReplayState.RECORDING

        logger.info(f"Started recording with seed {self._seed}")
        return self._seed

    def stop_recording(self) -> ReplayData | None:
        """Stop recording and return the replay data.

        Returns:
            The recorded replay data, or None if not recording.
        """
        if self._state != ReplayState.RECORDING:
            logger.warning("Not recording, nothing to stop")
            return None

        # Finalize metadata
        if self._data:
            elapsed = time.perf_counter() - self._start_time
            self._data.metadata.duration = elapsed
            self._data.metadata.frame_count = len(self._data.frames)

        self._state = ReplayState.IDLE
        result = self._data
        self._current_frame = None

        logger.info(
            f"Stopped recording: {result.metadata.frame_count if result else 0} frames"
        )
        return result

    def record_start(self, start: ReplayStart) -> None:
        """Record where the engine was just before the first frame."""
        if self._data is not None:
            self._data.start = start

    @property
    def is_in_frame(self) -> bool:
        """Whether a frame has begun and not ended, so events are taken."""
        return self._state == ReplayState.RECORDING and self._current_frame is not None

    def begin_frame(
        self, frame_id: int, timestamp: float, delta_time: float = 0.0
    ) -> None:
        """Begin recording a new frame.

        Must be called at the start of each game frame.

        Args:
            frame_id: Sequential frame number.
            timestamp: Time in seconds from start of recording.
            delta_time: Time since previous frame.
        """
        if self._state != ReplayState.RECORDING:
            return

        self._current_frame = InputFrame(
            frame_id=frame_id,
            timestamp=timestamp,
            delta_time=delta_time,
        )

    def end_frame(self, simulated_time: float | None = None) -> None:
        """End the current frame and save it.

        Must be called once the frame's input is all in.

        Args:
            simulated_time: How much game time the frame goes on to run, or
                None when it is the frame's `delta_time`.
        """
        if self._state != ReplayState.RECORDING or not self._current_frame:
            return
        self._current_frame.simulated_time = simulated_time

        if self._data:
            self._data.frames.append(self._current_frame)
        self._current_frame = None

    def record_checksum(self, checksum: str) -> None:
        """Record what the world came to after the last frame that ended."""
        if self._data is not None and self._data.frames:
            self._data.frames[-1].checksum = checksum

    def record_event(self, event: RecordedInputEvent) -> None:
        """Record an input event in the current frame.

        Args:
            event: The input event to record.
        """
        if self._state != ReplayState.RECORDING or not self._current_frame:
            return

        self._current_frame.events.append(event)

    def record_key_down(self, code: int, modifiers: list[int] | None = None) -> None:
        """Record a keyboard key press.

        Args:
            code: Key code.
            modifiers: Held modifier key codes at the time of the press.
        """
        self.record_event(
            RecordedInputEvent(
                event_type=InputEventType.KEY_DOWN,
                device="keyboard",
                code=code,
                value=1.0,
                modifiers=list(modifiers or []),
            )
        )

    def record_key_up(self, code: int, modifiers: list[int] | None = None) -> None:
        """Record a keyboard key release.

        Args:
            code: Key code.
            modifiers: Held modifier key codes at the time of the release.
        """
        self.record_event(
            RecordedInputEvent(
                event_type=InputEventType.KEY_UP,
                device="keyboard",
                code=code,
                value=0.0,
                modifiers=list(modifiers or []),
            )
        )

    def record_mouse_down(
        self,
        button: int,
        position: tuple[float, float],
        modifiers: list[int] | None = None,
    ) -> None:
        """Record a mouse button press.

        Args:
            button: Mouse button code.
            position: Mouse position at time of press.
            modifiers: Held modifier key codes at the time of the press.
        """
        self.record_event(
            RecordedInputEvent(
                event_type=InputEventType.MOUSE_DOWN,
                device="mouse",
                code=button,
                value=1.0,
                position=position,
                modifiers=list(modifiers or []),
            )
        )

    def record_mouse_up(
        self,
        button: int,
        position: tuple[float, float],
        modifiers: list[int] | None = None,
    ) -> None:
        """Record a mouse button release.

        Args:
            button: Mouse button code.
            position: Mouse position at time of release.
            modifiers: Held modifier key codes at the time of the release.
        """
        self.record_event(
            RecordedInputEvent(
                event_type=InputEventType.MOUSE_UP,
                device="mouse",
                code=button,
                value=0.0,
                position=position,
                modifiers=list(modifiers or []),
            )
        )

    def record_mouse_move(
        self,
        position: tuple[float, float],
        delta: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        """Record a mouse movement.

        Args:
            position: New mouse position.
            delta: How far it moved.
        """
        self.record_event(
            RecordedInputEvent(
                event_type=InputEventType.MOUSE_MOVE,
                device="mouse",
                code=0,
                value=0.0,
                position=position,
                delta=delta,
            )
        )

    def record_mouse_wheel(self, x: float, y: float) -> None:
        """Record the mouse wheel turning.

        Args:
            x: How far, to the right.
            y: How far, away from the user.
        """
        self.record_event(
            RecordedInputEvent(
                event_type=InputEventType.MOUSE_WHEEL,
                device="mouse",
                code=0,
                value=0.0,
                delta=(x, y),
            )
        )

    def record_text(self, text: str) -> None:
        """Record text as the platform composed it."""
        self.record_event(
            RecordedInputEvent(
                event_type=InputEventType.TEXT_INPUT,
                device="keyboard",
                code=0,
                value=0.0,
                text=text,
            )
        )

    def record_gamepad_disconnected(self, controller_id: int) -> None:
        """Record a pad being unplugged."""
        self.record_event(
            RecordedInputEvent(
                event_type=InputEventType.GAMEPAD_DISCONNECTED,
                device="gamepad",
                code=0,
                value=0.0,
                controller_id=controller_id,
            )
        )

    def record_gamepad_button(
        self, button: int, pressed: bool, controller_id: int | None = None
    ) -> None:
        """Record a gamepad button event.

        Args:
            button: Button code.
            pressed: True if pressed, False if released.
            controller_id: Which pad it came from. Optional so existing
                callers keep working, but `InputManager` passes it -- it is
                what lets a local co-op replay route each pad back to the
                player that was holding it.
        """
        self.record_event(
            RecordedInputEvent(
                event_type=(
                    InputEventType.GAMEPAD_BUTTON_DOWN
                    if pressed
                    else InputEventType.GAMEPAD_BUTTON_UP
                ),
                device="gamepad",
                code=button,
                value=1.0 if pressed else 0.0,
                controller_id=controller_id,
            )
        )

    def record_gamepad_axis(
        self, axis: int, value: float, controller_id: int | None = None
    ) -> None:
        """Record a gamepad axis movement.

        Args:
            axis: Axis index.
            value: Axis value (-1.0 to 1.0).
            controller_id: Which pad it came from; see
                `record_gamepad_button`.
        """
        self.record_event(
            RecordedInputEvent(
                event_type=InputEventType.GAMEPAD_AXIS,
                device="gamepad",
                code=axis,
                value=value,
                controller_id=controller_id,
            )
        )

    def record_action(self, action_name: str, value: float = 1.0) -> None:
        """Record a high-level action event.

        Args:
            action_name: Name of the action.
            value: Action value (1.0 for triggered, 0.0 for released).
        """
        self.record_event(
            RecordedInputEvent(
                event_type=InputEventType.ACTION,
                device="action",
                code=0,
                value=value,
                action=action_name,
            )
        )

    def get_data(self) -> ReplayData | None:
        """Get the current replay data without stopping.

        Returns:
            Copy of current replay data, or None if not recording.
        """
        return self._data
