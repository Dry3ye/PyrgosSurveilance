"""Time sources.  Live elapsed time uses the monotonic clock; UTC is for records."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Protocol


class Clock(Protocol):
    def monotonic(self) -> float: ...

    def utcnow(self) -> datetime: ...


class SystemClock:
    """Real clock."""

    def monotonic(self) -> float:
        return time.monotonic()

    def utcnow(self) -> datetime:
        return datetime.now(timezone.utc)


class ManualClock:
    """Clock advanced by hand.  For deterministic tests."""

    def __init__(self, start: float = 1000.0, utc: datetime | None = None) -> None:
        self._mono = start
        self._utc = utc or datetime(2026, 11, 14, 9, 0, 0, tzinfo=timezone.utc)

    def monotonic(self) -> float:
        return self._mono

    def utcnow(self) -> datetime:
        return self._utc + timedelta(seconds=self._mono - 1000.0)

    def advance(self, seconds: float) -> None:
        self._mono += seconds
