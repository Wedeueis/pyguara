"""A recorded session plays back as it was: every device, clock and draw.

Everything goes through `Application.step()`, as in a game, with a stub pad
and a scripted window in place of the hardware.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from pyguara.application.application import Application
from pyguara.application.bootstrap import create_headless_application
from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.events.input import (
    KeyDownEvent,
    KeyUpEvent,
    MouseButtonEvent,
    MouseMotionEvent,
    MouseWheelEvent,
    TextInputEvent,
)
from pyguara.input import keys
from pyguara.input.events import OnActionEvent, OnMouseEvent
from pyguara.input.types import ActionType, GamepadAxis, GamepadButton, InputDevice
from pyguara.replay import world_checksum
from tests.integration._scenes import ClearScene
from tests.test_input_hardening import Backend, Pad

FRAMES = 12


class Walker(ClearScene):
    """Moves one entity by stick, button, key, fixed step and luck."""

    drift = 0.0

    def on_enter(self) -> None:
        entity = self.entity_manager.create_entity("walker")
        self.body = entity.add_component(Transform(position=Vector2(0, 0)))
        self.heard: list[tuple[str, float]] = []
        self.pads: list[tuple[bool, float]] = []
        self.event_dispatcher.subscribe(OnActionEvent, self._on_action)

    def on_exit(self) -> None:
        self.event_dispatcher.unsubscribe(OnActionEvent, self._on_action)

    def _on_action(self, event: OnActionEvent) -> None:
        self.heard.append((event.action_name, event.value))

    def fixed_update(self, fixed_dt: float) -> None:
        super().fixed_update(fixed_dt)
        luck = self.app._replay.rng.stream("luck").random()
        self.body.position += Vector2(1.0 + luck + self.drift, 0.0)

    def update(self, dt: float) -> None:
        super().update(dt)
        pad = self.app._input_manager.gamepad
        self.pads.append(
            (
                pad.get_button(0, GamepadButton.A),
                pad.get_axis(0, GamepadAxis.LEFT_STICK_X),
            )
        )
        self.body.position += Vector2(0.0, dt * 100.0 + self.pads[-1][1])

    def checksum(self) -> str:
        """What this world comes to."""
        return world_checksum(self.entity_manager)


class Session:
    """A headless application with one pad, its scene running."""

    def __init__(self, *, drift: float = 0.0) -> None:
        self.app: Application = create_headless_application()
        self.pad = Pad()
        self.app._input_manager.gamepad._input_backend = Backend(self.pad)
        self.events: list[Any] = []
        self.app._window.poll_events = self._poll  # type: ignore[method-assign]
        manager = self.app._input_manager
        for name, kind, device, code in (
            ("jump", ActionType.PRESS, InputDevice.GAMEPAD, GamepadButton.A),
            ("steer", ActionType.ANALOG, InputDevice.GAMEPAD, GamepadAxis.LEFT_STICK_X),
            ("run", ActionType.HOLD, InputDevice.KEYBOARD, keys.D),
        ):
            manager.register_action(name, kind)
            manager.bind_input(device, code, name)
        self.scene = Walker(self.app._event_dispatcher)
        self.scene.app = self.app  # type: ignore[attr-defined]
        self.scene.drift = drift
        self.app.begin(self.scene)

    def _poll(self) -> list[Any]:
        events, self.events = self.events, []
        return events

    def steps(self, count: int) -> None:
        for _ in range(count):
            self.app.step()

    def replay_all(self) -> None:
        """Play until the replay hands control back."""
        for _ in range(500):
            if self.app.replay_controls is None:
                return
            self.app.step()
        raise AssertionError("the replay never ended")


@pytest.fixture
def sessions() -> Iterator[Callable[..., Session]]:
    """Make sessions, and shut each down afterwards."""
    made: list[Session] = []

    def make(**options: Any) -> Session:
        made.append(Session(**options))
        return made[-1]

    yield make
    for session in made:
        session.app.shutdown()


def _record(session: Session, path: Path, frames: Callable[[int], None]) -> str:
    """Record `FRAMES` frames, `frames(i)` setting the input before each."""
    checksum = session.scene.checksum
    session.app.start_recording(checksum=checksum, checksum_interval=1)
    for index in range(FRAMES):
        frames(index)
        session.app.step()
    data = session.app.stop_recording()
    assert data is not None
    assert session.app.save_recording(data, str(path / "run"))
    return str(path / "run.replay.gz")


def _play(session: Session, path: str) -> Any:
    """Load a replay with this session's checksum; return its controls."""
    assert session.app.load_replay(path, checksum=session.scene.checksum)
    return session.app.replay_controls


def test_a_gamepad_session_plays_back(
    sessions: Callable[..., Session], tmp_path: Path
) -> None:
    """Buttons, sticks and what a game polls, unlike the pad in hand now."""
    live = sessions()

    def play(index: int) -> None:
        live.pad.down = {GamepadButton.A} if index in (2, 3, 7) else set()
        live.pad.axes = {GamepadAxis.LEFT_STICK_X: 1.0 if 4 <= index < 9 else 0.0}

    path = _record(live, tmp_path, play)
    assert ("jump", 1.0) in live.scene.heard
    assert ("steer", 1.0) in live.scene.heard

    replayed = sessions()
    replayed.pad.down = {GamepadButton.A}
    replayed.pad.axes = {GamepadAxis.LEFT_STICK_X: -1.0}
    controls = _play(replayed, path)
    replayed.steps(FRAMES)

    assert controls.diverged_at is None
    assert replayed.scene.heard == live.scene.heard
    assert replayed.scene.pads == live.scene.pads
    assert replayed.scene.body.position == live.scene.body.position

    # What the pad in hand is doing counts again from here.
    replayed.scene.heard.clear()
    replayed.steps(2)
    assert replayed.scene.heard == [("jump", 1.0), ("steer", -1.0)]


def test_a_pad_unplugged_while_recording_is_unplugged_in_the_replay(
    sessions: Callable[..., Session], tmp_path: Path
) -> None:
    live = sessions()

    def play(index: int) -> None:
        live.pad.axes = {GamepadAxis.LEFT_STICK_X: 1.0}
        if index == 5:
            live.app._input_manager.gamepad._input_backend.pads.clear()  # type: ignore[attr-defined]

    path = _record(live, tmp_path, play)
    replayed = sessions()
    controls = _play(replayed, path)
    replayed.replay_all()

    assert live.scene.heard == [("steer", 1.0), ("steer", 0.0)]
    assert replayed.scene.heard == live.scene.heard
    assert controls.diverged_at is None


def test_slow_motion_and_pauses_play_back(
    sessions: Callable[..., Session], tmp_path: Path
) -> None:
    """The game time each frame ran is recorded, not just how long it took."""
    live = sessions()

    def play(index: int) -> None:
        live.app.time_scale = 0.25 if index >= 6 else 1.0
        live.app.paused = 3 <= index < 5

    path = _record(live, tmp_path, play)
    replayed = sessions()
    controls = _play(replayed, path)
    replayed.replay_all()

    assert controls.diverged_at is None
    assert replayed.scene.body.position == live.scene.body.position


def test_recording_can_begin_in_the_middle_of_a_run(
    sessions: Callable[..., Session], tmp_path: Path
) -> None:
    """The streams are part drawn by then, and a fixed step part owed."""
    live = sessions()
    live.app._clock.tick = lambda target_fps=0: 10.0  # type: ignore[method-assign]
    live.steps(7)
    assert live.app._timestep.accumulator > 0.0
    start = Vector2(live.scene.body.position.x, live.scene.body.position.y)
    path = _record(live, tmp_path, lambda index: None)

    replayed = sessions()
    replayed.scene.body.position = start
    controls = _play(replayed, path)
    replayed.replay_all()

    assert controls.diverged_at is None
    assert replayed.scene.body.position == live.scene.body.position


def test_a_replay_that_stops_matching_says_where(
    sessions: Callable[..., Session],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A build that moves things differently is noticed at the first frame."""
    path = _record(sessions(), tmp_path, lambda index: None)
    changed = sessions(drift=0.5)
    controls = _play(changed, path)
    changed.steps(FRAMES)

    assert controls.diverged_at is not None
    assert controls.diverged_at < 3
    reports = [r for r in caplog.records if "no longer matches" in r.getMessage()]
    assert len(reports) == 1


def test_what_is_held_when_a_replay_starts_is_let_go_of(
    sessions: Callable[..., Session], tmp_path: Path
) -> None:
    """Before it starts and when it ends, for whoever was told of the press."""

    def play(index: int) -> None:
        if index == 4:
            live.events.append(KeyDownEvent(key_code=keys.D))

    live = sessions()
    path = _record(live, tmp_path, play)

    watcher = sessions()
    watcher.events.append(KeyDownEvent(key_code=keys.D))
    watcher.steps(1)
    _play(watcher, path)
    assert watcher.scene.heard == [("run", 1.0), ("run", 0.0)]
    watcher.replay_all()
    assert watcher.scene.heard[2:] == [("run", 1.0), ("run", 0.0)]


def test_text_wheel_modifiers_and_motion_play_back(
    sessions: Callable[..., Session], tmp_path: Path
) -> None:
    live, replayed = sessions(), sessions()
    seen: dict[int, list[Any]] = {}
    for session in (live, replayed):
        got = seen.setdefault(id(session), [])
        dispatcher = session.app._event_dispatcher
        dispatcher.subscribe(TextInputEvent, lambda e, g=got: g.append(e.text))
        dispatcher.subscribe(MouseWheelEvent, lambda e, g=got: g.append((e.x, e.y)))
        dispatcher.subscribe(
            OnMouseEvent,
            lambda e, g=got: g.append((e.position, e.motion, sorted(e.modifiers))),
        )
    live.app._input_manager.mouse_sensitivity = 2.0

    def play(index: int) -> None:
        if index == 1:
            live.events = [
                TextInputEvent("ç"),
                MouseWheelEvent(x=0.0, y=-1.5),
                MouseMotionEvent(x=5, y=6, rel_x=2, rel_y=3),
                MouseButtonEvent(button=1, x=5, y=6, is_down=True, modifiers={3}),
            ]

    path = _record(live, tmp_path, play)
    _play(replayed, path)
    replayed.replay_all()

    assert len(seen[id(live)]) == 4
    assert seen[id(replayed)] == seen[id(live)]


def test_right_at_the_end_of_a_replay_does_nothing(
    sessions: Callable[..., Session], tmp_path: Path
) -> None:
    """It used to seek back to the last frame, which it could not."""
    path = _record(sessions(), tmp_path, lambda index: None)
    replayed = sessions()
    controls = _play(replayed, path)
    controls.visible = True
    replayed.steps(FRAMES + 2)
    assert controls.finished

    replayed.events = [KeyDownEvent(key_code=keys.RIGHT)]
    replayed.steps(2)
    assert controls.frame == controls.total_frames


def test_a_run_being_recorded_drains_its_queue_whatever_it_costs(
    sessions: Callable[..., Session], tmp_path: Path
) -> None:
    """A time budget splits events between frames by how fast the machine is."""
    live = sessions()
    live.app._event_queue_time_budget_ms = 0.0001
    handled: list[int] = []

    def slow(event: KeyUpEvent) -> None:
        handled.append(event.key_code)
        sum(range(20_000))

    live.app._event_dispatcher.subscribe(KeyUpEvent, slow)
    for code in range(20):
        live.app._event_dispatcher.queue_event(KeyUpEvent(key_code=code))
    live.app.start_recording()
    live.app.step()
    assert handled == list(range(20))
    live.app.stop_recording()


def test_input_settings_reach_what_they_govern(
    sessions: Callable[..., Session],
) -> None:
    """On start, and as the player changes them."""
    app = sessions().app
    config = app._config_manager
    manager = app._input_manager
    assert manager.gamepad.config.deadzone == config.config.input.gamepad_deadzone

    assert config.update_setting("input", "mouse_sensitivity", 0.5)
    assert config.update_setting("input", "gamepad_deadzone", 0.4)
    assert config.update_setting("input", "gamepad_enabled", False)
    app._event_dispatcher.process_queue()

    assert manager.mouse_sensitivity == 0.5
    assert manager.gamepad.config.deadzone == 0.4
    assert manager.gamepad.config.enabled is False
