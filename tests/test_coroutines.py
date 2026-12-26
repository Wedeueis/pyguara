"""Tests for coroutine scripting system."""

import math

import pytest

from pyguara.errors import ErrorHandlingStrategy
from pyguara.scripting.coroutines import (
    Coroutine,
    CoroutineManager,
    FixedStepTicker,
    WaitForFixedUpdate,
    WaitForFrames,
    WaitForSeconds,
    WaitUntil,
    WaitWhile,
    wait_for_fixed_update,
    wait_for_frames,
    wait_for_seconds,
    wait_until,
    wait_while,
)


class TestWaitInstructions:
    """Test wait instruction classes."""

    def test_wait_for_seconds_completes(self):
        """WaitForSeconds should complete after duration."""
        wait = WaitForSeconds(1.0)

        # Not complete initially
        assert not wait.is_complete(0.0)

        # Not complete after partial time
        assert not wait.is_complete(0.5)

        # Complete after full duration
        assert wait.is_complete(0.5)

    def test_wait_for_seconds_immediate(self):
        """WaitForSeconds with 0 duration should complete immediately."""
        wait = WaitForSeconds(0.0)

        assert wait.is_complete(0.0)

    def test_wait_until_condition_false(self):
        """WaitUntil should wait while condition is false."""
        flag = {"value": False}
        wait = WaitUntil(lambda: flag["value"])

        assert not wait.is_complete(0.0)

    def test_wait_until_condition_true(self):
        """WaitUntil should complete when condition becomes true."""
        flag = {"value": False}
        wait = WaitUntil(lambda: flag["value"])

        assert not wait.is_complete(0.0)

        flag["value"] = True
        assert wait.is_complete(0.0)

    def test_wait_while_condition_true(self):
        """WaitWhile should wait while condition is true."""
        flag = {"value": True}
        wait = WaitWhile(lambda: flag["value"])

        assert not wait.is_complete(0.0)

    def test_wait_while_condition_false(self):
        """WaitWhile should complete when condition becomes false."""
        flag = {"value": True}
        wait = WaitWhile(lambda: flag["value"])

        assert not wait.is_complete(0.0)

        flag["value"] = False
        assert wait.is_complete(0.0)


class TestConvenienceFunctions:
    """Test convenience functions."""

    def test_wait_for_seconds_function(self):
        """wait_for_seconds should create WaitForSeconds."""
        wait = wait_for_seconds(2.0)

        assert isinstance(wait, WaitForSeconds)
        assert wait.duration == 2.0

    def test_wait_until_function(self):
        """wait_until should create WaitUntil."""

        def condition():
            return True

        wait = wait_until(condition)

        assert isinstance(wait, WaitUntil)
        assert wait.condition is condition

    def test_wait_while_function(self):
        """wait_while should create WaitWhile."""

        def condition():
            return False

        wait = wait_while(condition)

        assert isinstance(wait, WaitWhile)
        assert wait.condition is condition


class TestCoroutine:
    """Test Coroutine class."""

    def test_simple_coroutine(self):
        """Simple coroutine should execute to completion."""
        executed = []

        def simple():
            executed.append(1)
            yield
            executed.append(2)
            yield
            executed.append(3)

        coro = Coroutine(simple())

        # First update: executes up to first yield
        assert coro.update(0.016)
        assert executed == [1]
        assert not coro.is_complete

        # Second update: executes to second yield
        assert coro.update(0.016)
        assert executed == [1, 2]
        assert not coro.is_complete

        # Third update: executes to completion
        assert not coro.update(0.016)
        assert executed == [1, 2, 3]
        assert coro.is_complete

    def test_coroutine_with_wait_for_seconds(self):
        """Coroutine should wait for specified duration."""
        executed = []

        def wait_sequence():
            executed.append("start")
            yield wait_for_seconds(1.0)
            executed.append("after_wait")

        coro = Coroutine(wait_sequence())

        # First update: start and begin waiting
        assert coro.update(0.016)
        assert executed == ["start"]

        # Wait not complete yet
        assert coro.update(0.5)
        assert executed == ["start"]

        # Wait complete, continue
        assert not coro.update(0.5)
        assert executed == ["start", "after_wait"]
        assert coro.is_complete

    def test_coroutine_with_wait_until(self):
        """Coroutine should wait until condition is true."""
        executed = []
        flag = {"value": False}

        def wait_sequence():
            executed.append("start")
            yield wait_until(lambda: flag["value"])
            executed.append("after_wait")

        coro = Coroutine(wait_sequence())

        # Start and begin waiting
        assert coro.update(0.016)
        assert executed == ["start"]

        # Condition still false
        assert coro.update(0.016)
        assert executed == ["start"]

        # Set condition to true
        flag["value"] = True
        assert not coro.update(0.016)
        assert executed == ["start", "after_wait"]

    def test_coroutine_with_wait_while(self):
        """Coroutine should wait while condition is true."""
        executed = []
        flag = {"value": True}

        def wait_sequence():
            executed.append("start")
            yield wait_while(lambda: flag["value"])
            executed.append("after_wait")

        coro = Coroutine(wait_sequence())

        # Start and begin waiting
        assert coro.update(0.016)
        assert executed == ["start"]

        # Condition still true, keep waiting
        assert coro.update(0.016)
        assert executed == ["start"]

        # Set condition to false
        flag["value"] = False
        assert not coro.update(0.016)
        assert executed == ["start", "after_wait"]

    def test_nested_coroutine(self):
        """Coroutine should support yielding other coroutines."""
        executed = []

        def inner():
            executed.append("inner_start")
            yield
            executed.append("inner_end")

        def outer():
            executed.append("outer_start")
            yield Coroutine(inner())
            executed.append("outer_end")

        coro = Coroutine(outer())

        # Outer starts
        assert coro.update(0.016)
        assert executed == ["outer_start", "inner_start"]

        # Inner and outer both complete
        assert not coro.update(0.016)
        assert executed == ["outer_start", "inner_start", "inner_end", "outer_end"]

    def test_nested_generator(self):
        """Coroutine should auto-wrap yielded generators."""
        executed = []

        def inner():
            executed.append("inner")
            yield

        def outer():
            executed.append("outer")
            yield inner()  # Yield generator directly

        coro = Coroutine(outer())

        assert coro.update(0.016)
        assert executed == ["outer", "inner"]

    def test_stop_coroutine(self):
        """Stopping coroutine should prevent further execution."""
        executed = []

        def sequence():
            executed.append(1)
            yield
            executed.append(2)
            yield
            executed.append(3)

        coro = Coroutine(sequence())

        coro.update(0.016)
        assert executed == [1]

        coro.stop()
        assert coro.is_complete

        # Further updates should do nothing
        coro.update(0.016)
        assert executed == [1]

    def test_stop_nested_coroutine(self):
        """Stopping outer coroutine should stop nested ones."""
        executed = []

        def inner():
            executed.append("inner_start")
            yield
            executed.append("inner_end")

        def outer():
            executed.append("outer_start")
            yield Coroutine(inner())
            executed.append("outer_end")

        coro = Coroutine(outer())

        coro.update(0.016)
        assert executed == ["outer_start", "inner_start"]

        coro.stop()

        # Further updates should do nothing
        coro.update(0.016)
        assert executed == ["outer_start", "inner_start"]


class TestCoroutineManager:
    """Test CoroutineManager class."""

    def test_manager_creation(self):
        """CoroutineManager should initialize empty."""
        manager = CoroutineManager()

        assert manager.active_count == 0

    def test_start_coroutine(self):
        """Should start and track coroutines."""

        def simple():
            yield

        manager = CoroutineManager()
        coro = manager.start_coroutine(simple())

        assert manager.active_count == 1
        assert isinstance(coro, Coroutine)

    def test_update_coroutines(self):
        """Should update all active coroutines."""
        executed = []

        def coro1():
            executed.append("coro1_1")
            yield
            executed.append("coro1_2")

        def coro2():
            executed.append("coro2_1")
            yield
            executed.append("coro2_2")

        manager = CoroutineManager()
        manager.start_coroutine(coro1())
        manager.start_coroutine(coro2())

        # First update
        manager.update(0.016)
        assert "coro1_1" in executed
        assert "coro2_1" in executed
        assert manager.active_count == 2

        # Second update - both complete
        manager.update(0.016)
        assert "coro1_2" in executed
        assert "coro2_2" in executed
        assert manager.active_count == 0

    def test_auto_remove_completed(self):
        """Completed coroutines should be auto-removed."""

        def short():
            yield

        def long():
            yield
            yield
            yield

        manager = CoroutineManager()
        manager.start_coroutine(short())
        manager.start_coroutine(long())

        assert manager.active_count == 2

        # After one update, both still active
        manager.update(0.016)
        assert manager.active_count == 2

        # After second update, short completes
        manager.update(0.016)
        assert manager.active_count == 1

    def test_stop_specific_coroutine(self):
        """Should be able to stop specific coroutine."""

        def sequence():
            yield
            yield
            yield

        manager = CoroutineManager()
        coro1 = manager.start_coroutine(sequence())
        manager.start_coroutine(sequence())

        assert manager.active_count == 2

        manager.stop_coroutine(coro1)
        assert manager.active_count == 1

        # Verify coro2 still runs
        manager.update(0.016)
        assert manager.active_count == 1

    def test_stop_nonexistent_coroutine(self):
        """Stopping nonexistent coroutine should return False."""

        def sequence():
            yield

        manager = CoroutineManager()
        coro = Coroutine(sequence())

        result = manager.stop_coroutine(coro)
        assert result is False

    def test_stop_all(self):
        """Should stop all active coroutines."""

        def sequence():
            yield
            yield
            yield

        manager = CoroutineManager()
        manager.start_coroutine(sequence())
        manager.start_coroutine(sequence())
        manager.start_coroutine(sequence())

        assert manager.active_count == 3

        manager.stop_all()
        assert manager.active_count == 0

    def test_active_coroutines_is_copy(self):
        """active_coroutines should return a copy."""

        def sequence():
            yield

        manager = CoroutineManager()
        manager.start_coroutine(sequence())

        active = manager.active_coroutines
        active.clear()

        assert manager.active_count == 1


class TestCoroutineIntegration:
    """Test complex coroutine scenarios."""

    def test_sequence_with_multiple_waits(self):
        """Coroutine with multiple wait instructions."""
        executed = []

        def sequence():
            executed.append("start")
            yield wait_for_seconds(0.5)
            executed.append("after_0.5s")
            yield wait_for_seconds(0.5)
            executed.append("after_1.0s")
            yield wait_for_seconds(0.5)
            executed.append("after_1.5s")

        manager = CoroutineManager()
        manager.start_coroutine(sequence())

        # Start
        manager.update(0.016)
        assert executed == ["start"]

        # First wait (need ~0.5s)
        for _ in range(31):  # 31 * 0.016 = 0.496
            manager.update(0.016)
        manager.update(0.016)  # Complete first wait
        assert "after_0.5s" in executed

        # Second wait
        for _ in range(31):
            manager.update(0.016)
        manager.update(0.016)
        assert "after_1.0s" in executed

        # Third wait
        for _ in range(31):
            manager.update(0.016)
        manager.update(0.016)
        assert "after_1.5s" in executed

        assert manager.active_count == 0

    def test_parallel_coroutines_with_different_durations(self):
        """Multiple coroutines with different completion times."""
        results = []

        def fast():
            yield wait_for_seconds(0.1)
            results.append("fast")

        def medium():
            yield wait_for_seconds(0.2)
            results.append("medium")

        def slow():
            yield wait_for_seconds(0.3)
            results.append("slow")

        manager = CoroutineManager()
        manager.start_coroutine(fast())
        manager.start_coroutine(medium())
        manager.start_coroutine(slow())

        # Update for 0.15s (fast completes)
        for _ in range(10):
            manager.update(0.016)

        assert "fast" in results
        assert manager.active_count == 2

        # Update for another 0.1s (medium completes)
        for _ in range(7):
            manager.update(0.016)

        assert "medium" in results
        assert manager.active_count == 1

        # Update for another 0.15s (slow completes)
        for _ in range(10):
            manager.update(0.016)

        assert "slow" in results
        assert manager.active_count == 0

    def test_coroutine_chain(self):
        """Coroutine that starts other coroutines."""
        executed = []

        def subtask():
            executed.append("subtask_start")
            yield wait_for_seconds(0.1)
            executed.append("subtask_end")

        def main_task():
            executed.append("main_start")
            yield subtask()
            executed.append("main_middle")
            yield subtask()
            executed.append("main_end")

        manager = CoroutineManager()
        manager.start_coroutine(main_task())

        # Start main and first subtask
        manager.update(0.016)
        assert executed == ["main_start", "subtask_start"]

        # Complete first subtask
        for _ in range(7):
            manager.update(0.016)

        assert "subtask_end" in executed
        assert "main_middle" in executed

        # Complete second subtask
        for _ in range(7):
            manager.update(0.016)

        assert executed[-1] == "main_end"
        assert manager.active_count == 0

    def test_conditional_waiting(self):
        """Use wait_until for game state checking."""
        game_state = {"score": 0}

        def wait_for_score():
            yield wait_until(lambda: game_state["score"] >= 10)

        manager = CoroutineManager()
        manager.start_coroutine(wait_for_score())

        # Coroutine waits
        for _ in range(10):
            manager.update(0.016)
            game_state["score"] += 1

        assert manager.active_count == 1

        # Score reaches 10
        manager.update(0.016)
        assert manager.active_count == 0

    def test_yield_none_continues_immediately(self):
        """Yielding None should continue on next update."""
        executed = []

        def sequence():
            executed.append(1)
            yield None
            executed.append(2)
            yield None
            executed.append(3)

        coro = Coroutine(sequence())

        coro.update(0.016)
        assert executed == [1]

        coro.update(0.016)
        assert executed == [1, 2]

        coro.update(0.016)
        assert executed == [1, 2, 3]


class TestGeneratorCleanup:
    """stop() must close the generator so finally-blocks run now, not at GC."""

    def test_stop_runs_finally_block(self):
        """Stopping a coroutine runs its pending finally immediately."""
        cleaned = []

        def with_cleanup():
            try:
                while True:
                    yield
            finally:
                cleaned.append("clean")

        coro = Coroutine(with_cleanup())
        coro.update(0.016)
        assert cleaned == []

        coro.stop()
        assert cleaned == ["clean"]

    def test_manager_stop_coroutine_runs_finally(self):
        """CoroutineManager.stop_coroutine closes the generator too."""
        cleaned = []

        def with_cleanup():
            try:
                while True:
                    yield
            finally:
                cleaned.append("clean")

        manager = CoroutineManager()
        coro = manager.start_coroutine(with_cleanup())
        manager.update(0.016)

        assert manager.stop_coroutine(coro) is True
        assert cleaned == ["clean"]

    def test_manager_stop_all_runs_finally(self):
        """stop_all closes every generator it drops."""
        cleaned = []

        def with_cleanup(tag):
            try:
                while True:
                    yield
            finally:
                cleaned.append(tag)

        manager = CoroutineManager()
        manager.start_coroutine(with_cleanup("a"))
        manager.start_coroutine(with_cleanup("b"))
        manager.update(0.016)

        manager.stop_all()
        assert sorted(cleaned) == ["a", "b"]

    def test_stop_is_idempotent(self):
        """Calling stop() twice is harmless and runs cleanup once."""
        cleaned = []

        def with_cleanup():
            try:
                yield
            finally:
                cleaned.append(1)

        coro = Coroutine(with_cleanup())
        coro.update(0.016)
        coro.stop()
        coro.stop()
        assert cleaned == [1]
        assert coro.is_complete

    def test_stop_from_inside_own_body_does_not_raise(self):
        """A coroutine stopping itself mid-body must not raise from update()."""
        manager = CoroutineManager()
        seen = []

        def suicidal():
            seen.append("run")
            manager.stop_all()
            yield

        manager.start_coroutine(suicidal())
        manager.update(0.016)  # must not raise "generator already executing"

        assert seen == ["run"]
        assert manager.active_count == 0


class TestErrorContainment:
    """A raising coroutine must not corrupt the manager or drop its siblings."""

    def _sibling(self, log, tag):
        def gen():
            while True:
                log.append(tag)
                yield

        return gen()

    def _raiser(self, log):
        def gen():
            log.append("raiser")
            yield
            raise RuntimeError("scripted logic blew up")

        return gen()

    def test_log_strategy_contains_the_failure(self):
        """Under LOG, the offender is dropped and every sibling still runs."""
        log = []
        manager = CoroutineManager(error_strategy=ErrorHandlingStrategy.LOG)
        manager.start_coroutine(self._sibling(log, "a"))
        manager.start_coroutine(self._raiser(log))
        manager.start_coroutine(self._sibling(log, "b"))

        manager.update(0.016)  # everyone hits their first yield
        log.clear()

        manager.update(0.016)  # raiser raises; must be swallowed

        assert log == ["a", "b"]  # both siblings ran, in order
        assert manager.active_count == 2  # raiser gone, siblings kept

        log.clear()
        manager.update(0.016)
        assert log == ["a", "b"]  # steady state, no stale/dead entry

    def test_ignore_strategy_contains_the_failure(self):
        """Under IGNORE the failure is also contained."""
        log = []
        manager = CoroutineManager(error_strategy=ErrorHandlingStrategy.IGNORE)
        manager.start_coroutine(self._raiser(log))
        manager.start_coroutine(self._sibling(log, "b"))

        manager.update(0.016)
        manager.update(0.016)

        assert manager.active_count == 1
        assert "b" in log

    def test_raise_strategy_propagates_but_keeps_state_consistent(self):
        """Under RAISE (default) it propagates, yet unreached siblings survive."""
        log = []
        manager = CoroutineManager()  # default RAISE
        manager.start_coroutine(self._sibling(log, "a"))
        manager.start_coroutine(self._raiser(log))
        manager.start_coroutine(self._sibling(log, "b"))

        manager.update(0.016)

        with pytest.raises(RuntimeError, match="blew up"):
            manager.update(0.016)

        # The raiser is gone; the sibling the loop never reached is preserved.
        assert manager.active_count == 2
        log.clear()
        manager.update(0.016)
        assert sorted(log) == ["a", "b"]

    def test_nested_coroutine_error_is_contained(self):
        """An exception in a nested coroutine is handled by the strategy."""
        resumed = []

        def inner_bad():
            yield
            raise ValueError("inner blew up")

        def outer():
            yield inner_bad()
            resumed.append("outer resumed")

        manager = CoroutineManager(error_strategy=ErrorHandlingStrategy.LOG)
        manager.start_coroutine(outer())
        manager.update(0.016)
        manager.update(0.016)

        assert resumed == []  # outer did not resume past the failed child
        assert manager.active_count == 0


class TestReentrantMutation:
    """Coroutines may start/stop coroutines from inside their own update."""

    def test_stopping_an_earlier_sibling_does_not_skip_a_later_one(self):
        log = []
        handles = {}

        def mk(tag):
            def gen():
                while True:
                    log.append(tag)
                    if tag == "c2":
                        manager.stop_coroutine(handles["c1"])
                    yield

            return gen()

        manager = CoroutineManager()
        for tag in ("c1", "c2", "c3", "c4"):
            handles[tag] = manager.start_coroutine(mk(tag))

        manager.update(0.016)

        assert log == ["c1", "c2", "c3", "c4"]  # c3 not skipped by the removal
        assert manager.active_count == 3

    def test_a_coroutine_started_mid_frame_is_carried_forward(self):
        log = []

        def child():
            while True:
                log.append("child")
                yield

        def parent():
            log.append("parent")
            manager.start_coroutine(child())
            yield
            log.append("parent-again")

        manager = CoroutineManager()
        manager.start_coroutine(parent())

        manager.update(0.016)
        assert log == ["parent"]  # child does not run the frame it is started
        assert manager.active_count == 2  # child was not lost

        log.clear()
        manager.update(0.016)
        assert log == ["parent-again", "child"]

    def test_stop_all_from_inside_a_body_clears_everything(self):
        log = []

        def mk(tag):
            def gen():
                while True:
                    log.append(tag)
                    if tag == "c2":
                        manager.stop_all()
                    yield

            return gen()

        manager = CoroutineManager()
        for tag in ("c1", "c2", "c3", "c4"):
            manager.start_coroutine(mk(tag))

        manager.update(0.016)

        assert manager.active_count == 0


class TestOwnerTagging:
    """Stopping a group of sequences by tag (#55, both P1 rows).

    `CoroutineManager` is an app-global DI singleton, so nothing stopped a
    sequence when the thing it belonged to went away: a killed enemy's
    scripted attack pattern kept running against a despawned entity, and a
    sequence started in one scene kept ticking in the next. One owner tag
    answers both.
    """

    @staticmethod
    def _forever():
        while True:
            yield wait_for_seconds(0.01)

    def test_stop_by_stops_only_that_owner(self) -> None:
        manager = CoroutineManager()
        manager.start_coroutine(self._forever(), owner="enemy_1")
        manager.start_coroutine(self._forever(), owner="enemy_1")
        manager.start_coroutine(self._forever(), owner="enemy_2")

        assert manager.stop_by("enemy_1") == 2
        assert manager.active_count == 1

    def test_stop_by_marks_them_done(self) -> None:
        manager = CoroutineManager()
        coroutine = manager.start_coroutine(self._forever(), owner="e")

        manager.stop_by("e")

        assert coroutine.done is True

    def test_an_untagged_coroutine_is_never_caught(self) -> None:
        manager = CoroutineManager()
        manager.start_coroutine(self._forever())

        assert manager.stop_by(None) == 0
        assert manager.active_count == 1

    def test_stop_by_none_is_not_stop_all(self) -> None:
        """None is the untagged default, so treating it as a group would make
        a forgotten argument quietly destructive. `stop_all()` means all."""
        manager = CoroutineManager()
        manager.start_coroutine(self._forever(), owner="a")
        manager.start_coroutine(self._forever())

        assert manager.stop_by(None) == 0
        assert manager.active_count == 2

    def test_stop_by_an_unknown_owner_is_harmless(self) -> None:
        manager = CoroutineManager()
        manager.start_coroutine(self._forever(), owner="a")

        assert manager.stop_by("nobody") == 0
        assert manager.active_count == 1

    def test_owner_defaults_to_none(self) -> None:
        manager = CoroutineManager()
        assert manager.start_coroutine(self._forever()).owner is None


class TestCompletionAndResult:
    """What a sequence returns, and telling a caller it finished (#55 P2).

    `StopIteration.value` -- a generator's `return` -- used to be caught and
    discarded, so a fire-and-forget sequence had no way to report anything
    back, and there was no completion signal at all.
    """

    def test_a_returned_value_is_captured(self) -> None:
        def returns_value():
            yield wait_for_seconds(0.0)
            return 42

        manager = CoroutineManager()
        coroutine = manager.start_coroutine(returns_value())
        for _ in range(4):
            manager.update(0.05)

        assert coroutine.done is True
        assert coroutine.result == 42

    def test_on_complete_fires_once_with_the_result(self) -> None:
        def returns_value():
            yield wait_for_seconds(0.0)
            return "done"

        seen: list[object] = []
        manager = CoroutineManager()
        coroutine = manager.start_coroutine(returns_value())
        coroutine.on_complete(lambda c: seen.append(c.result))

        for _ in range(6):
            manager.update(0.05)

        assert seen == ["done"]

    def test_a_stopped_coroutine_reports_no_result(self) -> None:
        """How a caller tells "stopped" from "returned": both finish, only
        one has a result."""

        def forever():
            while True:
                yield wait_for_seconds(0.01)

        manager = CoroutineManager()
        coroutine = manager.start_coroutine(forever(), owner="x")
        seen: list[object] = []
        coroutine.on_complete(lambda c: seen.append(c.result))

        manager.stop_by("x")

        assert coroutine.done is True
        assert coroutine.result is None
        assert seen == [None]

    def test_a_late_subscriber_is_still_told(self) -> None:
        """Registering after the fact must not wait for an event that can no
        longer come."""

        def immediate():
            return
            yield  # pragma: no cover - makes this a generator

        manager = CoroutineManager()
        coroutine = manager.start_coroutine(immediate())
        manager.update(0.016)

        seen: list[object] = []
        coroutine.on_complete(lambda c: seen.append(c.done))

        assert seen == [True]

    def test_completion_notifies_only_once(self) -> None:
        def immediate():
            return
            yield  # pragma: no cover

        manager = CoroutineManager()
        coroutine = manager.start_coroutine(immediate())
        calls: list[int] = []
        coroutine.on_complete(lambda _c: calls.append(1))

        manager.update(0.016)
        manager.update(0.016)
        coroutine.stop()

        assert calls == [1]


class TestFrameAndFixedWaits:
    """Frame-count and fixed-step waits (#55 P2).

    Only time and predicate waits existed, so "skip a frame" had to be
    spelled as a `WaitForSeconds` guess -- and because the manager is ticked
    from the variable-rate update, there was no way to sync to the fixed step
    at all.
    """

    def test_wait_for_frames_resumes_after_that_many_updates(self) -> None:
        log: list[str] = []

        def counts():
            log.append("a")
            yield WaitForFrames(3)
            log.append("b")

        manager = CoroutineManager()
        manager.start_coroutine(counts())

        for _ in range(3):
            manager.update(0.016)
        assert log == ["a"]

        manager.update(0.016)
        assert log == ["a", "b"]

    def test_wait_for_frames_ignores_dt(self) -> None:
        """Frame-counted, not timed: a long frame must not skip ahead."""
        instruction = WaitForFrames(2)
        assert instruction.is_complete(99.0) is False
        assert instruction.is_complete(99.0) is True

    def test_zero_frames_completes_immediately(self) -> None:
        assert WaitForFrames(0).is_complete(0.016) is True

    def test_negative_frames_completes_immediately(self) -> None:
        """Rather than waiting forever, which is what a countdown from a
        negative would do."""
        assert WaitForFrames(-5).is_complete(0.016) is True

    def test_wait_for_fixed_update_waits_for_a_fixed_step(self) -> None:
        ticker = FixedStepTicker()
        log: list[str] = []

        def sync():
            log.append("start")
            yield WaitForFixedUpdate(ticker)
            log.append("after")

        manager = CoroutineManager()
        manager._fixed_ticker = ticker
        manager.start_coroutine(sync())

        manager.update(0.016)
        manager.update(0.016)
        assert log == ["start"]  # variable updates alone do not satisfy it

        ticker.advance()
        manager.update(0.016)
        assert log == ["start", "after"]

    def test_the_manager_advances_the_ticker(self) -> None:
        manager = CoroutineManager()
        before = manager.fixed_ticker.count

        manager.notify_fixed_update()

        assert manager.fixed_ticker.count == before + 1

    def test_two_waits_in_one_frame_both_see_the_next_step(self) -> None:
        """A counter rather than a flag, so they do not race to consume one
        signal."""
        ticker = FixedStepTicker()
        first, second = WaitForFixedUpdate(ticker), WaitForFixedUpdate(ticker)

        ticker.advance()

        assert first.is_complete(0.016) is True
        assert second.is_complete(0.016) is True

    def test_the_convenience_functions_build_the_instructions(self) -> None:
        assert isinstance(wait_for_frames(2), WaitForFrames)
        assert isinstance(wait_for_fixed_update(), WaitForFixedUpdate)


class TestTeardown:
    """Stopping cleans up first, tells second, and always finishes."""

    def test_the_cleanup_has_run_when_a_subscriber_hears(self) -> None:
        log: list[str] = []

        def inner():
            try:
                yield
            finally:
                log.append("inner")

        def outer():
            try:
                yield inner()
            finally:
                log.append("outer")

        manager = CoroutineManager()
        handle = manager.start_coroutine(outer())
        handle.on_complete(lambda _c: log.append("told"))
        manager.update(0.016)

        manager.stop_coroutine(handle)

        assert log == ["inner", "outer", "told"]

    def test_a_subscriber_that_raises_leaks_nothing(self) -> None:
        log: list[str] = []

        def body():
            try:
                yield
            finally:
                log.append("closed")

        def broken(_c: Coroutine) -> None:
            raise RuntimeError("subscriber")

        manager = CoroutineManager()
        handle = manager.start_coroutine(body())
        handle.on_complete(broken)
        handle.on_complete(lambda _c: log.append("told"))
        manager.update(0.016)

        manager.stop_all()

        assert log == ["closed", "told"]

    def test_a_cleanup_that_raises_does_not_keep_the_others_running(self) -> None:
        closed: list[int] = []

        def body(number: int):
            try:
                yield
            finally:
                closed.append(number)
                raise RuntimeError(f"cleanup {number}")

        manager = CoroutineManager()
        for number in range(3):
            manager.start_coroutine(body(number), owner="scene")
        manager.update(0.016)

        assert manager.stop_by("scene") == 3
        assert closed == [0, 1, 2]
        assert manager.active_count == 0

    def test_one_that_stops_itself_is_cleaned_up_at_once(self) -> None:
        log: list[str] = []
        manager = CoroutineManager()

        def body():
            try:
                handle.stop()
                yield
                log.append("went on")
            finally:
                log.append("closed")

        handle = manager.start_coroutine(body())
        handle.on_complete(lambda _c: log.append("told"))
        manager.update(0.016)

        assert log == ["closed", "told"]
        assert manager.active_count == 0

    def test_a_nested_sequence_may_stop_the_one_waiting_for_it(self) -> None:
        log: list[str] = []
        manager = CoroutineManager()

        def inner():
            handle.stop()
            yield
            log.append("inner went on")

        def outer():
            yield inner()
            log.append("outer went on")

        handle = manager.start_coroutine(outer())
        for _ in range(3):
            manager.update(0.016)

        assert log == []
        assert handle.done and manager.active_count == 0


class TestWaitingAgain:
    def test_two_managers_do_not_share_a_fixed_step(self) -> None:
        log: list[str] = []

        def body():
            yield WaitForFixedUpdate()
            log.append("stepped")

        here, elsewhere = CoroutineManager(), CoroutineManager()
        here.start_coroutine(body())
        here.update(0.016)

        elsewhere.notify_fixed_update()
        here.update(0.016)
        assert log == []

        here.notify_fixed_update()
        here.update(0.016)
        assert log == ["stepped"]

    def test_a_nested_sequence_waits_for_the_same_step(self) -> None:
        log: list[str] = []

        def inner():
            yield wait_for_fixed_update()
            log.append("stepped")

        def outer():
            yield Coroutine(inner())

        manager = CoroutineManager()
        manager.start_coroutine(outer())
        manager.update(0.016)
        manager.notify_fixed_update()
        manager.update(0.016)

        assert log == ["stepped"]

    def test_an_instruction_yielded_twice_waits_twice(self) -> None:
        pause = WaitForSeconds(1.0)
        times: list[int] = []
        ticks = 0

        def body():
            for _ in range(2):
                yield pause
                times.append(ticks)

        manager = CoroutineManager()
        manager.start_coroutine(body())
        for _ in range(8):
            ticks += 1
            manager.update(0.5)

        assert times == [3, 5]

    def test_waiting_for_nan_seconds_is_refused(self) -> None:
        with pytest.raises(ValueError, match="NaN"):
            WaitForSeconds(float("nan"))

    def test_every_instruction_is_exported(self) -> None:
        import pyguara.scripting as scripting
        from pyguara.scripting import coroutines

        for name, value in vars(coroutines).items():
            if name.lower().startswith("wait") or name == "FixedStepTicker":
                assert getattr(scripting, name) is value
                assert name in scripting.__all__


class TestElapsedTime:
    """A bare yield returns the seconds the next update brings."""

    def test_a_bare_yield_returns_the_updates_seconds(self):
        seen = []

        def script():
            while True:
                seen.append((yield))

        coroutine = Coroutine(script())
        for dt in (0.1, 0.2, 0.3):
            coroutine.update(dt)
        assert seen == [0.2, 0.3]

    def test_a_wait_returns_nothing(self):
        seen = []

        def script():
            seen.append((yield WaitForSeconds(0.1)))
            seen.append((yield))

        coroutine = Coroutine(script())
        for _ in range(3):
            coroutine.update(0.2)
        assert seen == [None, 0.2]

    def test_it_reaches_a_sequence_inside_another(self):
        moved = []

        def move():
            moved.append((yield))

        def script():
            yield from move()
            yield move()

        coroutine = Coroutine(script())
        for dt in (0.1, 0.2, 0.3):
            coroutine.update(dt)
        assert moved == [0.2, 0.3]

    def test_an_iterator_that_is_no_generator_still_runs(self):
        coroutine = Coroutine(iter([None, None]))
        assert [coroutine.update(0.1) for _ in range(3)] == [True, True, False]


class TestFinish:
    """Skipping to the end does the rest instead of dropping it."""

    def test_everything_left_is_done_at_once(self):
        done = []

        def inner():
            yield wait_for_frames(3)
            done.append("inner")

        def script():
            yield wait_for_seconds(5.0)
            done.append("waited")
            yield inner()
            passed = 0.0
            while passed < 2.0:
                passed += yield
            done.append("moved")
            return "result"

        coroutine = Coroutine(script())
        coroutine.update(0.1)
        assert coroutine.finish()
        assert done == ["waited", "inner", "moved"]
        assert coroutine.done and coroutine.result == "result"

    def test_a_condition_that_does_not_hold_is_not_passed(self):
        door = {"open": False}
        done = []

        def script():
            yield wait_for_seconds(5.0)
            yield wait_until(lambda: door["open"])
            done.append("through")

        coroutine = Coroutine(script())
        assert not coroutine.finish(max_steps=20)
        assert not coroutine.done and done == []
        door["open"] = True
        assert coroutine.finish()
        assert done == ["through"]

    @pytest.mark.parametrize("nested", [False, True])
    def test_a_condition_that_does_not_hold_is_asked_for_once(self, nested):
        """Nothing changes it while the rest of the game stands still."""
        asked = []

        def waiting():
            yield wait_for_seconds(5.0)
            yield WaitWhile(lambda: asked.append(1) is None)

        def script():
            yield waiting()

        coroutine = Coroutine(script() if nested else waiting())
        assert not coroutine.finish()
        assert len(asked) <= 2
        assert not coroutine.done

    def test_a_wait_without_end_is_not_passed(self):
        def script():
            yield WaitForSeconds(math.inf)

        assert not Coroutine(script()).finish()

    def test_any_number_of_frames_is_over_at_once(self):
        def script():
            yield WaitForFrames(1_000_000)
            for _ in range(3):
                yield again
            return "end"

        again = WaitUntil(lambda: True)
        coroutine = Coroutine(script())
        assert coroutine.finish()
        assert coroutine.result == "end"

    def test_a_fixed_step_is_not_waited_for(self):
        manager = CoroutineManager()
        done = []

        def inner():
            yield wait_for_fixed_update()
            done.append("inner")

        def script():
            yield inner()
            yield WaitForFixedUpdate(FixedStepTicker())
            done.append("outer")

        def other():
            yield wait_for_fixed_update()
            done.append("other")

        coroutine = manager.start_coroutine(script())
        manager.start_coroutine(other())
        manager.update(0.1)
        assert coroutine.finish()
        manager.update(0.1)
        assert done == ["inner", "outer"]

    def test_one_that_stops_itself_on_the_way_is_cleaned_up(self):
        log = []

        def script():
            try:
                yield wait_for_seconds(5.0)
                coroutine.stop()
                yield
                log.append("went on")
            finally:
                log.append("closed")

        coroutine = Coroutine(script())
        coroutine.on_complete(lambda _c: log.append("told"))
        coroutine.update(0.1)
        assert coroutine.finish()
        assert log == ["closed", "told"] and coroutine.result is None

    def test_a_finished_sequence_leaves_the_manager(self):
        manager = CoroutineManager()
        heard = []

        def script():
            yield wait_for_seconds(5.0)

        coroutine = manager.start_coroutine(script())
        coroutine.on_complete(heard.append)
        assert coroutine.finish() and coroutine.finish()
        manager.update(0.1)
        assert heard == [coroutine]
        assert manager.active_count == 0
