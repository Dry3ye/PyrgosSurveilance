"""Per-camera ingestion worker.

Each enabled RTSP camera owns:

* a reader thread that connects, reads, and reconnects with capped, jittered backoff;
* a one-slot latest-frame buffer;
* a processing thread that runs detection on a shared, bounded pool and then applies
  the result to tracking and zone state.

Correctness rules:

* Frames and inference results carry an *epoch*.  Any invalidation (feed loss, a
  stalled observation, shutdown) advances the epoch, so queued frames and late
  results from the old session are discarded instead of changing state.
* Ending a session invalidates it: open conditions are persisted as
  ``observation_unavailable`` with the reason, dwell timers are dropped, and the
  next processed frame starts a new tracker with a new session id.  Track IDs are
  never reused across a gap.
* Time is the monotonic receive time of the frame.  UTC is recorded only for display
  and persistence.  No source timestamp is trusted.

The synchronous methods hold the logic and take an injected clock, so they are
tested without threads.  The ``run_*`` loops are thin wrappers around them.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Executor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import numpy as np
from sqlalchemy.orm import Session

from app.ingest.clock import Clock
from app.ingest.frames import Backoff, CapturedFrame, LatestFrameSlot
from app.ingest.reader import FrameReader, ReaderError
from app.models.db import Zone
from app.models.detector import BaseDetector, Detection
from app.models.track import Track
from app.services.camera_config import ResolvedSource
from app.services.frame_processing import ZoneSession, apply_zone_changes
from app.services.routing import SOURCE_LIVE_RTSP
from app.services.rules import ZoneRuleEvaluator
from app.services.tracking import CameraTracker
from app.services.zones import list_zones

logger = logging.getLogger("pyrgos.ingest")

ScopeFactory = Callable[[], AbstractContextManager[Session]]
ReaderFactory = Callable[[ResolvedSource], FrameReader]

STATE_CONNECTING = "connecting"
STATE_ONLINE = "online"
STATE_STALE = "stale"
STATE_OFFLINE = "offline"
STATE_STOPPED = "stopped"

REASON_OBSERVATION_STALE = "observation_stale"  # frames arrive but none are processed
REASON_FEED_STALLED = "feed_stalled"  # no frames arrive from the camera
REASON_INFERENCE_TIMEOUT = "inference_timeout"
REASON_INFERENCE_ERROR = "inference_error"
REASON_SERVICE_STOP = "service_stop"
REASON_READ_TIMEOUT = "read_timeout"


@dataclass(frozen=True)
class WorkerSettings:
    """Timing and capacity settings for one worker, in seconds."""

    max_gap_seconds: float
    offline_seconds: float
    stale_frame_seconds: float
    inference_timeout_seconds: float
    read_timeout_seconds: float
    zone_refresh_seconds: float
    confirmation_seconds: float
    exit_confirmation_seconds: float
    track_confirmation: int
    track_gap_seconds: float
    track_iou_threshold: float


def _default_scope() -> AbstractContextManager[Session]:
    from app.database import get_session

    return get_session()


class CameraWorker:
    """Owns the ingestion state for one camera.  Thread-safe."""

    def __init__(
        self,
        source: ResolvedSource,
        *,
        reader_factory: ReaderFactory,
        detector: BaseDetector,
        executor: Executor,
        clock: Clock,
        settings: WorkerSettings,
        backoff: Backoff,
        scope: ScopeFactory = _default_scope,
    ) -> None:
        self.camera_id = source.camera_id
        self.name = source.name
        self.calibration_version = source.calibration_version
        self._source = source
        self._reader_factory = reader_factory
        self._detector = detector
        self._executor = executor
        self._clock = clock
        self._settings = settings
        self._backoff = backoff
        self._scope = scope

        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._slot = LatestFrameSlot()
        self._threads: list[threading.Thread] = []
        self._started = False

        # Feed connection state.
        self._phase = "idle"  # idle | connecting | streaming | backoff | stopped
        self._epoch = 0
        self._connection_started: float | None = None
        self._last_frame_mono: float | None = None
        self._last_frame_utc: datetime | None = None
        self._stream_size: tuple[int, int] | None = None
        self._seq = 0

        # Processing and session state.
        self._zone_session = ZoneSession(
            self.camera_id,
            ZoneRuleEvaluator(
                self.camera_id,
                [],
                confirmation_seconds=settings.confirmation_seconds,
                exit_confirmation_seconds=settings.exit_confirmation_seconds,
            ),
            max_gap_seconds=settings.max_gap_seconds,
        )
        self._tracker: CameraTracker | None = None
        self._zones: list[Zone] = []
        self._zones_loaded_at: float | None = None
        self._last_processed_mono: float | None = None
        # Last result applied in the *current* feed session.  Health is online only when
        # this is recent, so a result from before a reconnect never counts.
        self._session_processed_mono: float | None = None
        self._last_processed_utc: datetime | None = None
        self._last_issues: list[dict[str, Any]] = []

        # Counters and reason codes.
        self.retry_count = 0
        self.frames_received = 0
        self.frames_dropped = 0  # replaced in the slot, cleared on feed loss, or stale
        self.frames_discarded = 0  # from an old epoch
        self.frames_repeated = 0  # bit-identical to the previous frame; not an observation
        self.frames_processed = 0
        self.inference_errors = 0
        self.inference_timeouts = 0
        # reason_code: why the camera is not healthy now (cleared once processing resumes).
        # last_error_code: the most recent failure, kept for diagnosis.
        self.last_reason: str | None = None
        self.last_error_code: str | None = None
        self.threads_abandoned = 0
        self._latency_ms: deque[float] = deque(maxlen=500)
        self._processed_times: deque[float] = deque(maxlen=500)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
            self._phase = "connecting"
        reader = threading.Thread(
            target=self.run_reader, name=f"reader-{self.camera_id}", daemon=True
        )
        processor = threading.Thread(
            target=self.run_processing, name=f"proc-{self.camera_id}", daemon=True
        )
        self._threads = [reader, processor]
        reader.start()
        processor.start()

    def stop(self, timeout: float) -> bool:
        """Stop the threads, waiting at most ``timeout`` seconds in total.

        An open session is ended with reason ``service_stop`` so its open conditions
        are persisted as interrupted, not left open.  Returns True if all threads
        exited.  A reader blocked inside the decoder cannot be interrupted; it is
        counted as abandoned and exits when its read returns or times out.
        """
        self._stop.set()
        self._slot.close()
        deadline = time.monotonic() + timeout
        clean = True
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
            if thread.is_alive():
                clean = False
                with self._lock:
                    self.threads_abandoned += 1
        with self._lock:
            self._epoch += 1
            self._end_session(REASON_SERVICE_STOP, self._clock.monotonic())
            self._phase = "stopped"
        return clean

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    # ------------------------------------------------------------------
    # Reader side
    # ------------------------------------------------------------------
    def run_reader(self) -> None:
        """Connect, read, and reconnect until stopped."""
        first = True
        while not self._stop.is_set():
            if not first:
                with self._lock:
                    self.retry_count += 1
            first = False
            self._set_phase("connecting")
            reader = self._reader_factory(self._source)
            try:
                reader.open()
            except ReaderError as exc:
                self._connect_failed(reader, exc.code)
                continue
            except Exception:
                self._connect_failed(reader, "connect_failed")
                continue
            self.connection_opened()
            logger.info("camera_connected", extra={"camera_id": self.camera_id})
            code = self._read_until_lost(reader)
            self._safe_close(reader)
            if self._stop.is_set():
                break
            logger.warning(
                "camera_feed_lost", extra={"camera_id": self.camera_id, "reason_code": code}
            )
            self.on_feed_lost(code)
            self._stop.wait(self._backoff.next_delay())
        self._set_phase("stopped")

    def _connect_failed(self, reader: FrameReader, code: str) -> None:
        self._safe_close(reader)
        with self._lock:
            self._set_reason(code)
            self._phase = "backoff"
        self._stop.wait(self._backoff.next_delay())

    def _read_until_lost(self, reader: FrameReader) -> str:
        """Read until the feed fails.  Returns the reason code.

        A frame bit-identical to the previous one is a repeat, not a new observation.
        Real sensor noise makes exact repeats practically absent, and a frozen output
        is stale by definition.  Decoders repeat the last frame during a stall, so
        repeats do not reset the read timeout.
        """
        last_read = self._clock.monotonic()
        previous: np.ndarray[Any, Any] | None = None
        while not self._stop.is_set():
            try:
                image = reader.read()
            except ReaderError as exc:
                return exc.code
            except Exception:  # unexpected decoder failure
                return "read_failed"
            now = self._clock.monotonic()
            if image is None or image.size == 0:
                if now - last_read > self._settings.read_timeout_seconds:
                    return REASON_READ_TIMEOUT
                continue
            if previous is not None and np.array_equal(image, previous):
                with self._lock:
                    self.frames_repeated += 1
                if now - last_read > self._settings.read_timeout_seconds:
                    return REASON_READ_TIMEOUT
                continue
            previous = image
            last_read = now
            self.on_frame(image)
        return "stopped"

    def connection_opened(self) -> None:
        with self._lock:
            self._phase = "streaming"
            self._connection_started = self._clock.monotonic()
            self._session_processed_mono = None
            self._last_frame_mono = None
            self._last_frame_utc = None

    def on_frame(self, image: np.ndarray[Any, Any]) -> CapturedFrame:
        """Record a decoded frame and hand it to the processing thread."""
        now = self._clock.monotonic()
        with self._lock:
            first_in_connection = self._last_frame_mono is None
            self._seq += 1
            self.frames_received += 1
            self._last_frame_mono = now
            self._last_frame_utc = self._clock.utcnow()
            self._stream_size = (int(image.shape[1]), int(image.shape[0]))
            if first_in_connection:
                # A frame proves the feed works, so the backoff starts over.
                self._backoff.reset()
            frame = CapturedFrame(
                image=image,
                seq=self._seq,
                receive_mono=now,
                receive_utc=self._last_frame_utc,
                epoch=self._epoch,
            )
        if self._slot.put(frame):
            with self._lock:
                self.frames_dropped += 1
        return frame

    def on_feed_lost(self, reason: str) -> None:
        """The feed failed.  End the session and advance the epoch."""
        now = self._clock.monotonic()
        with self._lock:
            self._phase = "backoff"
            self._set_reason(reason)
            self._epoch += 1
            self._session_processed_mono = None
            self._end_session(f"feed_{reason}", now)
            self._discard_pending_frame()

    # ------------------------------------------------------------------
    # Processing side
    # ------------------------------------------------------------------
    def run_processing(self) -> None:
        while not self._stop.is_set():
            self.watchdog()
            frame = self._slot.take(timeout=0.05)
            if frame is None:
                continue
            with self._lock:
                stale_epoch = frame.epoch != self._epoch
                if stale_epoch:
                    self.frames_discarded += 1
            if stale_epoch:
                continue
            if self._clock.monotonic() - frame.receive_mono > self._settings.stale_frame_seconds:
                with self._lock:
                    self.frames_dropped += 1
                continue
            detections = self._infer(frame.image)
            if detections is not None:
                self.process_frame(frame, detections)

    def _infer(self, image: np.ndarray[Any, Any]) -> list[Detection] | None:
        """Run detection on the shared pool with a deadline.  None means no result."""
        future = self._executor.submit(self._detector.detect, image)
        started = self._clock.monotonic()
        while not self._stop.is_set():
            try:
                return future.result(timeout=0.05)
            except FutureTimeout:
                now = self._clock.monotonic()
                if now - started > self._settings.inference_timeout_seconds:
                    # A running call cannot be cancelled; its late result is ignored.
                    future.cancel()
                    with self._lock:
                        self.inference_timeouts += 1
                        self._set_reason(REASON_INFERENCE_TIMEOUT)
                    self.watchdog(now)
                    return None
                self.watchdog(now)
            except Exception:
                with self._lock:
                    self.inference_errors += 1
                    self._set_reason(REASON_INFERENCE_ERROR)
                return None
        future.cancel()
        return None

    def process_frame(self, frame: CapturedFrame, detections: list[Detection]) -> bool:
        """Apply one inference result.  Returns False if the result was discarded."""
        with self._lock:
            if frame.epoch != self._epoch:
                self.frames_discarded += 1
                return False
            now = self._clock.monotonic()
            # Inference can take longer than the frame stays fresh.  A result for a frame
            # that aged during inference must not update dwell, clearance, or incidents.
            if now - frame.receive_mono > self._settings.stale_frame_seconds:
                self.frames_dropped += 1
                return False
            new_session, gap_changes = self._zone_session.observe(frame.receive_mono)
            if new_session or self._tracker is None:
                self._tracker = self._new_tracker()
            tracks: list[Track] = self._tracker.update(detections, frame_time=frame.receive_mono)
            zones = self._load_zones(now)
            changes, issues = self._zone_session.evaluate(
                tracks,
                zones,
                frame.receive_mono,
                frame.width,
                frame.height,
                require_reference=True,
                calibration_version=self.calibration_version,
            )
            self._last_issues = issues
            self._persist(gap_changes + changes)
            self._last_processed_mono = now
            self._session_processed_mono = now
            self._last_processed_utc = self._clock.utcnow()
            self.frames_processed += 1
            self._latency_ms.append((now - frame.receive_mono) * 1000.0)
            self._processed_times.append(now)
            self.last_reason = None  # processing works again, so the current reason clears
            return True

    def watchdog(self, now: float | None = None) -> None:
        """End the session if no observation has been *processed* within the maximum gap.

        Covers a stalled inference call or a processing thread that is not keeping up,
        so dwell and clearance never span unobserved time.  The check uses the time the
        last result was applied, not the frame's receive time: a first result that
        waited out a slow model load is current when it lands.  Dwell timing itself
        still uses receive times.
        """
        now = self._clock.monotonic() if now is None else now
        with self._lock:
            last = self._last_processed_mono
            if self._zone_session.last_observation is None or last is None:
                return
            if now - last <= self._settings.max_gap_seconds:
                return
            self._epoch += 1
            self._session_processed_mono = None
            # Distinguish a silent camera from a processing stall in the persisted reason.
            silent = self._last_frame_mono is None or (
                now - self._last_frame_mono > self._settings.stale_frame_seconds
            )
            reason = REASON_FEED_STALLED if silent else REASON_OBSERVATION_STALE
            self._end_session(reason, now)
            self._set_reason(reason)
            self._discard_pending_frame()

    # ------------------------------------------------------------------
    # Internal helpers (caller holds self._lock unless noted)
    # ------------------------------------------------------------------
    def _set_reason(self, code: str) -> None:
        self.last_reason = code
        self.last_error_code = code

    def _end_session(self, reason: str, now: float) -> None:
        changes = self._zone_session.invalidate(reason, now)
        self._tracker = None
        self._persist(changes)

    def _discard_pending_frame(self) -> None:
        self.frames_dropped += self._slot.clear()

    def _new_tracker(self) -> CameraTracker:
        return CameraTracker(
            self.camera_id,
            f"{self.camera_id}-s{self._zone_session.session_number}",
            confirmation=self._settings.track_confirmation,
            gap_seconds=self._settings.track_gap_seconds,
            iou_threshold=self._settings.track_iou_threshold,
        )

    def _load_zones(self, now: float) -> list[Zone]:
        if (
            self._zones_loaded_at is None
            or now - self._zones_loaded_at >= self._settings.zone_refresh_seconds
        ):
            with self._scope() as session:
                self._zones = list_zones(session, camera_id=self.camera_id)
            self._zones_loaded_at = now
        return self._zones

    def _persist(self, changes: list[dict[str, Any]]) -> None:
        if changes:
            with self._scope() as session:
                apply_zone_changes(session, self.camera_id, changes, source=SOURCE_LIVE_RTSP)

    def _set_phase(self, phase: str) -> None:
        with self._lock:
            if not self._stop.is_set():
                self._phase = phase

    @staticmethod
    def _safe_close(reader: FrameReader) -> None:
        try:
            reader.close()
        except Exception:
            logger.debug("reader close failed")

    # ------------------------------------------------------------------
    # Health
    # ------------------------------------------------------------------
    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        """A health view with no stream URL and no free-text errors."""
        now = self._clock.monotonic() if now is None else now
        s = self._settings
        with self._lock:
            state = self._derive_state(now)
            latency = sorted(self._latency_ms)
            p95 = latency[min(len(latency) - 1, int(0.95 * len(latency)))] if latency else None
            return {
                "camera_id": self.camera_id,
                "name": self.name,
                "state": state,
                "reason_code": self.last_reason,
                "last_error_code": self.last_error_code,
                "retry_count": self.retry_count,
                "frames_received": self.frames_received,
                "frames_dropped": self.frames_dropped,
                "frames_discarded": self.frames_discarded,
                "frames_repeated": self.frames_repeated,
                "frames_processed": self.frames_processed,
                "inference_errors": self.inference_errors,
                "inference_timeouts": self.inference_timeouts,
                "last_frame_received_at": _iso(self._last_frame_utc),
                "last_frame_age_seconds": _age(now, self._last_frame_mono),
                "last_processed_at": _iso(self._last_processed_utc),
                "last_processed_age_seconds": _age(now, self._last_processed_mono),
                "processed_fps": self._processed_fps(now),
                "receive_to_processing_p95_ms": None if p95 is None else round(p95, 1),
                "stream_resolution": (
                    None
                    if self._stream_size is None
                    else {"width": self._stream_size[0], "height": self._stream_size[1]}
                ),
                "session_number": self._zone_session.session_number,
                "threads_abandoned": self.threads_abandoned,
                # Geometry is reported apart from capture health: a camera can be
                # online while its zones are not evaluated.
                "geometry": {
                    "calibration_version": self.calibration_version,
                    "zones_not_evaluated": list(self._last_issues),
                },
                "limits": {
                    "max_observation_gap_seconds": s.max_gap_seconds,
                    "stale_frame_seconds": s.stale_frame_seconds,
                    "offline_after_seconds": s.offline_seconds,
                },
            }

    def _derive_state(self, now: float) -> str:
        """Capture health, independent of geometry validation.

        stopped    service stopped the worker
        offline    no frames for ``offline_seconds``, or in backoff after a failure
        stale      frames arrive but are old, or no usable observation within the max gap
        connecting first connection attempt, no frame yet
        online     frames and observations are current
        """
        if self._stop.is_set() or self._phase == "stopped":
            return STATE_STOPPED
        if self._phase == "backoff":
            return STATE_OFFLINE
        if self._last_frame_mono is None:
            return STATE_OFFLINE if self.retry_count > 0 else STATE_CONNECTING
        frame_age = now - self._last_frame_mono
        if frame_age > self._settings.offline_seconds:
            return STATE_OFFLINE
        if frame_age > self._settings.stale_frame_seconds:
            return STATE_STALE
        since = self._session_processed_mono
        if since is None:
            # Frames arrive but this session has no result yet.  It is not online.
            # Before any result it is connecting; after one, the session was lost.
            return STATE_STALE if self._last_processed_mono is not None else STATE_CONNECTING
        if now - since > self._settings.max_gap_seconds:
            return STATE_STALE
        return STATE_ONLINE

    def _processed_fps(self, now: float) -> float | None:
        recent = [t for t in self._processed_times if now - t <= 10.0]
        if len(recent) < 2:
            return None
        return round((len(recent) - 1) / max(1e-6, now - recent[0]), 2)


def _age(now: float, then: float | None) -> float | None:
    return None if then is None else round(now - then, 3)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()
