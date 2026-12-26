"""Factory and registry for engine loggers."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from pyguara.log.logger import EngineLogger, build_handlers
from pyguara.log.types import LogLevel

if TYPE_CHECKING:
    from pyguara.events.dispatcher import EventDispatcher

# Distinguishes "leave the dispatcher alone" from "detach the dispatcher",
# which a plain None default cannot express.
_UNCHANGED: Final[Any] = object()


_LARGEST_LOG = 2_000_000


def _start_file(path: Path | None) -> str:
    """Set a large log aside, so logs take a bounded amount of disk.

    Returns:
        Why the file cannot be written, or an empty string.
    """
    if path is None:
        return ""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > _LARGEST_LOG:
            path.replace(path.with_name(path.name + ".1"))
        with open(path, "a", encoding="utf-8"):
            pass
    except OSError as error:
        return f"Not logging to a file: {error}"
    return ""


class LogManager:
    """Creates and configures `EngineLogger` instances from shared settings.

    Settings apply to every logger the manager has handed out, including ones
    created before `configure()` was called. The loggers share one handler of
    each kind, so the log file is open once.

    Note:
        Loggers wrap `logging.getLogger(name)`, which is process-global, so two
        managers using the same name share one underlying logger. Each removes
        only the handlers it installed, but level and propagation are shared,
        last writer winning. Prefer the single `default_log_manager`.
    """

    def __init__(self, event_dispatcher: EventDispatcher | None = None) -> None:
        """Initialise a manager with default settings.

        Args:
            event_dispatcher: If given, every logger also dispatches records as
                `OnLogEvent`.
        """
        self._loggers: dict[str, EngineLogger] = {}
        self._event_dispatcher = event_dispatcher
        self._level = LogLevel.INFO
        self._log_file: Path | None = None
        self._console = True
        self._propagate = True
        # Made when first needed. An empty list after `shutdown()`: silent
        # until configured again.
        self._handlers: list[logging.Handler] | None = None
        self._lock = threading.RLock()

    def configure(
        self,
        level: LogLevel = LogLevel.INFO,
        log_file: str | Path | None = None,
        console: bool = True,
        dispatcher: EventDispatcher | None = _UNCHANGED,
        propagate: bool = True,
    ) -> None:
        """Apply settings to this manager and every logger it has created.

        Args:
            level: Minimum level to emit.
            log_file: Write records here. None disables file logging.
            console: Write records to stdout.
            dispatcher: Dispatch records as `OnLogEvent`. Omit to keep the
                current dispatcher; pass None explicitly to detach it.
            propagate: Let records reach ancestor loggers, including root.
                Leave enabled so an application's logging configuration can
                capture engine output; disable it if that configuration also
                prints, to avoid every record appearing twice.
        """
        with self._lock:
            self._level = level
            self._log_file = Path(log_file) if log_file else None
            problem = _start_file(self._log_file)
            self._console = console
            self._propagate = propagate
            if dispatcher is not _UNCHANGED:
                self._event_dispatcher = dispatcher

            before = self._handlers or []
            self._handlers = self._build_handlers()
            # Hand the new handlers to every already-constructed logger, not merely
            # setLevel(): most leaf modules build theirs eagerly at import time
            # via get_logger(), long before this runs, so file and event output
            # configured afterwards would otherwise never reach them.
            for logger in self._loggers.values():
                logger.reconfigure(
                    level=self._level,
                    event_dispatcher=self._event_dispatcher,
                    log_file=self._log_file,
                    console_output=self._console,
                    propagate=self._propagate,
                    handlers=self._handlers,
                )
            for handler in before:
                handler.close()
        if problem:
            self.get_logger(__name__).warning(problem)

    def get_logger(self, name: str) -> EngineLogger:
        """Return the logger for a name, creating it on first request.

        Args:
            name: Logger name, conventionally the module's `__name__`.

        Returns:
            The logger, configured with this manager's current settings.
        """
        with self._lock:
            logger = self._loggers.get(name)
            if logger is None:
                if self._handlers is None:
                    self._handlers = self._build_handlers()
                logger = EngineLogger(
                    name=name,
                    level=self._level,
                    event_dispatcher=self._event_dispatcher,
                    log_file=self._log_file,
                    console_output=self._console,
                    propagate=self._propagate,
                    handlers=self._handlers,
                )
                self._loggers[name] = logger
            return logger

    def _build_handlers(self) -> list[logging.Handler]:
        return build_handlers(self._event_dispatcher, self._log_file, self._console)

    def shutdown(self) -> None:
        """Close the handlers, and detach them from every logger.

        The loggers stay known, so those that modules hold work again after
        another `configure()`.

        Detaching matters as much as closing: a closed `FileHandler` that is
        still attached silently reopens its file on the next record, so closing
        alone leaves logging running.
        """
        with self._lock:
            for logger in self._loggers.values():
                logger.detach_handlers()
            for handler in self._handlers or []:
                handler.close()
            self._handlers = []


# Shared default instance backing the module-level `get_logger()` accessor, so
# genuinely non-DI leaf modules and DI-constructed classes (via constructor
# injection of this same instance) never drift into two independent registries.
default_log_manager = LogManager()


def get_logger(name: str) -> EngineLogger:
    """Return a logger from the shared default manager.

    Args:
        name: Logger name, conventionally the module's `__name__`.

    Returns:
        The logger for that name.
    """
    return default_log_manager.get_logger(name)
