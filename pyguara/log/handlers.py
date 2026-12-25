"""Logging handlers that bridge into the engine's event system."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from pyguara.log.events import OnExceptionEvent, OnLogEvent
from pyguara.log.types import LogCategory, LogLevel

if TYPE_CHECKING:
    from pyguara.events.dispatcher import EventDispatcher

# Attributes every LogRecord carries, so `emit` can tell caller-supplied extras
# apart from stdlib ones. Computed once from a throwaway record rather than
# hand-listed (which would drift) -- and once at import, not per record.
_STANDARD_RECORD_KEYS: frozenset[str] = frozenset(
    logging.LogRecord("", 0, "", 0, "", (), None).__dict__
)


_TAKEN_BY = "_pyguara_taken_by"


class OnceMixin(logging.Handler):
    """Takes each record once, for a handler that several loggers share.

    A record climbs from `pyguara.scene` to `pyguara`, and would be written at
    each of them that has the handler.
    """

    def handle(self, record: logging.LogRecord) -> bool:
        """Emit a record, unless this handler has had it already."""
        taken: set[int] = record.__dict__.setdefault(_TAKEN_BY, set())
        if id(self) in taken:
            return False
        taken.add(id(self))
        return bool(super().handle(record))


class EventIntegratedHandler(OnceMixin, logging.Handler):
    """Republishes log records as `OnLogEvent` on the engine's dispatcher.

    Queued, so that a record of any thread is heard on the main one, at the
    next `process_queue()`. A record made while a log event is being heard is
    not republished: a console that logs what it draws would never stop.
    """

    def __init__(self, event_dispatcher: EventDispatcher) -> None:
        """Initialise the handler.

        Args:
            event_dispatcher: Where records are queued.
        """
        super().__init__()
        self._dispatcher = event_dispatcher

    def emit(self, record: logging.LogRecord) -> None:
        """Convert a record to an `OnLogEvent` and queue it, if any listen.

        Structured fields attached via the logger's keyword arguments are
        merged into the event context alongside the record's own location.

        Args:
            record: The record to republish.
        """
        try:
            if not wants(self._dispatcher, OnLogEvent):
                return
            try:
                level = LogLevel(record.levelno)
            except ValueError:
                level = LogLevel.INFO

            context: dict[str, Any] = {
                "logger": record.name,
                "module": record.module,
                "line": record.lineno,
                "thread": record.threadName,
            }
            for key, value in record.__dict__.items():
                if (
                    key not in _STANDARD_RECORD_KEYS
                    and key not in context
                    and key != _TAKEN_BY
                ):
                    context[key] = value

            self._dispatcher.queue_event(
                OnLogEvent(
                    level=level,
                    category=getattr(record, "category", LogCategory.SYSTEM),
                    message=record.getMessage(),
                    context=context,
                    timestamp=record.created,
                )
            )
        except Exception:
            self.handleError(record)


def wants(
    dispatcher: EventDispatcher, event_type: type[OnLogEvent] | type[OnExceptionEvent]
) -> bool:
    """Whether to queue such an event: somebody listens, and is not the cause."""
    return dispatcher.has_subscribers(event_type) and not dispatcher.is_delivering(
        OnLogEvent, OnExceptionEvent
    )
