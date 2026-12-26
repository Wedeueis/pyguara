"""Saving during play, without stalling a frame.

`PersistenceManager.save_data` serializes and fsyncs on the calling
thread. `QuickSaver` does that work on a worker thread and writes only
the newest value for a key, so a burst of events costs one write. The
storage underneath writes atomically, so a crash loses at most the
last `min_interval` and never corrupts a save.

Example:
    saver = QuickSaver(persistence, min_interval=1.0)
    saver.request("character", character.to_save_data())   # each event
    saver.flush()                                          # end of a run
    saver.close()                                          # at shutdown
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, replace
from typing import Any

from pyguara.log import get_logger
from pyguara.persistence.manager import PersistenceManager
from pyguara.persistence.types import SerializationFormat

logger = get_logger(__name__)

_FIRST_RETRY_SECONDS = 0.1
_LONGEST_RETRY_SECONDS = 30.0


@dataclass(frozen=True, slots=True)
class _Pending:
    """A value waiting to be written.

    Attributes:
        round: The last flush this key was attempted in, or not owed to.
    """

    data: Any
    save_version: int | None
    fmt: SerializationFormat
    round: int


class QuickSaver:
    """Writes saves on a worker thread, newest value wins.

    Hand over a value you will not mutate. It is serialized later, on
    another thread, so a live object changed in the meantime would be
    saved half-updated.

    A write that fails keeps its value and is tried again, waiting longer
    after each failure in a row.

    Attributes:
        writes: How many saves have reached storage.
        failures: How many writes failed.
    """

    def __init__(self, persistence: PersistenceManager, min_interval: float = 1.0):
        """Start the worker.

        Args:
            persistence: Where saves go.
            min_interval: Fewest seconds between writes of one key, or 0 for as
                often as they are asked for. A crash can lose this much progress,
                so it is the trade against disk work.

        Raises:
            ValueError: If `min_interval` is negative or not finite.
        """
        if not math.isfinite(min_interval) or min_interval < 0:
            raise ValueError(
                f"min_interval must be zero or more seconds, got {min_interval}"
            )
        self.writes = 0
        self.failures = 0
        self._persistence = persistence
        self._min_interval = min_interval
        self._pending: dict[str, _Pending] = {}
        self._last_write: dict[str, float] = {}
        self._failed_in_a_row: dict[str, int] = {}
        self._writing: _Pending | None = None
        self._closed = False
        # Whether the worker has ended, and will attempt nothing more.
        self._stopped = False
        # Each flush starts a round, and is owed one attempt at every value
        # that was waiting. A round number, unlike a flag, is not cleared by
        # another thread's flush ending first.
        self._round = 0
        self._condition = threading.Condition()
        self._thread = threading.Thread(
            target=self._run, name="pyguara-quick-save", daemon=True
        )
        self._thread.start()

    def request(
        self,
        key: str,
        data: Any,
        save_version: int | None = None,
        fmt: SerializationFormat = SerializationFormat.JSON,
    ) -> None:
        """Ask for `data` to be saved. Returns at once, whatever the disk is doing.

        Args:
            key: The save's key.
            data: A value this caller will not mutate afterwards.
            save_version: The schema version. Defaults to the current one.
            fmt: Serialization format.

        Raises:
            RuntimeError: If the saver has been closed.
        """
        with self._condition:
            if self._closed:
                raise RuntimeError("This QuickSaver has been closed")
            replaced = self._pending.get(key)
            round_ = self._round if replaced is None else replaced.round
            self._pending[key] = _Pending(data, save_version, fmt, round_)
            self._condition.notify_all()

    def flush(self, timeout: float | None = None) -> bool:
        """Block until everything requested so far is written, ignoring the interval.

        For the end of a run, or anywhere a stall is acceptable. Each value is
        attempted once: one that fails stays requested, and is retried later.

        Args:
            timeout: Seconds to wait, or None to wait as long as it takes.

        Returns:
            True if everything was written, False on a timeout or a failed write.
            Once closed, it says so at once, of what was asked for before.
        """
        with self._condition:
            if self._stopped:
                return not self._pending
            self._round += 1
            this_round = self._round
            self._condition.notify_all()
            finished = self._condition.wait_for(
                lambda: self._settled(this_round), timeout
            )
            return finished and not self._failed_in_a_row

    def close(self, timeout: float | None = None) -> bool:
        """Write everything outstanding and stop the worker. Safe to call twice.

        Args:
            timeout: Seconds to wait, or None to wait as long as it takes.

        Returns:
            True if everything was written. A value whose last attempt fails
            here is lost.
        """
        with self._condition:
            if not self._closed:
                self._closed = True
                self._round += 1
            self._condition.notify_all()
        self._thread.join(timeout)
        with self._condition:
            return not self._thread.is_alive() and not self._pending

    def _settled(self, round_: int) -> bool:
        """Whether every value owed to a flush has been attempted."""
        writing = self._writing
        if writing is not None and writing.round < round_:
            return False
        return all(pending.round >= round_ for pending in self._pending.values())

    def _next_due(self, now: float) -> tuple[str | None, float | None]:
        """Pick a key that may be written now, or say how long until one may."""
        for key, pending in self._pending.items():
            if pending.round < self._round:
                return key, None
        soonest = None
        for key in self._pending:
            due = self._last_write.get(key, -math.inf) + self._delay(key)
            if due <= now:
                return key, None
            soonest = due if soonest is None else min(soonest, due)
        return None, None if soonest is None else soonest - now

    def _delay(self, key: str) -> float:
        """Return the fewest seconds between this key's last attempt and its next."""
        failed = self._failed_in_a_row.get(key, 0)
        if not failed:
            return self._min_interval
        # Capped before the power is taken: 2.0 ** 1024 overflows.
        backoff = _FIRST_RETRY_SECONDS * 2.0 ** min(failed - 1, 16)
        return max(self._min_interval, min(backoff, _LONGEST_RETRY_SECONDS))

    def _run(self) -> None:
        while True:
            with self._condition:
                while True:
                    key, wait = self._next_due(time.monotonic())
                    if self._closed and self._settled(self._round):
                        self._stopped = True
                        return
                    if key is not None:
                        break
                    self._condition.wait(wait)
                pending = self._pending.pop(key)
                self._writing = pending
                attempted_in = self._round
            saved = self._write(key, pending)
            with self._condition:
                self._writing = None
                self._last_write[key] = time.monotonic()
                if saved:
                    self.writes += 1
                    self._failed_in_a_row.pop(key, None)
                else:
                    self.failures += 1
                    self._failed_in_a_row[key] = self._failed_in_a_row.get(key, 0) + 1
                    # Unless a newer value has arrived, this one is still the
                    # save the caller asked for.
                    self._pending.setdefault(key, replace(pending, round=attempted_in))
                self._condition.notify_all()

    def _write(self, key: str, pending: _Pending) -> bool:
        try:
            return self._persistence.save_data(
                key, pending.data, save_version=pending.save_version, fmt=pending.fmt
            )
        except Exception:  # noqa: BLE001 - a save failing must not end the worker
            logger.error("Quick save of '%s' failed", key, exc_info=True)
            return False
