"""JSON Lines journal of a process run."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..contracts import JOURNAL, writer_contract
from ..provenance import stamp_line

log = logging.getLogger(__name__)
DEFAULT_MAX_QUEUED = 10_000


def rotated_path(path: Path) -> Path:
    """Path of the rotated journal file."""
    return path.with_name(path.name + ".1")


def journal_files(path: Path) -> list[Path]:
    """Existing journal files, oldest first."""
    return [file for file in (rotated_path(path), path) if file.exists()]


def _trim(path: Path, size: int) -> None:
    with path.open("r+b") as source, path.open("r+b") as target:
        source.seek(-size, os.SEEK_END)
        source.readline()
        while block := source.read(1024 * 1024):
            target.write(block)
        target.truncate()


@dataclass
class RunJournal:
    """Background-written journal file with the journal schema and run ID on each row."""

    path: Path
    _fh: Any = None
    started: float = field(default_factory=time.time)
    run: str = ""
    extra: dict[str, Any] | None = None
    max_bytes: int | None = None
    max_queued: int = DEFAULT_MAX_QUEUED
    dropped: int = 0
    _size: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _not_empty: threading.Condition = field(init=False)
    _rows: deque[str] = field(default_factory=deque)
    _flushes: list[threading.Event] = field(default_factory=list)
    _stopping: bool = False
    _pending_dropped: int = 0
    _writer: threading.Thread | None = None

    def __post_init__(self) -> None:
        if self.max_queued < 1:
            raise ValueError("max_queued must be >= 1")
        self._not_empty = threading.Condition(self._lock)
        self.run = self.run or f"{int(self.started)}-{uuid.uuid4().hex[:8]}"

    def open(self) -> None:
        """Open the journal for appending and write the metadata row, closing it first if open."""
        self.close()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for file in journal_files(self.path):
            if self.max_bytes is not None and not self._fits(file.stat().st_size, ""):
                log.warning("journal file %s exceeds its limit; keeping its newest rows", file)
                _trim(file, self.max_bytes // 2)
        with self._not_empty:
            self._stopping = False
        self._start_file()
        self._writer = threading.Thread(target=self._drain, name="journal-writer", daemon=True)
        self._writer.start()

    def write(self, row: dict[str, Any]) -> None:
        """Queue one row for the open journal without blocking when full."""
        if self._fh is not None:
            spec = writer_contract(JOURNAL, row)
            line = {"schema": spec.schema, "schema_version": spec.current, "run": self.run, **row}
            encoded = json.dumps(line) + "\n"
            with self._not_empty:
                if len(self._rows) >= self.max_queued:
                    self.dropped += 1
                    self._pending_dropped += 1
                    return
                self._rows.append(encoded)
                self._not_empty.notify()

    def flush(self) -> None:
        """Wait until the file holds every row queued so far."""
        if self._writer is not None and self._writer.is_alive():
            written = threading.Event()
            with self._not_empty:
                self._flushes.append(written)
                self._not_empty.notify()
            written.wait()

    def close(self) -> None:
        """Write the queued rows and close the journal file."""
        if self._writer is not None:
            with self._not_empty:
                self._stopping = True
                self._not_empty.notify_all()
            self._writer.join()
            self._writer = None
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def _start_file(self, line: str = "") -> None:
        stamp = stamp_line(self.extra, contract=JOURNAL)
        if self.path.exists() and not self._fits(self.path.stat().st_size, stamp + line):
            self.path.replace(rotated_path(self.path))
        self._fh = self.path.open("a", buffering=1)
        self._size = self.path.stat().st_size
        self._put(stamp)

    def _fits(self, size: int, text: str) -> bool:
        return self.max_bytes is None or size + len(text) <= self.max_bytes // 2

    def _put(self, line: str) -> None:
        self._fh.write(line)
        self._size += len(line)

    def _rotate_for(self, line: str) -> None:
        if self._fh.closed or not self._fits(self._size, line):
            self._fh.close()
            self._start_file(line)

    def _drain(self) -> None:
        failed = False
        while True:
            with self._not_empty:
                while not self._rows and not self._flushes and not self._stopping:
                    self._not_empty.wait()
                if self._rows:
                    item = self._rows.popleft()
                    flushes: list[threading.Event] = []
                    pending = self._pending_dropped
                    self._pending_dropped = 0
                    stopping = False
                elif self._flushes:
                    item = None
                    flushes = list(self._flushes)
                    self._flushes.clear()
                    pending = self._pending_dropped
                    self._pending_dropped = 0
                    stopping = False
                else:
                    item = None
                    flushes = []
                    pending = self._pending_dropped
                    self._pending_dropped = 0
                    stopping = True
            if item is not None:
                try:
                    self._rotate_for(item)
                    self._put(item)
                    failed = False
                except OSError as error:
                    if not failed:
                        log.warning("journal write to %s failed: %s", self.path, error)
                    failed = True
            if pending and not failed:
                log.warning(
                    "journal writer to %s dropped %d row(s) while queue was full",
                    self.path,
                    pending,
                )
            elif pending and failed:
                with self._not_empty:
                    self._pending_dropped += pending
            for event in flushes:
                event.set()
            if stopping:
                return
