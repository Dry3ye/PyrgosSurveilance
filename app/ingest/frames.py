"""Frame hand-off and reconnect backoff."""

from __future__ import annotations

import random
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np


@dataclass(frozen=True)
class CapturedFrame:
    """One decoded frame with its receive times.  ``epoch`` ties it to a feed connection."""

    image: np.ndarray[Any, Any]
    seq: int
    receive_mono: float
    receive_utc: datetime
    epoch: int

    @property
    def width(self) -> int:
        return int(self.image.shape[1])

    @property
    def height(self) -> int:
        return int(self.image.shape[0])


class LatestFrameSlot:
    """One-slot buffer.  A new frame replaces an unprocessed one, so memory stays bounded."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._frame: CapturedFrame | None = None
        self._closed = False
        self.overwritten = 0

    def put(self, frame: CapturedFrame) -> bool:
        """Store ``frame``.  Returns True if an unprocessed frame was replaced."""
        with self._cond:
            replaced = self._frame is not None
            if replaced:
                self.overwritten += 1
            self._frame = frame
            self._cond.notify()
            return replaced

    def take(self, timeout: float) -> CapturedFrame | None:
        with self._cond:
            if self._frame is None and not self._closed:
                self._cond.wait(timeout)
            frame, self._frame = self._frame, None
            return frame

    def clear(self) -> int:
        with self._cond:
            dropped = 1 if self._frame is not None else 0
            self._frame = None
            return dropped

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()


class Backoff:
    """Capped exponential backoff with symmetric jitter."""

    def __init__(
        self,
        initial: float,
        maximum: float,
        jitter: float,
        rng: random.Random | None = None,
    ) -> None:
        if initial <= 0 or maximum < initial or not 0 <= jitter <= 1:
            raise ValueError("invalid backoff parameters")  # noqa: TRY003
        self.initial = initial
        self.maximum = maximum
        self.jitter = jitter
        self._rng = rng or random.Random()  # noqa: S311 — jitter, not security
        self._attempt = 0

    def reset(self) -> None:
        self._attempt = 0

    def base_delay(self, attempt: int) -> float:
        return float(min(self.maximum, self.initial * (2 ** min(attempt, 30))))

    def next_delay(self) -> float:
        """Return the delay before the next attempt and advance the attempt count."""
        base: float = self.base_delay(self._attempt)
        self._attempt += 1
        spread = base * self.jitter
        delay: float = base + self._rng.uniform(-spread, spread)
        return min(self.maximum, max(0.0, delay))
