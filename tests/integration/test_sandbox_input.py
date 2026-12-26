"""The sandbox treats the window's events as the game itself will."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from pyguara.application.application import Application
from pyguara.application.bootstrap import (
    create_headless_application,
    create_headless_sandbox_application,
)
from pyguara.events.input import KeyDownEvent, MouseMotionEvent
from pyguara.events.window import WindowFocusEvent, WindowResizeEvent
from pyguara.input import keys
from pyguara.input.events import OnRawKeyEvent


@pytest.fixture(
    params=[create_headless_application, create_headless_sandbox_application],
    ids=["game", "sandbox"],
)
def app(request: pytest.FixtureRequest) -> Application:
    build: Callable[[], Application] = request.param
    return build()


def _feed(app: Application, monkeypatch: pytest.MonkeyPatch, *events: Any) -> None:
    waiting = [list(events), []]
    monkeypatch.setattr(app._window, "poll_events", lambda: waiting.pop(0))
    app._process_input(1 / 60)


def test_a_resize_reaches_what_draws(
    app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    resized: list[tuple[int, int]] = []
    monkeypatch.setattr(
        app,
        "_resize_render_output",
        lambda width, height: resized.append((width, height)),
    )
    _feed(app, monkeypatch, WindowResizeEvent(width=900, height=700))

    assert resized == [(900, 700)]


def test_a_key_held_when_the_window_loses_focus_is_let_go_of(
    app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    released: list[OnRawKeyEvent] = []
    app._event_dispatcher.subscribe(
        OnRawKeyEvent, released.append, filter_func=lambda event: not event.is_down
    )
    _feed(
        app, monkeypatch, KeyDownEvent(key_code=keys.A), WindowFocusEvent(focused=False)
    )
    app._event_dispatcher.process_queue()

    assert len(released) == 1


def test_a_replay_goes_on_when_the_window_loses_focus(
    app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What is held is held by the recording, which lets go of it itself."""
    heard: list[object] = []
    app._event_dispatcher.subscribe(OnRawKeyEvent, heard.append)
    app._event_dispatcher.subscribe(WindowFocusEvent, heard.append)
    app._input_manager.process_event(KeyDownEvent(key_code=keys.A))
    app._event_dispatcher.process_queue()
    heard.clear()
    monkeypatch.setattr(app._replay, "_controls", object())

    _feed(app, monkeypatch, WindowFocusEvent(focused=False))
    app._event_dispatcher.process_queue()

    assert [type(event) for event in heard] == [WindowFocusEvent]


def test_the_mouse_is_in_the_games_pixels(
    app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[object] = []
    monkeypatch.setattr(app, "_in_game_pixels", lambda event: ("moved", event))
    monkeypatch.setattr(app._input_manager, "process_event", seen.append)
    motion = MouseMotionEvent(x=1, y=2, rel_x=0, rel_y=0)
    _feed(app, monkeypatch, motion)

    assert seen == [("moved", motion)]


def test_a_tool_takes_a_key_before_the_game(monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_headless_sandbox_application()
    seen: list[object] = []
    monkeypatch.setattr(app._input_manager, "process_event", seen.append)
    _feed(
        app, monkeypatch, KeyDownEvent(key_code=keys.F1), KeyDownEvent(key_code=keys.A)
    )

    assert [event.key_code for event in seen] == [keys.A]  # type: ignore[attr-defined]


def test_scenes_and_the_run_end_before_what_they_use(
    app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[str] = []

    class Graph:
        def release(self) -> None:
            order.append("graph")

    app._render_graph = Graph()  # type: ignore[assignment]
    app._container.begin_run_scope()
    end = app._container.end_run_scope
    monkeypatch.setattr(
        app._container, "end_run_scope", lambda: (order.append("run"), end())
    )
    for name, owner, method in (
        ("scenes", app._scene_manager, "cleanup"),
        ("audio", app._audio_system, "shutdown"),
        ("window", app._window, "close"),
    ):
        monkeypatch.setattr(owner, method, lambda name=name: order.append(name))

    app.shutdown()

    assert order == ["scenes", "run", "audio", "graph", "window"]
    assert app._container.run_scope is None


def test_a_headless_application_leaves_the_settings_alone() -> None:
    app = create_headless_application()

    assert app._config_manager.config.display.fps_target == 60
