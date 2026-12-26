"""Asset hot-reload: watch loaded assets on disk and re-import them live.

Bridges :class:`~pyguara.dev.file_watcher.PollingFileWatcher` to
:meth:`ResourceManager.reload`. A file change is detected on the watcher's
polling thread, queued, and applied on the thread that calls :meth:`drain`
-- the game loop -- because ``ResourceManager`` is not safe to mutate from
under a running frame.

Development-only. Off by default; ``Application.enable_asset_hot_reload()``
turns it on and ``SandboxApplication`` calls that automatically.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterable
from pathlib import Path

from pyguara.dev.file_watcher import PollingFileWatcher
from pyguara.log import get_logger
from pyguara.resources.exceptions import ResourceError
from pyguara.resources.manager import ResourceManager

logger = get_logger(__name__)

# Seconds between reconciliations of the watch set with the resource cache.
_REFRESH_INTERVAL = 1.0

# How long a file that cannot be read is tried again for. An editor saving it
# may hold it, or have it gone, for a moment.
_RETRY_SECONDS = 2.0


class AssetReloadWatcher:
    """Watches every loaded asset's file and reloads it when it changes.

    The watch set follows the ``ResourceManager`` cache: :meth:`drain`
    periodically reconciles it, so assets loaded after :meth:`start` are
    picked up and evicted ones are dropped.

    Callers that already hold the *previous* resource instance keep that
    stale object -- ``reload()`` swaps the cache entry, it does not mutate
    the old one. Re-``load()`` after a reload to pick up the new instance.

    Example:
        watcher = AssetReloadWatcher(resource_manager)
        watcher.start()
        # each frame, on the main thread:
        reloaded = watcher.drain()
        ...
        watcher.stop()
    """

    def __init__(
        self, resource_manager: ResourceManager, poll_interval: float = 0.5
    ) -> None:
        """Initialize the watcher.

        Args:
            resource_manager: The manager whose cached resources to watch.
            poll_interval: Seconds between file-modification polls.
        """
        self._rm = resource_manager
        self._watcher = PollingFileWatcher(poll_interval=poll_interval)
        self._lock = threading.Lock()
        # Absolute file path -> the cache keys read from it.
        self._watched: dict[str, list[str]] = {}
        # Every `.meta` a watched asset has or could have.
        self._sidecars: set[str] = set()
        # Cache keys with a detected change, awaiting drain() on the main thread.
        self._pending: list[str] = []
        # Cache key -> when to stop trying to read its file.
        self._give_up_at: dict[str, float] = {}
        self._last_refresh = 0.0

    @property
    def is_running(self) -> bool:
        """Whether the underlying file watcher thread is running."""
        return self._watcher.is_running

    @property
    def pending_count(self) -> int:
        """Number of changed assets queued for the next :meth:`drain`."""
        with self._lock:
            return len(self._pending)

    def start(self) -> None:
        """Reconcile the watch set and start polling."""
        self.refresh()
        self._watcher.start()
        logger.info("Asset hot-reload watching %d file(s)", len(self._watched))

    def stop(self) -> None:
        """Stop polling and drop any queued reloads. Idempotent."""
        self._watcher.stop()
        with self._lock:
            self._pending.clear()
        self._give_up_at.clear()

    def refresh(self) -> None:
        """Reconcile the watch set with the current ``ResourceManager`` cache.

        An asset's file is watched, and its `.meta` sidecar once there is one;
        entries for resources no longer cached are dropped. Called automatically from :meth:`start`
        and throttled inside :meth:`drain`; safe to call directly.
        """
        current: dict[str, list[str]] = {}
        sidecars: set[str] = set()
        for key, _ in self._rm.iter_cached():
            for position, source in enumerate(self._rm.source_files(key)):
                path = str(Path(source).resolve())
                if position:
                    sidecars.add(path)
                if os.path.isfile(path):
                    current.setdefault(path, []).append(key)

        with self._lock:
            previous = self._watched
            self._watched = current
            # A sidecar that has appeared or gone since the last look changes
            # the import settings as much as an edit does.
            appeared = (current.keys() - previous.keys()) & sidecars & self._sidecars
            gone = (previous.keys() & self._sidecars) - current.keys()
            for path in appeared:
                self._queue_keys(current[path])
            for path in gone & sidecars:
                self._queue_keys(previous[path])
            self._sidecars = sidecars

        for abspath in previous.keys() - current.keys():
            self._watcher.unwatch(abspath)
        for abspath in current.keys() - previous.keys():
            self._watcher.watch(abspath, self._on_file_changed)
        self._last_refresh = time.monotonic()

    def drain(self) -> list[str]:
        """Apply queued reloads. Call once per frame, on the main thread.

        A file that cannot be read, as one still being saved may not be, is
        tried again on the next calls before it is reported as failed.

        Returns:
            The cache keys reloaded this call, each followed by the
            dependents its reload rebuilt.
        """
        if time.monotonic() - self._last_refresh >= _REFRESH_INTERVAL:
            self.refresh()

        with self._lock:
            pending = self._pending
            self._pending = []

        reloaded: list[str] = []
        for key in dict.fromkeys(pending):  # de-dup, preserve order
            if key in reloaded:
                continue
            dependents = self._rm.dependents_of(key)
            now = time.monotonic()
            give_up_at = self._give_up_at.pop(key, now + _RETRY_SECONDS)
            try:
                self._rm.reload(key)
            except KeyError:
                # Unloaded between the change and now -- nothing to reload.
                continue
            except (OSError, ValueError, TypeError, ResourceError) as exc:
                if _is_unreadable(exc) and now < give_up_at:
                    self._give_up_at[key] = give_up_at
                    with self._lock:
                        self._queue_keys([key])
                    continue
                logger.error("Asset hot-reload failed for %s: %s", key, exc)
                continue
            logger.info("Hot-reloaded asset: %s", key)
            reloaded.append(key)
            reloaded.extend(d for d in dependents if d not in reloaded)
        return reloaded

    def _on_file_changed(self, abspath: str) -> None:
        """Watcher-thread callback: queue the asset's keys for the next drain."""
        with self._lock:
            self._queue_keys(self._watched.get(abspath, ()))

    def _queue_keys(self, keys: Iterable[str]) -> None:
        """Queue cache keys for the next drain, once each. Takes no lock."""
        self._pending.extend(key for key in keys if key not in self._pending)


def _is_unreadable(error: BaseException | None) -> bool:
    """Whether a load failed because the operating system refused the file."""
    while error is not None:
        if isinstance(error, OSError):
            return True
        error = error.__cause__
    return False
