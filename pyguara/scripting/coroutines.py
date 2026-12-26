"""Coroutine-based scripting system.

Allows writing sequential game logic that can be paused and resumed,
similar to Unity's coroutines.

Example:
    >>> def my_sequence():
    ...     print("Start")
    ...     yield wait_for_seconds(1.0)
    ...     print("After 1 second")
    ...     yield wait_for_seconds(2.0)
    ...     print("After 3 seconds total")
    >>>
    >>> manager = CoroutineManager()
    >>> manager.start_coroutine(my_sequence())
    >>> # In game loop:
    >>> manager.update(dt)
"""

from __future__ import annotations

import math
from collections.abc import Callable, Generator
from typing import Any

from pyguara.errors import ErrorHandlingStrategy
from pyguara.log import get_logger

logger = get_logger(__name__)

_FINISH_STEP = 1e9
"""The seconds each step of `Coroutine.finish` is told have passed."""


class WaitInstruction:
    """Base class for yield instructions."""

    def begin(self, fixed_steps: FixedStepTicker) -> None:  # noqa: B027
        """Start waiting. Called when the sequence yields the instruction.

        One that is yielded again waits again, so a subclass that counts
        should start its count here.

        Args:
            fixed_steps: The fixed steps of the manager running the sequence.
        """

    def is_complete(self, dt: float) -> bool:
        """Check if wait condition is satisfied.

        Args:
            dt: Delta time since last frame

        Returns:
            True if waiting is done
        """
        return True


class FixedStepTicker:
    """A count of fixed-timestep steps, so a sequence can wait on one.

    The coroutine manager is ticked from the variable-rate update, so a
    sequence has no inherent notion of the fixed step. This is the shared
    counter that bridges them: `CoroutineManager.notify_fixed_update()`
    advances the manager's own, and `WaitForFixedUpdate` watches it.

    A counter rather than a flag, so two instructions created in the same
    frame both see the next step rather than racing to consume one signal.
    """

    __slots__ = ("count",)

    def __init__(self) -> None:
        """Start at zero."""
        self.count = 0

    def advance(self) -> None:
        """Record one fixed step."""
        self.count += 1


class WaitForFrames(WaitInstruction):
    """Wait a fixed number of update ticks.

    For "skip a frame, so that what I just spawned has been laid out".

    Counts the ticks on which the instruction is *examined*, so
    `WaitForFrames(1)` resumes on the next update rather than the current
    one.
    """

    def __init__(self, frames: int) -> None:
        """Initialize the wait.

        Args:
            frames: How many updates to wait. Zero or negative completes on
                the first check, which is what "wait no frames" should mean
                rather than an error.
        """
        self.frames = frames
        self._remaining = frames

    def begin(self, fixed_steps: FixedStepTicker) -> None:
        """Count from the whole number of frames."""
        self._remaining = self.frames

    def is_complete(self, dt: float) -> bool:
        """Count down one update.

        Args:
            dt: The seconds passed. Only what `Coroutine.finish` gives
                matters: in that time every frame has come.

        Returns:
            True once the requested number of updates has passed.
        """
        self._remaining -= 1
        return self._remaining <= 0 or dt >= _FINISH_STEP


class WaitForFixedUpdate(WaitInstruction):
    """Wait until the next fixed-timestep step.

    What a sequence needs to line up with physics, since the coroutine
    manager runs on the variable-rate update.

    `Application` tells the manager of each fixed step. In a bare harness
    that never calls `CoroutineManager.notify_fixed_update()`, this never
    completes: the step it waits for is not happening.
    """

    def __init__(self, ticker: FixedStepTicker | None = None) -> None:
        """Initialize the wait.

        Args:
            ticker: The counter to watch. Defaults to that of the manager
                running the sequence.
        """
        self._given = ticker
        self._ticker = ticker or FixedStepTicker()
        self._start = self._ticker.count

    def begin(self, fixed_steps: FixedStepTicker) -> None:
        """Wait for the step after this moment."""
        self._ticker = self._given or fixed_steps
        self._start = self._ticker.count

    def is_complete(self, dt: float) -> bool:
        """Whether a fixed step has elapsed since this instruction began.

        Args:
            dt: The seconds passed. Only what `Coroutine.finish` gives
                matters: in that time a step has come.

        Returns:
            True once the ticker has advanced.
        """
        return self._ticker.count > self._start or dt >= _FINISH_STEP


class WaitForSeconds(WaitInstruction):
    """Wait for a specified duration.

    Example:
        >>> yield WaitForSeconds(2.5)  # Wait 2.5 seconds
    """

    def __init__(self, duration: float):
        """Initialize wait instruction.

        Args:
            duration: Time to wait in seconds. Infinity waits until the
                sequence is stopped.

        Raises:
            ValueError: If it is not a number, which no time ever reaches.
        """
        if math.isnan(duration):
            raise ValueError("cannot wait for NaN seconds")
        self.duration = duration
        self._elapsed = 0.0

    def begin(self, fixed_steps: FixedStepTicker) -> None:
        """Count from no time at all."""
        self._elapsed = 0.0

    def is_complete(self, dt: float) -> bool:
        """Check if duration has elapsed."""
        self._elapsed += dt
        return self._elapsed >= self.duration


class WaitUntil(WaitInstruction):
    """Wait until a condition becomes true.

    Example:
        >>> yield WaitUntil(lambda: player.health < 50)
    """

    def __init__(self, condition: Callable[[], bool]):
        """Initialize wait instruction.

        Args:
            condition: Callable that returns True when done waiting
        """
        self.condition = condition

    def is_complete(self, dt: float) -> bool:
        """Check if condition is true."""
        return self.condition()


class WaitWhile(WaitInstruction):
    """Wait while a condition remains true.

    Example:
        >>> yield WaitWhile(lambda: enemy.is_alive)
    """

    def __init__(self, condition: Callable[[], bool]):
        """Initialize wait instruction.

        Args:
            condition: Callable that returns True to keep waiting
        """
        self.condition = condition

    def is_complete(self, dt: float) -> bool:
        """Check if condition is false."""
        return not self.condition()


class Coroutine:
    """Wrapper for a coroutine generator.

    Manages the execution state of a generator-based coroutine. A bare
    `yield` in it returns the seconds the next update brings, so that a
    sequence can move something as it goes: `elapsed += yield`.
    """

    def __init__(
        self,
        generator: Generator[Any, Any, Any],
        owner: Any = None,
        fixed_ticker: FixedStepTicker | None = None,
    ):
        """Initialize coroutine.

        Args:
            generator: Generator function to execute
            owner: Arbitrary tag identifying what this sequence belongs to
                -- an entity id, a scene, a system. `CoroutineManager.stop_by`
                takes the same value. Compared by equality, so anything
                hashable or comparable works.
            fixed_ticker: What `WaitForFixedUpdate` watches in it. A manager
                passes its own, and a nested sequence takes its parent's.
        """
        self._generator = generator
        self._fixed_ticker = fixed_ticker
        self._current_instruction: WaitInstruction | None = None
        # How many times the body has been resumed.
        self._resumed = 0
        self._is_complete = False
        # Whether the body is paused at a bare `yield`, which returns the time.
        self._awaits_time = False
        # Whether the generator is closed and the subscribers told, which a
        # sequence that stops itself must wait for.
        self._is_settled = False
        self._nested_coroutine: Coroutine | None = None
        self.owner = owner
        self._result: Any = None
        self._on_complete: list[Callable[[Coroutine], None]] = []

    @property
    def done(self) -> bool:
        """Whether this sequence has finished, by completion or by `stop()`."""
        return self._is_complete

    @property
    def result(self) -> Any:
        """What the generator returned, once it has finished.

        None until `done`, and None for a sequence that was stopped before it
        finished.
        """
        return self._result

    def on_complete(self, callback: Callable[[Coroutine], None]) -> None:
        """Register a callback for when this sequence finishes.

        Called once, with this coroutine, whether it ran to completion or
        was stopped -- a caller waiting on a sequence needs to hear about
        either. By then the sequence's own cleanup has run. Read `result` to
        tell the two apart.

        Args:
            callback: Called with this coroutine when it finishes.
        """
        if self._is_settled:
            # Already finished; a late subscriber still gets told rather
            # than waiting for an event that cannot come.
            callback(self)
            return
        self._on_complete.append(callback)

    def _finish(self, result: Any) -> None:
        """Mark a sequence that ran to its end finished, and tell everyone.

        Args:
            result: The generator's return value, if it returned one.

        Raises:
            Exception: The first a subscriber raised, once all were told.
        """
        self._is_complete = True
        self._is_settled = True
        self._result = result
        errors = self._notify()
        for extra in errors[1:]:
            logger.exception(extra, "Coroutine on_complete callback raised")
        if errors:
            raise errors[0]

    def _notify(self) -> list[Exception]:
        """Call each subscriber once, and return what they raised."""
        errors: list[Exception] = []
        callbacks, self._on_complete = self._on_complete, []
        for callback in callbacks:
            try:
                callback(self)
            except Exception as error:  # noqa: BLE001 - the others still hear
                errors.append(error)
        return errors

    def update(self, dt: float) -> bool:
        """Update the coroutine.

        Args:
            dt: Delta time since last frame

        Returns:
            True if coroutine is still running, False if complete
        """
        if self._is_complete:
            return False

        # Update nested coroutine if active
        if self._nested_coroutine:
            if self._run_nested(self._nested_coroutine, dt):
                return True
            # Nested coroutine finished, continue parent in same update

        # Check current wait instruction
        if self._current_instruction:
            if not self._current_instruction.is_complete(dt):
                return True
            # Wait is done, clear it and continue
            self._current_instruction = None
            # Don't return yet - continue executing

        # Resume generator (may execute multiple times in one frame)
        while not self._stopped():
            self._resumed += 1
            try:
                if self._awaits_time:
                    self._awaits_time = False
                    yielded = self._generator.send(dt)
                else:
                    yielded = next(self._generator)
            except StopIteration as stop:
                if self._stopped():
                    break  # stopped itself, then returned
                # `.value` is the generator's `return`: the sequence's
                # result.
                self._finish(stop.value)
                return False

            if self._stopped():
                break  # stopped itself, then yielded
            # Handle what was yielded
            if isinstance(yielded, WaitInstruction):
                yielded.begin(self.fixed_ticker)
                self._current_instruction = yielded
                return True
            if isinstance(yielded, Generator):
                yielded = Coroutine(yielded)
            if not isinstance(yielded, Coroutine):
                # None or other values: pause until next frame. An iterator
                # that is not a generator has no `send`.
                self._awaits_time = isinstance(self._generator, Generator)
                return True
            # Started at once. If it finishes at once too, go on.
            if self._run_nested(yielded, dt):
                return True

        self._settle()
        return False

    @property
    def fixed_ticker(self) -> FixedStepTicker:
        """The fixed steps this sequence can wait for."""
        if self._fixed_ticker is None:
            self._fixed_ticker = FixedStepTicker()
        return self._fixed_ticker

    def _stopped(self) -> bool:
        """Whether `stop()` was called, maybe by the body that is running."""
        return self._is_complete

    def _run_nested(self, nested: Coroutine, dt: float) -> bool:
        """Update a sequence this one waits for; True while it is running."""
        if nested._fixed_ticker is None:
            nested._fixed_ticker = self.fixed_ticker
        self._nested_coroutine = nested
        if nested.update(dt):
            # Unless it stopped the sequence that is waiting for it.
            return not self._stopped()
        self._nested_coroutine = None
        return False

    def finish(self, max_steps: int = 10_000) -> bool:
        """Run the rest of the sequence now, as when a player skips a scene.

        Unlike `stop`, everything it would still do is done. Waits for time
        or frames are over at once, and a bare `yield` returns a very long
        time. A wait for a condition is passed only if the condition holds,
        so a sequence that needs one that does not stays where it is, still
        running.

        Args:
            max_steps: How many updates to try before giving up, for a wait
                of the game's own that is not over at once.

        Returns:
            True if it finished, False if it is still waiting for something.
        """
        before: tuple[Coroutine, int] | None = None
        for _ in range(max_steps):
            if not self.update(_FINISH_STEP):
                return True
            innermost = self
            while innermost._nested_coroutine is not None:
                innermost = innermost._nested_coroutine
            now = (innermost, innermost._resumed)
            # Asked again, one of these would only say the same.
            if now == before and isinstance(
                innermost._current_instruction, WaitUntil | WaitWhile | WaitForSeconds
            ):
                return False
            before = now
        return self._is_complete

    def stop(self) -> None:
        """Stop the coroutine immediately.

        Closes the generator, so any ``finally`` block or context manager
        open inside the sequence, and in the ones it waits for, runs now.
        Then the `on_complete` subscribers are told. A sequence that stops
        itself does both as soon as its body gives way.

        Idempotent, and never raises: an error in the cleanup or in a
        subscriber is logged, and the rest still happens.
        """
        # `result` stays None, which is how a caller tells "stopped" from
        # "returned".
        self._is_complete = True
        if not getattr(self._generator, "gi_running", False):
            self._settle()

    def _settle(self) -> None:
        """Close a stopped sequence, innermost first, and tell subscribers."""
        if self._is_settled:
            return
        self._is_settled = True
        self._current_instruction = None
        if self._nested_coroutine:
            self._nested_coroutine.stop()
            self._nested_coroutine = None
        closer = getattr(self._generator, "close", None)
        if closer is not None:
            try:
                closer()
            except Exception as exc:  # noqa: BLE001 - the script's own cleanup
                # Or it yielded again rather than closing.
                logger.exception(exc, "Coroutine raised while being stopped")
        for error in self._notify():
            logger.exception(error, "Coroutine on_complete callback raised")

    @property
    def is_complete(self) -> bool:
        """Check if coroutine has finished."""
        return self._is_complete


class CoroutineManager:
    """Manages multiple coroutines.

    Handles starting, updating, and stopping coroutines.

    A scripted sequence that raises is contained: it is stopped and reported
    according to ``error_strategy``, and the other coroutines still run this
    frame. Coroutines may safely start or stop coroutines (including
    themselves) from inside their own body during ``update()``.

    Example:
        >>> manager = CoroutineManager()
        >>> coro = manager.start_coroutine(my_sequence())
        >>> # In game loop:
        >>> manager.update(dt)
    """

    def __init__(
        self,
        error_strategy: ErrorHandlingStrategy = ErrorHandlingStrategy.RAISE,
    ) -> None:
        """Initialize coroutine manager.

        Args:
            error_strategy: What to do when a coroutine body raises. ``RAISE``
                (the default, matching ``EventDispatcher`` and ``DIContainer``)
                logs the traceback and re-raises after stopping the offender;
                ``LOG`` logs and carries on; ``IGNORE`` drops it silently.
        """
        # In the order they were started. A dict, so that one is dropped
        # without searching for it.
        self._coroutines: dict[Coroutine, None] = {}
        self._error_strategy = error_strategy
        self._fixed_ticker = FixedStepTicker()

    def start_coroutine(
        self,
        generator: Generator[Any, Any, Any],
        owner: Any = None,
    ) -> Coroutine:
        """Start a new coroutine.

        Args:
            generator: Generator function to run as coroutine
            owner: Tag identifying what this sequence belongs to -- an
                entity id, a scene, a system. `stop_by(owner)` then stops
                the whole group, which is what a despawning enemy or an
                exiting scene needs. Untagged coroutines are never caught
                by `stop_by`.

        Returns:
            Coroutine object that can be used to stop it
        """
        coroutine = Coroutine(generator, owner=owner, fixed_ticker=self._fixed_ticker)
        self._coroutines[coroutine] = None
        return coroutine

    def stop_by(self, owner: Any) -> int:
        """Stop every coroutine tagged with `owner`.

        `owner=None` stops nothing: that is the untagged default. Use
        `stop_all()` to stop everything.

        Args:
            owner: The tag to match, by equality.

        Returns:
            How many coroutines were stopped.
        """
        if owner is None:
            return 0

        matched = [c for c in self._coroutines if c.owner == owner]
        for coroutine in matched:
            self.stop_coroutine(coroutine)
        return len(matched)

    def notify_fixed_update(self) -> None:
        """Record that a fixed-timestep step has elapsed.

        Called from the engine's fixed update. The coroutine manager is
        ticked from the *variable*-rate update, so this is how a sequence
        that yields `WaitForFixedUpdate` hears of a step.
        """
        self._fixed_ticker.advance()

    @property
    def fixed_ticker(self) -> FixedStepTicker:
        """The ticker `WaitForFixedUpdate` instructions should watch."""
        return self._fixed_ticker

    def stop_coroutine(self, coroutine: Coroutine) -> bool:
        """Stop a specific coroutine.

        Args:
            coroutine: Coroutine to stop

        Returns:
            True if coroutine was found and stopped
        """
        if coroutine not in self._coroutines:
            return False
        # Dropped first: its cleanup may start or stop others.
        del self._coroutines[coroutine]
        coroutine.stop()
        return True

    def stop_all(self) -> None:
        """Stop all active coroutines."""
        for coroutine in list(self._coroutines):
            self.stop_coroutine(coroutine)

    def update(self, dt: float) -> None:
        """Update all active coroutines, dropping the ones that finish.

        Iterates a snapshot taken at frame start, so a coroutine that starts
        or stops coroutines from inside its own body does not corrupt the
        pass: a coroutine stopped mid-frame is skipped, and one started
        mid-frame is carried forward untouched (it first runs next frame).

        Args:
            dt: Delta time since last frame
        """
        for coro in list(self._coroutines):
            if coro.done:
                # Stopped earlier in this pass, or by its own handle.
                self._coroutines.pop(coro, None)
                continue
            try:
                still_running = coro.update(dt)
            except Exception:  # noqa: BLE001 - user script; strategy decides
                coro.stop()
                self._coroutines.pop(coro, None)
                if self._reraise_coroutine_error(coro):
                    raise
                continue
            if not still_running:
                self._coroutines.pop(coro, None)

    def _reraise_coroutine_error(self, coroutine: Coroutine) -> bool:
        """Report a coroutine that raised; return True if it must propagate.

        Args:
            coroutine: The coroutine whose body raised (already stopped).

        Returns:
            True when ``error_strategy`` is ``RAISE`` and the caller should
            re-raise the active exception, False when it was handled here.
        """
        if self._error_strategy is ErrorHandlingStrategy.IGNORE:
            return False
        logger.error(
            "Coroutine raised and was stopped",
            exc_info=True,
            active_coroutines=len(self._coroutines),
        )
        return self._error_strategy is ErrorHandlingStrategy.RAISE

    @property
    def active_count(self) -> int:
        """Get number of active coroutines."""
        return len(self._coroutines)

    @property
    def active_coroutines(self) -> list[Coroutine]:
        """Get list of active coroutines (copy)."""
        return list(self._coroutines)


# Convenience functions


def wait_for_seconds(duration: float) -> WaitForSeconds:
    """Create a WaitForSeconds instruction.

    Args:
        duration: Time to wait in seconds

    Returns:
        WaitForSeconds instruction

    Example:
        >>> yield wait_for_seconds(2.0)
    """
    return WaitForSeconds(duration)


def wait_for_frames(frames: int) -> WaitForFrames:
    """Wait a number of update ticks.

    Args:
        frames: How many updates to wait.

    Returns:
        The instruction to yield.
    """
    return WaitForFrames(frames)


def wait_for_fixed_update(
    ticker: FixedStepTicker | None = None,
) -> WaitForFixedUpdate:
    """Wait until the next fixed-timestep step.

    Args:
        ticker: The counter to watch; defaults to that of the manager running
            the sequence.

    Returns:
        The instruction to yield.
    """
    return WaitForFixedUpdate(ticker)


def wait_until(condition: Callable[[], bool]) -> WaitUntil:
    """Create a WaitUntil instruction.

    Args:
        condition: Callable that returns True when done waiting

    Returns:
        WaitUntil instruction

    Example:
        >>> yield wait_until(lambda: player.position.x > 100)
    """
    return WaitUntil(condition)


def wait_while(condition: Callable[[], bool]) -> WaitWhile:
    """Create a WaitWhile instruction.

    Args:
        condition: Callable that returns True to keep waiting

    Returns:
        WaitWhile instruction

    Example:
        >>> yield wait_while(lambda: enemy.is_alive)
    """
    return WaitWhile(condition)
