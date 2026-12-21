"""Log handlers that move output I/O to a background thread."""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Iterable

STOP_TIMEOUT_S = 5.0
DEFAULT_MAX_QUEUED = 10_000


class DeferredHandler(logging.Handler):
    """Handler that passes each record to another handler on the writer thread."""

    def __init__(self, target: logging.Handler, writer: LogWriter) -> None:
        super().__init__(target.level)
        self.target = target
        self.writer = writer

    def emit(self, record: logging.LogRecord) -> None:
        """Queue the record for the target handler."""
        self.writer.put(self.target, record)


class LogWriter:
    """Writer thread that delivers deferred log records in queue order."""

    def __init__(
        self,
        loggers: Iterable[logging.Logger],
        *,
        max_queued: int = DEFAULT_MAX_QUEUED,
    ) -> None:
        if max_queued < 1:
            raise ValueError("max_queued must be >= 1")
        self.max_queued = max_queued
        self.dropped = 0
        self._lock = threading.Lock()
        self._not_empty = threading.Condition(self._lock)
        self._records: deque[tuple[logging.Handler, logging.LogRecord]] = deque()
        self._stopping = False
        self._pending_dropped = 0
        self._thread = threading.Thread(target=self._drain, name="log-writer", daemon=True)
        self._loggers = list(loggers)
        self._thread.start()
        for logger in self._loggers:
            logger.handlers = [DeferredHandler(handler, self) for handler in logger.handlers]

    def put(self, handler: logging.Handler, record: logging.LogRecord) -> None:
        """Queue a record for a handler without blocking when full."""
        with self._not_empty:
            if len(self._records) >= self.max_queued:
                self.dropped += 1
                self._pending_dropped += 1
                return
            self._records.append((handler, record))
            self._not_empty.notify()

    def stop(self) -> None:
        """Restore the original handlers and ask the writer to drain queued records."""
        for logger in self._loggers:
            logger.handlers = [
                handler.target if isinstance(handler, DeferredHandler) else handler
                for handler in logger.handlers
            ]
        with self._not_empty:
            self._stopping = True
            self._not_empty.notify_all()
        if self._thread.is_alive():
            self._thread.join(STOP_TIMEOUT_S)

    def _emit_dropped_warning(self, handler: logging.Handler, count: int) -> None:
        warning = logging.LogRecord(
            name=__name__,
            level=logging.WARNING,
            pathname=__file__,
            lineno=0,
            msg="log writer dropped %d record(s) while queue was full",
            args=(count,),
            exc_info=None,
        )
        handler.handle(warning)

    def _drain(self) -> None:
        last_handler: logging.Handler | None = None
        while True:
            with self._not_empty:
                while not self._records and not self._stopping:
                    self._not_empty.wait()
                if not self._records:
                    if self._pending_dropped and last_handler is not None:
                        count = self._pending_dropped
                        self._pending_dropped = 0
                        break_after = True
                    else:
                        return
                else:
                    break_after = False
                    handler, record = self._records.popleft()
                    last_handler = handler
                    pending = 0
                    if self._pending_dropped:
                        pending = self._pending_dropped
                        self._pending_dropped = 0
            if break_after:
                self._emit_dropped_warning(last_handler, count)
                return
            handler.handle(record)
            if pending:
                self._emit_dropped_warning(handler, pending)


def defer_handlers(
    loggers: Iterable[logging.Logger],
    *,
    max_queued: int = DEFAULT_MAX_QUEUED,
) -> LogWriter:
    """Write the records of every handler of the loggers from one thread, until `stop`."""
    return LogWriter(loggers, max_queued=max_queued)
