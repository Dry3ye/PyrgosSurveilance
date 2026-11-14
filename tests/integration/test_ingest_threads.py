"""Threaded ingestion tests with a scripted reader and real timing.

Assertions use counters and states.  Waits are polled with deadlines well above the
expected time, so the tests do not depend on exact scheduling.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np
import pytest
from app.ingest.clock import SystemClock
from app.ingest.frames import Backoff
from app.ingest.reader import ReaderError
from app.ingest.worker import (
    STATE_OFFLINE,
    STATE_ONLINE,
    STATE_STOPPED,
    CameraWorker,
    WorkerSettings,
)
from app.services.camera_config import ResolvedSource

SETTINGS = WorkerSettings(
    max_gap_seconds=0.5,
    offline_seconds=0.6,
    stale_frame_seconds=0.3,
    inference_timeout_seconds=2.0,
    read_timeout_seconds=1.0,
    zone_refresh_seconds=0.0,
    confirmation_seconds=2.0,
    exit_confirmation_seconds=1.0,
    track_confirmation=1,
    track_gap_seconds=1.0,
    track_iou_threshold=0.3,
)


def wait_until(predicate: Callable[[], bool], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class FakeFeed:
    """Controls one simulated camera.  Flags are read by the reader on the worker thread."""

    def __init__(self) -> None:
        self.fail_open = False
        self.drop_once = False
        self.hang = False
        self.release = threading.Event()
        self.opens = 0
        self.count = 0
        self._lock = threading.Lock()

    def reader_factory(self, source: ResolvedSource) -> Any:
        feed = self

        class _Reader:
            def open(self) -> None:
                if feed.fail_open:
                    raise ReaderError("connect_failed")
                with feed._lock:
                    feed.opens += 1

            def read(self) -> np.ndarray[Any, Any]:
                if feed.hang:
                    feed.release.wait()  # models a decoder call that does not return
                time.sleep(0.02)
                if feed.drop_once:
                    feed.drop_once = False
                    raise ReaderError("read_failed")
                feed.count += 1  # each live frame differs, as sensor noise does
                return np.full((360, 640, 3), feed.count % 250, dtype=np.uint8)

            def close(self) -> None:
                return None

        return _Reader()


class NoPeopleDetector:
    def detect(self, frame: np.ndarray[Any, Any]) -> list[Any]:
        return []


def _source(camera_id: str) -> ResolvedSource:
    return ResolvedSource(
        camera_id=camera_id,
        name=f"Camera {camera_id}",
        enabled=True,
        calibration_version=None,
        open_timeout_seconds=None,
        read_timeout_seconds=None,
        _url=f"rtsp://op:Secr3t-pass@{camera_id}.site.local/stream",
    )


def _worker(camera_id: str, feed: FakeFeed, executor: ThreadPoolExecutor) -> CameraWorker:
    return CameraWorker(
        _source(camera_id),
        reader_factory=feed.reader_factory,
        detector=NoPeopleDetector(),  # type: ignore[arg-type]
        executor=executor,
        clock=SystemClock(),
        settings=SETTINGS,
        backoff=Backoff(0.05, 0.2, 0.0),
    )


@pytest.fixture
def pool() -> Any:
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="test-infer")
    yield executor
    executor.shutdown(wait=False, cancel_futures=True)


def test_one_camera_runs_reconnects_and_stops_cleanly(pool: ThreadPoolExecutor) -> None:
    feed = FakeFeed()
    worker = _worker("cam-a", feed, pool)
    worker.start()
    try:
        assert wait_until(lambda: worker.frames_processed >= 10)
        assert worker.snapshot()["state"] == STATE_ONLINE
        assert worker.snapshot()["processed_fps"] is not None

        feed.drop_once = True  # next read fails: the feed is lost, then reconnects
        assert wait_until(lambda: worker.retry_count >= 1)
        processed = worker.frames_processed
        assert wait_until(lambda: worker.frames_processed > processed + 3)
        assert wait_until(lambda: worker.snapshot()["state"] == STATE_ONLINE)
        assert feed.opens >= 2
        snap = worker.snapshot()
        assert snap["reason_code"] is None  # cleared once processing resumed
        assert snap["last_error_code"] == "read_failed"  # the last failure is still visible
    finally:
        clean = worker.stop(2.0)
    assert clean is True
    snap = worker.snapshot()
    assert snap["state"] == STATE_STOPPED
    text = json.dumps(snap)
    assert "Secr3t-pass" not in text and "rtsp://" not in text


def test_two_cameras_fail_and_recover_independently(pool: ThreadPoolExecutor) -> None:
    failing, healthy = FakeFeed(), FakeFeed()
    failing.fail_open = True
    a = _worker("cam-fail", failing, pool)
    b = _worker("cam-ok", healthy, pool)
    a.start()
    b.start()
    try:
        assert wait_until(lambda: a.retry_count >= 2)
        assert wait_until(lambda: b.frames_processed >= 10)
        assert a.snapshot()["state"] == STATE_OFFLINE
        assert a.snapshot()["reason_code"] == "connect_failed"
        assert b.snapshot()["state"] == STATE_ONLINE
        assert b.retry_count == 0
        assert b.frames_discarded == 0

        failing.fail_open = False  # camera A recovers
        assert wait_until(lambda: a.snapshot()["state"] == STATE_ONLINE)
        assert b.retry_count == 0
    finally:
        a.stop(2.0)
        b.stop(2.0)


def test_shutdown_is_bounded_when_a_read_never_returns(pool: ThreadPoolExecutor) -> None:
    feed = FakeFeed()
    worker = _worker("cam-hung", feed, pool)
    worker.start()
    try:
        assert wait_until(lambda: worker.frames_received >= 3)
        feed.hang = True  # the next read blocks inside the decoder
        time.sleep(0.1)
        started = time.monotonic()
        clean = worker.stop(0.3)
        elapsed = time.monotonic() - started
    finally:
        feed.release.set()  # let the abandoned thread finish so the test exits cleanly
    assert clean is False
    assert elapsed < 1.5
    assert worker.threads_abandoned >= 1
    assert wait_until(lambda: all(not t.is_alive() for t in worker._threads))


def test_stale_frame_is_dropped_before_inference() -> None:
    """A frame older than stale_frame_seconds when taken is not sent to the detector."""
    feed = FakeFeed()
    calls: list[int] = []

    class _Counting:
        def detect(self, frame: np.ndarray[Any, Any]) -> list[Any]:
            calls.append(1)
            return []

    worker = CameraWorker(
        _source("cam-stale"),
        reader_factory=feed.reader_factory,
        detector=_Counting(),  # type: ignore[arg-type]
        executor=ThreadPoolExecutor(max_workers=1),
        clock=SystemClock(),
        settings=SETTINGS,
        backoff=Backoff(0.05, 0.2, 0.0),
    )
    worker.on_frame(np.zeros((360, 640, 3), dtype=np.uint8))
    time.sleep(SETTINGS.stale_frame_seconds + 0.2)  # processing starts late
    processor = threading.Thread(target=worker.run_processing, daemon=True)
    processor.start()
    try:
        assert wait_until(lambda: worker.frames_dropped >= 1)
    finally:
        worker.stop(1.0)
        processor.join(1.0)
    assert calls == []
    assert worker.frames_processed == 0
