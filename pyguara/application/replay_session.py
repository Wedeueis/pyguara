"""The replay an application is recording, or playing back."""

from __future__ import annotations

from collections.abc import Callable, Iterator

from pyguara import native
from pyguara.application.timestep import FixedTimestep
from pyguara.di.container import DIContainer
from pyguara.events.dispatcher import EventDispatcher
from pyguara.input.manager import InputManager
from pyguara.log import EngineLogger
from pyguara.random.service import RandomService
from pyguara.replay.controls import SEEK_FRAMES_PER_STEP, ReplayControls
from pyguara.replay.player import ReplayPlayer
from pyguara.replay.recorder import ReplayRecorder
from pyguara.replay.serializer import ReplaySerializer
from pyguara.replay.types import InputFrame, ReplayData, ReplayStart


class ReplaySession:
    """What of an application's frame belongs to a replay.

    `Application.start_recording()` and `load_replay()` are the public way
    in. Idle until one of them is called, and never both at once.
    """

    def __init__(
        self,
        container: DIContainer,
        input_manager: InputManager,
        timestep: FixedTimestep,
        logger: EngineLogger,
    ) -> None:
        """Create an idle session.

        Args:
            container: Has the random service, which is asked for only when a
                replay needs it: an application may run without one.
            input_manager: Where input is recorded from, and played into.
            timestep: The application's, put back as the recording had it.
            logger: Where a replay that stops matching is reported.
        """
        self._container = container
        self._events = container.get(EventDispatcher)
        self._input = input_manager
        self._timestep = timestep
        self._logger = logger
        self._serializer = ReplaySerializer()
        self._recorder: ReplayRecorder | None = None
        self._player: ReplayPlayer | None = None
        self._controls: ReplayControls | None = None
        self._restart: Callable[[], None] | None = None
        self._start_accumulator = 0.0
        self._start: ReplayStart | None = None
        self._checksum: Callable[[], str] | None = None
        self._checksum_interval = 60
        self._frame_id = 0
        self._clock = 0.0

    @property
    def is_active(self) -> bool:
        """Whether the run is being recorded or played back."""
        return self._recorder is not None or self._player is not None

    @property
    def is_playing(self) -> bool:
        """Whether a replay drives the game."""
        return self._player is not None

    @property
    def controls(self) -> ReplayControls | None:
        """The controls of the replay being played, or None."""
        return self._controls

    @property
    def rng(self) -> RandomService:
        """The container's random service.

        Raises:
            ServiceNotFoundException: If the container has none. Another one
                in its place would leave a replay not reproducing for no
                visible reason.
        """
        return self._container.get(RandomService)

    def start_recording(
        self,
        seed: int | None,
        scene_name: str,
        description: str,
        checksum: Callable[[], str] | None,
        checksum_interval: int,
    ) -> int:
        """Begin recording; see `Application.start_recording()`.

        Raises:
            RuntimeError: If a replay is being played back.
            ValueError: If `checksum_interval` is not at least 1.
        """
        if checksum_interval < 1:
            raise ValueError(
                f"checksum_interval must be at least 1, got {checksum_interval}"
            )
        if self._player is not None:
            raise RuntimeError("Cannot record while a replay is playing back")

        # The seed has to be the one the game draws from: the recorder would
        # otherwise mint one of its own that no replay could reproduce.
        if seed is None:
            seed = self.rng.root_seed
        else:
            self.rng.reseed(seed)

        self._recorder = ReplayRecorder()
        seed_used = self._recorder.start_recording(
            seed=seed, scene_name=scene_name, description=description
        )
        self._input.attach_recorder(self._recorder)
        self._frame_id = 0
        self._clock = 0.0
        self._checksum = checksum
        self._checksum_interval = checksum_interval
        return seed_used

    def stop_recording(self) -> ReplayData | None:
        """Stop recording and return what was recorded, or None."""
        if self._recorder is None:
            return None
        data = self._recorder.stop_recording()
        self._input.detach_recorder()
        self._recorder = None
        return data

    def save(self, data: ReplayData, path: str, compress: bool) -> bool:
        """Write a recording to disk, and return whether that worked."""
        return self._serializer.save(data, path, compress=compress)

    def load(
        self,
        path: str,
        allow_store_mismatch: bool,
        restart: Callable[[], None] | None,
        checksum: Callable[[], str] | None,
    ) -> bool:
        """Begin playing a recording back; see `Application.load_replay()`.

        Raises:
            RuntimeError: If one is being recorded, or if this one was
                recorded with a different native store and
                `allow_store_mismatch` is False.
        """
        if self._recorder is not None:
            raise RuntimeError("Cannot play back a replay while recording")

        data = self._serializer.load(path)
        if data is None:
            return False

        recorded_store = data.metadata.native_store
        current_store = native.store_name()
        if (
            recorded_store
            and recorded_store != current_store
            and not allow_store_mismatch
        ):
            # The stores are not identical, so it would drift rather than
            # reproduce; refusing at load beats a playback that quietly stops
            # matching a few seconds in.
            raise RuntimeError(
                f"This replay was recorded with the '{recorded_store}' "
                f"store, which this engine no longer has; it runs "
                f"'{current_store}'. It will diverge rather than reproduce. "
                f"Pass `allow_store_mismatch=True` to watch it anyway."
            )

        # Before the first frame, so the recorded inputs drive a world making
        # the same random choices.
        self.rng.reseed(data.metadata.seed)

        self._input.begin_replay()
        self._player = ReplayPlayer(data)
        self._player.start_playback()
        self._controls = ReplayControls(self._player, can_rewind=restart is not None)
        self._restart = restart
        self._start_accumulator = self._timestep.accumulator
        # Put back when the first frame plays, not now: the rest of this
        # frame, and building the world, may still draw and simulate.
        self._start = data.start
        self._checksum = checksum
        self._frame_id = 0
        return True

    def begin_frame(self, frame_time: float) -> None:
        """Open a recorder frame, if recording. Call before any input."""
        recorder = self._recorder
        if recorder is None or not recorder.is_recording:
            return
        if self._frame_id == 0:
            recorder.record_start(
                ReplayStart(
                    self._timestep.accumulator, self.rng.get_state(), self._input.time
                )
            )
        recorder.begin_frame(self._frame_id, self._clock, frame_time)

    def end_frame(self, frame_time: float, simulated_time: float) -> bool:
        """Close the recorder frame, if one is open. Call after all input.

        Returns:
            Whether one was. Recording may have started during this frame,
            which is then no part of it.
        """
        recorder = self._recorder
        if recorder is None or not recorder.is_in_frame:
            return False
        recorder.end_frame(simulated_time)
        self._clock += frame_time
        self._frame_id += 1
        return True

    def record_checksum(self) -> None:
        """Sum up the world after the frame just recorded, if it is time to."""
        if self._recorder is None or self._checksum is None:
            return
        if (self._frame_id - 1) % self._checksum_interval == 0:
            self._recorder.record_checksum(self._checksum())

    def frames_due(self) -> Iterator[InputFrame]:
        """Play the recorded frames due this displayed frame.

        None while paused, one per frame at normal speed, several when fast
        or seeking. Each is yielded with its input already played, for the
        caller to simulate before asking for the next.

        Yields:
            Each frame to simulate.
        """
        player, controls = self._player, self._controls
        assert player is not None and controls is not None

        target = controls.take_seek()
        if target is None:
            due = controls.frames_due()
        else:
            if target < player.current_frame:
                self._rewind()
            due = min(target - player.current_frame, SEEK_FRAMES_PER_STEP)
            if player.current_frame + due >= target:
                controls.seek_done()

        for _ in range(due):
            index = player.current_frame
            frame = player.advance_frame()
            if frame is None:
                break
            if self._start is not None:
                self.rng.restore_state(self._start.random_state)
                self._timestep.accumulator = self._start.accumulator
                self._input.restore_time(self._start.input_time)
                self._start = None
            self._input.advance(frame.delta_time)
            for recorded_event in frame.events:
                self._input.process_replayed_event(recorded_event)
            yield frame
            self._compare_checksum(index, frame, controls)

        if player.is_finished() and not controls.visible:
            # Nobody is watching the controls, so the game takes over again.
            self._player = None
            self._controls = None
            self._input.end_replay()

    def _compare_checksum(
        self, index: int, frame: InputFrame, controls: ReplayControls
    ) -> None:
        """Say once if a replayed frame did not come out as it was recorded."""
        if (
            frame.checksum is None
            or self._checksum is None
            or controls.diverged_at is not None
        ):
            return
        if self._checksum() != frame.checksum:
            controls.note_divergence(index)
            self._logger.error(
                f"The replay no longer matches its recording at frame {index}; "
                f"what it shows from here on is not what happened."
            )

    def _rewind(self) -> None:
        """Put the world back where the recording began, to replay from there."""
        player = self._player
        assert player is not None and self._restart is not None
        self.rng.reseed(player.seed)
        # Anything scheduled during the frames being undone must not arrive
        # in the replayed run, which schedules its own again.
        self._events.cancel_delayed()
        self._timestep.accumulator = self._start_accumulator
        # Lets go of what is held while the world that heard the presses
        # is still there.
        self._input.begin_replay()
        self._restart()
        player.start_playback()
        self._start = player.start
        if self._controls is not None:
            self._controls.forget_divergence()
