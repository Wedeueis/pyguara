"""Tween system for animating values over time."""

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any

from pyguara.animation.easing import EasingType, ease
from pyguara.animation.interpolation import decompose, interpolate, is_scalar


class TweenState(Enum):
    """State of a tween animation."""

    IDLE = auto()
    PLAYING = auto()
    PAUSED = auto()
    COMPLETE = auto()


@dataclass(eq=False)
class Tween:
    """Animates a value from start to end over a duration.

    Supports different easing functions, delays, loops, and callbacks.

    The endpoints may be two numbers, two ``Vector2``, two ``Color``, or two
    equal-length tuples/lists of numbers. ``current_value`` comes back as
    the type that went in: a ``Vector2`` endpoint yields a ``Vector2``, a
    ``Color`` endpoint a ``Color`` with its channels rounded and clamped.

    Two ``Tween`` instances are equal only if they are the same object.

    Example:
        >>> # Animate position from (0, 0) to (100, 50) over 1 second
        >>> tween = Tween(
        ...     start_value=(0.0, 0.0),
        ...     end_value=(100.0, 50.0),
        ...     duration=1.0,
        ...     easing=EasingType.EASE_OUT_QUAD
        ... )
        >>> tween.start()
        >>> # In update loop:
        >>> tween.update(dt)
        >>> position = tween.current_value
    """

    start_value: Any
    end_value: Any
    duration: float
    easing: EasingType = EasingType.LINEAR
    delay: float = 0.0
    loops: int = 0  # 0 = no loop, -1 = infinite, N = loop N times
    yoyo: bool = False  # If True, alternate between start/end on loops
    on_update: Callable[[Any], None] | None = None
    on_complete: Callable[[], None] | None = None

    # Runtime state (not part of init)
    state: TweenState = field(default=TweenState.IDLE, init=False)
    elapsed: float = field(default=0.0, init=False)
    current_loop: int = field(default=0, init=False)
    is_reverse: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        """Validate configuration.

        Raises:
            ValueError: If the duration is not positive, or the start and end
                values are not both numbers or both sequences of one length.
        """
        if self.duration <= 0:
            raise ValueError("Duration must be positive")

        # Validated here rather than on the first `update()`: a tween is
        # usually built a long way from where it is ticked, and a shape
        # error reported at tick time names a frame, not a call site.
        raw_start = decompose(self.start_value)
        raw_end = decompose(self.end_value)

        if is_scalar(raw_start) != is_scalar(raw_end):
            raise ValueError(
                "start_value and end_value must both be numbers or both be sequences"
            )
        if (
            isinstance(raw_start, tuple)
            and isinstance(raw_end, tuple)
            and len(raw_start) != len(raw_end)
        ):
            raise ValueError(
                "start_value and end_value sequences must have the same length"
            )

    def start(self) -> None:
        """Start or restart the tween."""
        self.state = TweenState.PLAYING
        self.elapsed = 0.0
        self.current_loop = 0
        self.is_reverse = False

    def pause(self) -> None:
        """Pause the tween."""
        if self.state == TweenState.PLAYING:
            self.state = TweenState.PAUSED

    def resume(self) -> None:
        """Resume a paused tween."""
        if self.state == TweenState.PAUSED:
            self.state = TweenState.PLAYING

    def stop(self) -> None:
        """Stop and reset the tween."""
        self.state = TweenState.IDLE
        self.elapsed = 0.0
        self.current_loop = 0
        self.is_reverse = False

    def update(self, dt: float) -> bool:
        """Update the tween.

        Args:
            dt: Delta time in seconds

        Returns:
            Whether there is more to come: False once complete, and True for
            a tween that is paused or not started.
        """
        if self._advance(dt):
            self._settle()
        return self.state != TweenState.COMPLETE

    def _advance(self, dt: float) -> bool:
        """Move `current_value` on, telling nobody yet.

        Apart from `_settle()` so that `TweenSystem` can write the value to
        its property first, for the callbacks to find there and to change.

        Returns:
            Whether there is a new value.
        """
        if self.state != TweenState.PLAYING:
            return False

        self.elapsed += dt

        # Handle delay
        if self.elapsed < self.delay:
            return False

        # Calculate progress
        time_in_tween = self.elapsed - self.delay
        progress = min(time_in_tween / self.duration, 1.0)

        # Apply easing
        eased = ease(progress, self.easing)

        # Calculate current value
        if self.is_reverse:
            # Interpolate from end to start
            self._interpolate(1.0 - eased)
        else:
            # Interpolate from start to end
            self._interpolate(eased)
        return True

    def _settle(self) -> None:
        """Run the callbacks for the value `_advance()` came to, and loop or end."""
        reached = self.elapsed - self.delay >= self.duration
        if self.on_update:
            self.on_update(self.current_value)
        # The callback may have stopped the tween, or started it again. One
        # it paused at its very end is still at its end.
        if reached and self.elapsed - self.delay >= self.duration:
            self._handle_completion()

    def _interpolate(self, t: float) -> None:
        """Interpolate between start and end values.

        The result carries `start_value`'s type: see
        `pyguara.animation.interpolation`. `__post_init__` has already
        guaranteed the two shapes match.

        Args:
            t: Eased progress, which an elastic or back easing may push
                outside 0..1 on purpose.
        """
        self.current_value = interpolate(self.start_value, self.end_value, t)

    def _handle_completion(self) -> None:
        """Handle tween completion and looping."""
        # Check if we should loop
        if self.loops == -1 or self.current_loop < self.loops:
            self.current_loop += 1

            if self.yoyo:
                # Reverse direction
                self.is_reverse = not self.is_reverse
            else:
                # Reset to start
                self.is_reverse = False

            # Reset elapsed time (keep any overshoot)
            overshoot = self.elapsed - (self.delay + self.duration)
            self.elapsed = self.delay + overshoot

        else:
            # Complete
            self.state = TweenState.COMPLETE
            if self.on_complete:
                self.on_complete()

    @property
    def current_value(self) -> Any:
        """The current interpolated value, typed like `start_value`."""
        if not hasattr(self, "_current_value"):
            self._current_value = self.start_value
        return self._current_value

    @current_value.setter
    def current_value(self, value: Any) -> None:
        """Set the current interpolated value.

        Args:
            value: The new value.
        """
        self._current_value = value

    @property
    def progress(self) -> float:
        """Get normalized progress [0, 1]."""
        if self.state == TweenState.IDLE:
            return 0.0
        if self.state == TweenState.COMPLETE:
            return 1.0

        if self.elapsed < self.delay:
            return 0.0

        return min((self.elapsed - self.delay) / self.duration, 1.0)

    @property
    def is_complete(self) -> bool:
        """Check if tween is complete."""
        return self.state == TweenState.COMPLETE

    @property
    def is_playing(self) -> bool:
        """Check if tween is playing."""
        return self.state == TweenState.PLAYING


class TweenManager:
    """Manages multiple tweens.

    Automatically updates all active tweens and removes completed ones.

    Example:
        >>> manager = TweenManager()
        >>> tween = Tween(start_value=0.0, end_value=100.0, duration=1.0)
        >>> manager.add(tween)
        >>> tween.start()
        >>>
        >>> # In game loop:
        >>> manager.update(dt)
    """

    def __init__(self) -> None:
        """Initialize tween manager."""
        self._tweens: list[Tween] = []

    def add(self, tween: Tween) -> Tween:
        """Add a tween to the manager.

        Args:
            tween: Tween to manage

        Returns:
            The tween (for chaining)
        """
        self._tweens.append(tween)
        return tween

    def remove(self, tween: Tween) -> bool:
        """Remove a tween from the manager.

        Args:
            tween: Tween to remove

        Returns:
            True if tween was removed, False if not found
        """
        # The tween itself: two that are equal are still two.
        for index, held in enumerate(self._tweens):
            if held is tween:
                del self._tweens[index]
                return True
        return False

    def update(self, dt: float) -> None:
        """Update all active tweens.

        Args:
            dt: Delta time in seconds
        """
        # Update all tweens
        for tween in self._tweens[:]:  # Copy list to allow removal during iteration
            if not tween.update(dt):
                # Complete, unless its callback has removed it already.
                self.remove(tween)

    def clear(self) -> None:
        """Remove all tweens."""
        self._tweens.clear()

    def pause_all(self) -> None:
        """Pause all playing tweens."""
        for tween in self._tweens:
            tween.pause()

    def resume_all(self) -> None:
        """Resume all paused tweens."""
        for tween in self._tweens:
            tween.resume()

    def stop_all(self) -> None:
        """Stop all tweens."""
        for tween in self._tweens:
            tween.stop()
        self.clear()

    @property
    def tween_count(self) -> int:
        """Get number of active tweens."""
        return len(self._tweens)

    @property
    def active_tweens(self) -> list[Tween]:
        """Get list of all active tweens."""
        return self._tweens.copy()
