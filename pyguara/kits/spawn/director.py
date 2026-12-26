"""`SpawnDirector`: a schedule- and pacing-gated queue of waves.

A `SpawnEntry.factory` is an opaque zero-argument callable that does
the spawning. This module only decides when it may happen.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class SpawnEntry:
    """One thing a `Wave` can release.

    Attributes:
        factory: Called with no arguments to actually spawn this entry.
            The game closes over whatever context it needs (position,
            enemy type, level) when constructing this -- opaque here.
    """

    factory: Callable[[], None]


@dataclass
class Wave:
    """A batch of `SpawnEntry`s, released one at a time as pacing allows.

    Attributes:
        entries: Spawned in order, front to back.
        interval: Minimum seconds between releasing one entry and
            attempting the next. 0 imposes no pacing delay -- the whole
            wave releases in one tick unless the alive cap stops it.
        delay_before: Seconds to wait, once this wave becomes the active
            one, before its first entry can release.
    """

    entries: list[SpawnEntry]
    interval: float = 0.5
    delay_before: float = 0.0


@dataclass(order=True)
class _ScheduledWave:
    """A wave waiting for the director's clock to reach `time`.

    Attributes:
        time: Seconds from the director's first update.
        sequence: Tie-break, so two waves scheduled at the same time
            queue in the order they were scheduled rather than by
            comparing the waves themselves.
        wave: Queued when the clock passes `time`.
    """

    time: float
    sequence: int
    wave: Wave = field(compare=False)


class SpawnDirector:
    """Releases queued waves' entries as the schedule, pacing and cap allow.

    Three independent gates:

    - Schedule: `schedule_at()` holds a wave until the director's clock
      reaches a point in the run; `queue_wave()` queues one immediately,
      behind whatever is already waiting.
    - Pacing: a wave's `interval` caps how fast its entries release.
    - Alive cap: nothing releases while `alive_count()` is at `alive_cap`.

    The clock is the director's own accumulated `dt`.
    """

    def __init__(
        self,
        *,
        alive_cap: int | None = None,
        alive_count: Callable[[], int] | None = None,
    ) -> None:
        """Create a director with no waves queued yet.

        Args:
            alive_cap: Stop releasing while this many are already out.
                None for no cap.
            alive_count: Called with no arguments for the current live
                count. Pull-based rather than the game reporting each
                spawn and despawn: the game already knows the number, and
                a missed despawn report would wedge the director.

        Raises:
            ValueError: If exactly one of `alive_cap` and `alive_count`
                is given. A cap with nothing to count never binds, and a
                count with no cap is never read -- either way the caller
                means something that is not happening.
        """
        if (alive_cap is None) != (alive_count is None):
            raise ValueError(
                "alive_cap and alive_count go together: a cap with nothing to "
                "count never binds, and a count with no cap is never read. "
                f"Got alive_cap={alive_cap!r}, alive_count={alive_count!r}."
            )

        self.alive_cap = alive_cap
        self.alive_count = alive_count

        self._elapsed = 0.0
        self._scheduled: list[_ScheduledWave] = []
        self._schedule_sequence = 0
        # Each with the time it joined the queue, which is the earliest it
        # can start.
        self._waves: deque[tuple[float, Wave]] = deque()
        self._active_wave: Wave | None = None
        self._active_entries: deque[SpawnEntry] = deque()
        # Seconds until the next entry may release: the wave's delay before
        # its first, and its interval after each.
        self._wait = 0.0

    @property
    def elapsed(self) -> float:
        """Seconds of `update()` this director has seen."""
        return self._elapsed

    @property
    def is_idle(self) -> bool:
        """Whether nothing is releasing, queued, or still scheduled."""
        return self._active_wave is None and not self._waves and not self._scheduled

    def queue_wave(self, wave: Wave) -> None:
        """Add `wave` to the back of the queue.

        Args:
            wave: Released only once every wave ahead of it has fully
                released its own entries.
        """
        self._waves.append((self._elapsed, wave))

    def schedule_at(self, time: float, wave: Wave) -> None:
        """Queue `wave` when the director's clock passes `time`.

        This is the "at this point in the run, this much" shape: a horde
        that thickens, a boss at four minutes. A wave whose time has
        already passed queues on the next `update()`.

        Args:
            time: Seconds from the director's first update.
            wave: Queued -- behind anything already waiting -- when the
                clock reaches `time`.
        """
        self._scheduled.append(_ScheduledWave(time, self._schedule_sequence, wave))
        self._schedule_sequence += 1
        self._scheduled.sort()

    def update(self, dt: float) -> None:
        """Advance the clock and release as many entries as the gates allow.

        A long step releases what the same time in short steps would have:
        what one wait leaves of `dt` goes to the next. Time spent held at the
        alive cap is not saved up.

        Args:
            dt: Seconds since the last call.
        """
        self._elapsed += dt
        self._queue_due_waves()

        left = dt
        while True:
            if self._active_wave is None:
                if not self._waves:
                    return
                joined, self._active_wave = self._waves.popleft()
                left = min(left, self._elapsed - joined)
                self._active_entries = deque(self._active_wave.entries)
                self._wait = self._active_wave.delay_before

            if self._wait > left:
                self._wait -= left
                return
            left -= self._wait
            self._wait = 0.0

            if not self._active_entries:
                self._active_wave = None
            elif self._at_capacity():
                return  # Wait for something already out to die.
            else:
                self._active_entries.popleft().factory()
                self._wait = self._active_wave.interval

    def _queue_due_waves(self) -> None:
        """Move every scheduled wave whose time has come onto the queue."""
        while self._scheduled and self._scheduled[0].time <= self._elapsed:
            due = self._scheduled.pop(0)
            self._waves.append((due.time, due.wave))

    def _at_capacity(self) -> bool:
        """Whether the alive cap is holding releases back right now."""
        if self.alive_cap is None or self.alive_count is None:
            return False
        return self.alive_count() >= self.alive_cap
