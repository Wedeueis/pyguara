"""Tweens, timelines and clips when their callbacks interfere, and at the edges."""

from __future__ import annotations

from typing import Any

import pytest

from pyguara.animation.timeline import Timeline
from pyguara.animation.tween import Tween, TweenManager
from pyguara.animation.tweener import (
    TweenSystem,
    bind_tween,
    stop_property,
    stop_tweens,
    tween_property,
)
from pyguara.common.components import Transform
from pyguara.common.types import Color, Vector2
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.events.dispatcher import EventDispatcher
from pyguara.graphics.animation_system import AnimationSystem
from pyguara.graphics.components.animation import (
    AnimationClip,
    AnimationState,
    AnimationStateMachine,
    AnimationTransition,
    Animator,
    PlaybackMode,
    TransitionCondition,
    add_clip,
    add_state,
    advance_animator,
    play_clip,
    set_default_state,
)
from pyguara.graphics.components.sprite import Sprite
from pyguara.graphics.events import AnimationFrameEvent
from tests.test_animation_fsm import MockTexture


class World:
    """One entity with a transform and a sprite, and the system that tweens it."""

    def __init__(self) -> None:
        self.manager = EntityManager()
        self.system = TweenSystem(self.manager)
        self.entity: Entity = self.manager.create_entity()
        self.transform = self.entity.add_component(Transform(position=Vector2(0, 0)))
        self.sprite = self.entity.add_component(Sprite(MockTexture()))

    def run(self, seconds: float, step: float = 0.1) -> None:
        for _ in range(round(seconds / step)):
            self.system.update(step)


@pytest.fixture
def world() -> World:
    return World()


# --- colours ------------------------------------------------------------------


def test_fading_one_sprite_leaves_white_white(world: World) -> None:
    """Every sprite starts out sharing `Color.WHITE`."""
    world.sprite.color = Color.WHITE
    tween_property(world.entity, "sprite.color.a", to=-40.0, duration=1.0)
    world.run(0.5)
    assert 0 < world.sprite.color.a < 255
    assert isinstance(world.sprite.color.a, int)
    world.run(0.6)
    assert world.sprite.color == Color(255, 255, 255, 0)
    assert Color(255, 255, 255, 255) == Color.WHITE


def test_one_axis_of_a_vector_can_be_tweened(world: World) -> None:
    world.transform.position = Vector2(3, 4)
    tween_property(world.entity, "transform.position.x", to=13.0, duration=1.0)
    world.run(0.5)
    world.transform.position = Vector2(world.transform.position.x, 9)
    world.run(0.6)
    assert world.transform.position == Vector2(13, 9)


# --- callbacks ----------------------------------------------------------------


def test_what_on_complete_sets_stays_set(world: World) -> None:
    """The final value used to be written over it."""

    def home() -> None:
        world.transform.position = Vector2(-5, -5)

    tween_property(
        world.entity, "transform.position", Vector2(9, 9), 0.2, on_complete=home
    )
    world.run(0.5)
    assert world.transform.position == Vector2(-5, -5)


def test_on_complete_finds_the_final_value(world: World) -> None:
    seen = []
    tween_property(
        world.entity,
        "transform.position",
        Vector2(9, 9),
        0.2,
        on_complete=lambda: seen.append(world.transform.position),
    )
    world.run(0.3)
    assert seen == [Vector2(9, 9)]


def test_a_stopped_tween_lets_go_of_its_property(world: World) -> None:
    """Through the `Tween` that `tween_property()` returned."""
    tween = tween_property(world.entity, "transform.position", Vector2(9, 9), 1.0)
    world.run(0.3)
    tween.stop()
    world.transform.position = Vector2(100, 100)
    world.run(0.3)
    assert world.transform.position == Vector2(100, 100)
    assert not world.transform.interpolate


def test_a_tween_bound_before_it_starts_waits(world: World) -> None:
    tween = Tween(Vector2(0, 0), Vector2(8, 0), 0.2)
    bind_tween(world.entity, "transform.position", tween)
    world.transform.position = Vector2(2, 2)
    world.run(0.3)
    assert world.transform.position == Vector2(2, 2)
    tween.start()
    world.run(0.3)
    assert world.transform.position == Vector2(8, 0)


def test_a_tween_paused_by_its_own_callback_is_kept() -> None:
    manager = TweenManager()
    tween = Tween(0.0, 1.0, 1.0)
    tween.on_update = lambda value: tween.pause()
    manager.add(tween).start()
    manager.update(0.4)
    assert manager.tween_count == 1

    tween.on_update = None
    tween.resume()
    manager.update(0.7)
    assert tween.is_complete
    assert manager.tween_count == 0


def test_a_tween_that_starts_itself_again_is_kept() -> None:
    manager = TweenManager()
    tween = Tween(0.0, 1.0, 0.5)
    tween.on_complete = lambda: tween.start() if tween.elapsed else None
    manager.add(tween).start()
    manager.update(0.6)
    assert manager.tween_count == 1
    assert tween.is_playing


def test_clearing_the_manager_from_a_callback_is_allowed() -> None:
    manager = TweenManager()
    manager.add(Tween(0.0, 1.0, 0.1, on_complete=manager.clear)).start()
    manager.update(0.2)
    assert manager.tween_count == 0


def test_of_two_equal_tweens_the_right_one_is_removed() -> None:
    manager = TweenManager()
    first, second = Tween(0.0, 1.0, 1.0), Tween(0.0, 1.0, 1.0)
    manager.add(first)
    manager.add(second)
    assert manager.remove(second)
    assert manager.active_tweens[0] is first


# --- interpolation ------------------------------------------------------------


@pytest.mark.parametrize("stop", [stop_tweens, None])
def test_stopping_a_position_tween_puts_interpolation_back(
    world: World, stop: Any
) -> None:
    tween_property(world.entity, "transform.position", Vector2(9, 9), 1.0)
    assert world.transform.interpolate
    world.run(0.2)
    if stop is None:
        assert stop_property(world.entity, "transform.position") == 1
    else:
        assert stop(world.entity) == 1
    assert not world.transform.interpolate


def test_a_tween_that_takes_over_puts_it_back_when_it_ends(world: World) -> None:
    """And draws on from where the first had got to, without a break."""
    tween_property(world.entity, "transform.position", Vector2(9, 9), 1.0)
    world.run(0.2)
    world.transform.previous_position = Vector2(1, 1)
    tween_property(world.entity, "transform.position", Vector2(0, 0), 0.3)
    assert world.transform.previous_position == Vector2(1, 1)
    assert world.transform.interpolate
    world.run(0.5)
    assert not world.transform.interpolate


# --- timelines ----------------------------------------------------------------


def test_a_step_that_stops_the_timeline_stops_it() -> None:
    ran: list[str] = []
    timeline = Timeline()
    timeline.call(timeline.stop).call(lambda: ran.append("next"))
    timeline.start()
    assert timeline.update(0.1) is False
    assert not timeline.is_playing
    assert ran == []


def test_a_step_that_restarts_the_timeline_runs_the_first_again() -> None:
    ran: list[int] = []
    timeline = Timeline()

    def again() -> None:
        if len(ran) < 2:
            timeline.start()

    timeline.call(lambda: ran.append(1)).call(again).wait(1.0)
    timeline.start()
    assert timeline.update(0.1)
    assert timeline.current_step == 0
    timeline.update(0.1)
    assert ran == [1, 1]


def test_a_timeline_started_again_by_its_end_is_kept() -> None:
    timeline = Timeline()
    timeline.on_complete = timeline.start
    timeline.wait(0.1)
    timeline.start()
    assert timeline.update(0.2)
    assert timeline.is_playing


# --- clips --------------------------------------------------------------------


def _playing(loops: int, frames: int, **clip: Any) -> Animator:
    animator = Animator(Sprite(MockTexture()))
    add_clip(
        animator,
        AnimationClip(
            "spin",
            [MockTexture(f"f{i}") for i in range(frames)],
            frame_rate=10.0,
            mode=PlaybackMode.LOOP_TIMES,
            loop_count=loops,
            **clip,
        ),
    )
    play_clip(animator, "spin")
    return animator


def test_a_lag_spike_does_not_play_loops_that_are_not_there() -> None:
    """Whether the frames are crossed one at a time or all at once."""
    events = {i: (f"e{i}",) for i in range(3)}
    slow, fast = (_playing(3, 3, frame_events=events) for _ in range(2))
    one_by_one = [name for _ in range(40) for name in advance_animator(slow, 0.1001)]
    at_once = advance_animator(fast, 0.4001) + advance_animator(fast, 5.0)
    assert at_once == one_by_one
    assert fast.is_finished and slow.is_finished


@pytest.mark.parametrize("durations", [None, (0.1,)])
def test_a_clip_of_one_frame_ends_after_its_loops(durations: Any) -> None:
    animator = _playing(3, 1, frame_durations=durations)
    advance_animator(animator, 0.2001)
    assert not animator.is_finished
    advance_animator(animator, 0.1001)
    assert animator.is_finished


def test_a_frame_event_names_the_clip_it_was_on() -> None:
    """Not the one its state machine went on to in the same update."""
    animator = Animator(Sprite(MockTexture()))
    machine = AnimationStateMachine(Sprite(MockTexture()), animator)
    frames = [MockTexture("a"), MockTexture("b")]
    add_state(
        machine,
        AnimationState(
            "attacking",
            AnimationClip(
                "swing",
                frames,
                frame_rate=10.0,
                mode=PlaybackMode.ONCE,
                frame_events={1: ("hit",)},
            ),
            transitions=[
                AnimationTransition(
                    "attacking", "resting", TransitionCondition.ANIMATION_END
                )
            ],
        ),
    )
    add_state(machine, AnimationState("resting", AnimationClip("idle", frames)))
    set_default_state(machine, "attacking")
    manager, dispatcher = EntityManager(), EventDispatcher()
    manager.create_entity().add_component(machine)
    seen: list[AnimationFrameEvent] = []
    dispatcher.subscribe(AnimationFrameEvent, seen.append)

    AnimationSystem(manager, dispatcher).update(0.35)

    assert machine.current_state_name == "resting"
    assert [(event.clip_name, event.name) for event in seen] == [("swing", "hit")]
