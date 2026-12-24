"""Local numeric log of analysis windows, for reviewing an event that raised no alert.

One JSON line per window with some motion: the window features and every detector's
score, in a file per UTC day. Numbers only (no pictures), kept on the device, never
uploaded or queued for the cloud. Bounded: the oldest days are deleted once the folder
exceeds its size limit, and writing pauses if a single day alone exceeds it.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import IO

from vigil_edge.pipeline import WindowRecord

log = logging.getLogger(__name__)

_CHECK_EVERY = 500  # lines between size checks


class WindowLog:
    def __init__(
        self,
        directory: Path,
        max_bytes: int,
        min_activity: float,
        rule_version: str,
    ) -> None:
        self.directory = directory
        self.max_bytes = max_bytes
        self.min_activity = min_activity
        self.rule_version = rule_version
        self._fh: IO[str] | None = None
        self._day = ""
        self._session = ""
        self._since_check = 0
        self._paused = False
        self.written = 0
        directory.mkdir(parents=True, exist_ok=True)

    def write(self, record: WindowRecord, started: datetime) -> None:
        """``started``: UTC time of stream offset 0 for this capture session."""
        w = record.features
        if w.activity < self.min_activity:
            return
        at = started + timedelta(seconds=w.t_end)
        day = at.strftime("%Y-%m-%d")
        if day != self._day:
            self._open(day)
        if self._paused or self._fh is None:
            return
        session = started.isoformat(timespec="seconds")
        if session != self._session:
            self._session = session
            head = {"kind": "session", "started": session, "rules": self.rule_version}
            self._fh.write(json.dumps(head) + "\n")
        line = {
            "utc": at.isoformat(timespec="milliseconds"),
            "state": record.state.value,
            **{k: round(v, 5) for k, v in w.as_dict().items()},
            "detectors": {
                r.detector: {
                    "score": r.score,
                    "active": r.active,
                    "strong": r.strong,
                    "suppressed": list(r.suppressed_by),
                }
                for r in record.results
            },
        }
        self._fh.write(json.dumps(line, separators=(",", ":")) + "\n")
        self.written += 1
        self._since_check += 1
        if self._since_check >= _CHECK_EVERY:
            self._fh.flush()
            self._enforce_limit()

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None
        self._day = ""

    # ------------------------------------------------------------------ internals

    def _path(self, day: str) -> Path:
        return self.directory / f"windows-{day}.jsonl"

    def _open(self, day: str) -> None:
        if self._fh is not None:
            self._fh.close()
        self._day, self._session, self._paused = day, "", False
        self._fh = self._path(day).open("a", encoding="utf-8")
        self._enforce_limit()

    def _enforce_limit(self) -> None:
        self._since_check = 0
        files = sorted(self.directory.glob("windows-*.jsonl"))
        sizes = {p: p.stat().st_size for p in files}
        total = sum(sizes.values())
        current = self._path(self._day)
        for p in files:
            if total <= self.max_bytes:
                break
            if p == current:
                continue
            p.unlink(missing_ok=True)
            total -= sizes[p]
        if total > self.max_bytes and not self._paused:
            self._paused = True
            log.warning("window log is full for %s; paused until the next day", self._day)


def open_window_log(
    enabled: bool,
    directory: Path,
    max_mb: int,
    min_activity: float,
    rule_version: str,
    warn: Callable[[str], None] = log.warning,
) -> WindowLog | None:
    """A window log, or None when disabled or the folder cannot be used."""
    if not enabled:
        return None
    try:
        return WindowLog(directory, max_mb * 1024 * 1024, min_activity, rule_version)
    except OSError as exc:  # the log is a convenience: never stop monitoring for it
        warn(f"window log disabled: {exc}")
        return None
