"""Deterministic tests for the RTSP ingestion core.

No threads, no network, no sleeps.  The clock is manual, inference runs
synchronously, and the reader is scripted.  The camera row and zones are written
to the real test database.
"""

from __future__ import annotations

import json
import random
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

import numpy as np
import pytest
from app.database import get_session
from app.ingest.clock import ManualClock
from app.ingest.frames import Backoff, CapturedFrame, LatestFrameSlot
from app.ingest.reader import ReaderError
from app.ingest.worker import (
    REASON_INFERENCE_TIMEOUT,
    STATE_CONNECTING,
    STATE_OFFLINE,
    STATE_ONLINE,
    STATE_STALE,
    STATE_STOPPED,
    CameraWorker,
    WorkerSettings,
)
from app.models.db import Incident, Zone
from app.models.detector import Detection
from app.services.camera_config import ResolvedSource
from app.services.database import create_camera, ensure_default_site
from app.services.zones import create_zone, reconcile_persisted_incidents
from sqlalchemy import select

CAMERA = "rtsp-1"
CAL = "cal-2026-11"
ZONE_POLY = [[200, 150], [400, 150], [400, 340], [200, 340]]
INSIDE = (250, 200, 290, 320)  # bottom centre (270, 320) is inside ZONE_POLY
OUTSIDE = (20, 200, 60, 320)

SETTINGS = WorkerSettings(
    max_gap_seconds=1.0,
    offline_seconds=5.0,
    stale_frame_seconds=1.0,
    inference_timeout_seconds=2.0,
    read_timeout_seconds=3.0,
    zone_refresh_seconds=0.0,
    confirmation_seconds=2.0,
    exit_confirmation_seconds=1.0,
    track_confirmation=1,
    track_gap_seconds=1.0,
    track_iou_threshold=0.3,
)


class SyncExecutor:
    """Runs submitted work immediately, on the calling thread."""

    def submit(self, fn: Any, *args: Any) -> Future[Any]:
        future: Future[Any] = Future()
        try:
            future.set_result(fn(*args))
        except Exception as exc:
            future.set_exception(exc)
        return future


class ScriptedDetector:
    """Returns the boxes for the next scripted frame.  Empty when the script runs out."""

    def __init__(self) -> None:
        self.script: list[list[tuple[int, int, int, int]]] = []

    def detect(self, frame: np.ndarray[Any, Any]) -> list[Detection]:
        boxes = self.script.pop(0) if self.script else []
        return [Detection("person", 0.9, *b) for b in boxes]


def _source(calibration: str | None = CAL) -> ResolvedSource:
    return ResolvedSource(
        camera_id=CAMERA,
        name="Crane RTSP",
        enabled=True,
        calibration_version=calibration,
        open_timeout_seconds=None,
        read_timeout_seconds=None,
        _url="rtsp://user:hunter2@10.0.0.5/stream",
    )


def _settings(**overrides: Any) -> WorkerSettings:
    data = {**SETTINGS.__dict__, **overrides}
    return WorkerSettings(**data)


def _worker(
    clock: ManualClock,
    detector: ScriptedDetector,
    *,
    calibration: str | None = CAL,
    settings: WorkerSettings | None = None,
    executor: Any = None,
) -> CameraWorker:
    return CameraWorker(
        _source(calibration),
        reader_factory=lambda s: _NeverReader(),
        detector=detector,
        executor=executor or SyncExecutor(),
        clock=clock,
        settings=settings or _settings(),
        backoff=Backoff(
            1.0,
            8.0,
            0.0,
            rng=random.Random(0),  # noqa: S311 - test determinism
        ),
    )


class _NeverReader:
    def open(self) -> None:
        raise ReaderError("connect_failed")

    def read(self) -> None:
        raise ReaderError("read_failed")

    def close(self) -> None:
        return None


@pytest.fixture
def db_camera() -> None:
    with get_session() as session:
        site = ensure_default_site(session)
        create_camera(
            session,
            camera_id=CAMERA,
            name="Crane RTSP",
            source="rtsp (configured)",
            site_id=site.id,
            calibration_version=CAL,
        )


def _zone(
    *,
    reference: tuple[int, int] | None = (640, 360),
    calibration: str | None = CAL,
    zone_id: str = "zone-a",
) -> None:
    with get_session() as session:
        create_zone(
            session,
            camera_id=CAMERA,
            zone_id=zone_id,
            name="Excavation",
            polygon=ZONE_POLY,
            reference_width=reference[0] if reference else None,
            reference_height=reference[1] if reference else None,
            calibration_version=calibration,
        )


def _frame(
    worker: CameraWorker,
    detector: ScriptedDetector,
    clock: ManualClock,
    boxes: list[tuple[int, int, int, int]],
    *,
    shape: tuple[int, int] = (360, 640),
) -> bool:
    """Receive one frame and process it synchronously.  Returns process_frame's result."""
    detector.script.append(boxes)
    image = np.zeros((shape[0], shape[1], 3), dtype=np.uint8)
    frame = worker.on_frame(image)
    detections = detector.detect(image)
    return worker.process_frame(frame, detections)


def _run(
    worker: CameraWorker,
    detector: ScriptedDetector,
    clock: ManualClock,
    boxes: list[tuple[int, int, int, int]],
    seconds: float,
    fps: int = 10,
    **kwargs: Any,
) -> None:
    steps = int(round(seconds * fps))
    for _ in range(steps):
        _frame(worker, detector, clock, boxes, **kwargs)
        clock.advance(1.0 / fps)


def _incidents() -> list[Incident]:
    with get_session() as session:
        return list(session.execute(select(Incident).order_by(Incident.started_at)).scalars())


# ----------------------------------------------------------------------
# Frame hand-off and backoff
# ----------------------------------------------------------------------
def test_latest_frame_slot_replaces_unprocessed_frame() -> None:
    slot = LatestFrameSlot()
    img = np.zeros((2, 2, 3), dtype=np.uint8)

    def frame(seq: int) -> CapturedFrame:
        return CapturedFrame(img, seq, 0.0, _utc(), 0)

    assert slot.put(frame(1)) is False
    assert slot.put(frame(2)) is True
    taken = slot.take(timeout=0)
    assert taken is not None and taken.seq == 2
    assert slot.take(timeout=0) is None
    assert slot.overwritten == 1


def test_slot_clear_reports_dropped_frame() -> None:
    slot = LatestFrameSlot()
    img = np.zeros((2, 2, 3), dtype=np.uint8)
    assert slot.clear() == 0
    slot.put(CapturedFrame(img, 1, 0.0, _utc(), 0))
    assert slot.clear() == 1


def test_backoff_is_capped_and_jittered_within_bounds() -> None:
    backoff = Backoff(
        1.0,
        8.0,
        0.2,
        rng=random.Random(42),  # noqa: S311 - test determinism
    )
    delays = [backoff.next_delay() for _ in range(8)]
    assert all(0.0 <= d <= 8.0 for d in delays)
    assert backoff.base_delay(10) == 8.0  # capped
    assert 0.8 <= delays[0] <= 1.2  # jitter around the initial delay
    backoff.reset()
    assert 0.8 <= backoff.next_delay() <= 1.2


def test_backoff_rejects_invalid_parameters() -> None:
    with pytest.raises(ValueError):
        Backoff(2.0, 1.0, 0.1)
    with pytest.raises(ValueError):
        Backoff(1.0, 2.0, 1.5)


def test_reader_error_codes_are_normalised() -> None:
    assert ReaderError("rtsp://leak@host").code == "read_failed"
    assert ReaderError("open_timeout").code == "open_timeout"


# ----------------------------------------------------------------------
# Zone transitions and session rules (one live camera)
# ----------------------------------------------------------------------
def test_person_in_zone_confirms_one_incident(db_camera: None) -> None:
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    _run(worker, detector, clock, [INSIDE], 3.0)
    incidents = _incidents()
    assert len(incidents) == 1
    assert incidents[0].condition_state == "active"
    assert incidents[0].confirmed_at is not None


def test_gap_ends_session_records_interruption_and_starts_new_track(db_camera: None) -> None:
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    _run(worker, detector, clock, [INSIDE], 3.0)
    assert worker.snapshot()["session_number"] == 0

    clock.advance(3.0)  # no frames: longer than the 1.0 s maximum gap
    _run(worker, detector, clock, [INSIDE], 3.0)

    incidents = _incidents()
    assert worker.snapshot()["session_number"] == 1
    assert len(incidents) == 2
    first, second = incidents
    assert first.condition_state == "observation_unavailable"
    assert first.interruption_reason == "observation_gap"
    assert second.condition_state == "active"
    assert first.track_id != second.track_id
    assert "-s0:" in first.track_id and "-s1:" in second.track_id


def test_outage_before_confirmation_discards_dwell(db_camera: None) -> None:
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    _run(worker, detector, clock, [INSIDE], 1.0)  # dwell 1 s, below confirmation
    worker.on_feed_lost("read_failed")
    _run(worker, detector, clock, [OUTSIDE], 0.5)
    assert all(i.confirmed_at is None for i in _incidents())


def test_feed_loss_interrupts_confirmed_incident_not_exit(db_camera: None) -> None:
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    _run(worker, detector, clock, [INSIDE], 3.0)
    clock.advance(0.2)
    worker.on_feed_lost("read_failed")
    (incident,) = _incidents()
    assert incident.condition_state == "observation_unavailable"
    assert incident.interruption_reason == "feed_read_failed"
    assert incident.ended_at is None  # an outage is not an exit


def test_healthy_exit_is_distinct_from_outage(db_camera: None) -> None:
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    _run(worker, detector, clock, [INSIDE], 3.0)
    # The track expires after the 1 s track gap, then the 1 s exit window must elapse.
    _run(worker, detector, clock, [OUTSIDE], 4.0)
    (incident,) = _incidents()
    assert incident.condition_state == "ended"
    assert incident.interruption_reason is None


def test_stale_epoch_result_is_discarded(db_camera: None) -> None:
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    detector.script.append([INSIDE])
    image = np.zeros((360, 640, 3), dtype=np.uint8)
    old = worker.on_frame(image)
    worker.on_feed_lost("read_failed")  # epoch advances; the old frame is now stale
    assert worker.process_frame(old, [Detection("person", 0.9, *INSIDE)]) is False
    assert worker.snapshot()["frames_discarded"] == 1
    assert worker.snapshot()["frames_processed"] == 0


def test_inference_timeout_drops_result_and_ends_stalled_session(db_camera: None) -> None:
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()

    class _HungFuture:
        """Never finishes.  Each wait advances the clock, as a real timeout would."""

        def result(self, timeout: float) -> None:
            clock.advance(timeout)
            raise FutureTimeout()

        def cancel(self) -> bool:
            return True

    class _HungExecutor:
        def submit(self, fn: Any, *args: Any) -> Any:
            return _HungFuture()

    worker = _worker(clock, detector, executor=_HungExecutor())
    image = np.zeros((360, 640, 3), dtype=np.uint8)
    frame = worker.on_frame(image)
    assert worker._infer(frame.image) is None
    snap = worker.snapshot()
    assert snap["reason_code"] == REASON_INFERENCE_TIMEOUT
    assert snap["inference_timeouts"] == 1


def test_watchdog_reason_is_feed_stalled_when_no_frames_arrive(db_camera: None) -> None:
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    _run(worker, detector, clock, [INSIDE], 3.0)
    clock.advance(2.0)  # the camera has gone silent
    worker.watchdog()
    (incident,) = _incidents()
    assert incident.condition_state == "observation_unavailable"
    assert incident.interruption_reason == "feed_stalled"


def test_watchdog_reason_is_observation_stale_when_frames_are_not_processed(
    db_camera: None,
) -> None:
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    _run(worker, detector, clock, [INSIDE], 3.0)
    for _ in range(25):  # frames keep arriving, but no result is applied
        worker.on_frame(np.zeros((360, 640, 3), dtype=np.uint8))
        clock.advance(0.1)
    worker.watchdog()
    (incident,) = _incidents()
    assert incident.interruption_reason == "observation_stale"


def test_result_for_frame_aged_during_inference_is_dropped(db_camera: None) -> None:
    """A result for a frame that aged past the freshness limit must not touch incidents.

    The model is pre-warmed at startup, so a result this late means inference stalled.
    Dropping it is safer than counting an observation the camera made seconds ago.
    """
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    detector.script.append([INSIDE])
    frame = worker.on_frame(np.zeros((360, 640, 3), dtype=np.uint8))
    clock.advance(3.0)  # inference took 3 s; the frame is stale when its result arrives
    assert worker.process_frame(frame, detector.detect(frame.image)) is False
    snap = worker.snapshot()
    assert snap["frames_processed"] == 0
    assert snap["frames_dropped"] == 1
    assert snap["session_number"] == 0
    assert _incidents() == []


def test_reconnect_is_not_online_until_the_new_session_has_a_result(db_camera: None) -> None:
    """Regression: a result from before a short outage must not make the new session online."""
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    _run(worker, detector, clock, [OUTSIDE], 0.5)
    assert worker.snapshot()["state"] == STATE_ONLINE

    worker.on_feed_lost("read_failed")
    clock.advance(0.2)  # shorter than the observation gap, so the old result is still "recent"
    worker.connection_opened()
    worker.on_frame(np.zeros((360, 640, 3), dtype=np.uint8))  # frames arrive, no result yet
    assert worker.snapshot()["state"] != STATE_ONLINE

    _frame(worker, detector, clock, [OUTSIDE])  # the new session's first result
    assert worker.snapshot()["state"] == STATE_ONLINE


class _RepeatingReader:
    """Delivers the same frame forever, one second per read, as a decoder does during a stall."""

    def __init__(self, clock: ManualClock) -> None:
        self._clock = clock
        self._frame = np.full((360, 640, 3), 77, dtype=np.uint8)

    def read(self) -> np.ndarray[Any, Any]:
        self._clock.advance(1.0)
        return self._frame


def test_repeated_frames_do_not_keep_a_stalled_feed_alive(db_camera: None) -> None:
    clock = ManualClock()
    worker = _worker(clock, ScriptedDetector())
    code = worker._read_until_lost(_RepeatingReader(clock))  # type: ignore[arg-type]
    assert code == "read_timeout"  # read timeout is 3 s in these settings
    snap = worker.snapshot()
    assert snap["frames_received"] == 1  # only the first frame is an observation
    assert snap["frames_repeated"] >= 2


def test_changing_frames_keep_the_feed_alive_past_the_read_timeout(db_camera: None) -> None:
    clock = ManualClock()
    worker = _worker(clock, ScriptedDetector())
    calls = {"n": 0}

    class _Changing:
        def read(self) -> np.ndarray[Any, Any]:
            clock.advance(1.0)
            calls["n"] += 1
            if calls["n"] >= 8:
                worker._stop.set()  # ends the loop cleanly after this frame
            return np.full((360, 640, 3), calls["n"] % 250, dtype=np.uint8)

    # Eight seconds of live frames, well past the 3 s read timeout, end only on stop.
    assert worker._read_until_lost(_Changing()) == "stopped"  # type: ignore[arg-type]
    assert worker.snapshot()["frames_received"] == 8  # all eight were observations
    assert worker.snapshot()["frames_repeated"] == 0


def test_shutdown_interrupts_open_session_and_reports_stopped(db_camera: None) -> None:
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    _run(worker, detector, clock, [INSIDE], 3.0)
    assert worker.stop(0.1) is True  # threads were never started
    (incident,) = _incidents()
    assert incident.condition_state == "observation_unavailable"
    assert incident.interruption_reason == "service_stop"
    assert worker.snapshot()["state"] == STATE_STOPPED


# ----------------------------------------------------------------------
# Geometry: capture health and geometry are reported separately
# ----------------------------------------------------------------------
def test_uncalibrated_rtsp_zone_is_visibly_unavailable(db_camera: None) -> None:
    _zone(reference=None, calibration=None)
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector, calibration=None)
    _run(worker, detector, clock, [INSIDE], 3.0)
    assert _incidents() == []
    snap = worker.snapshot()
    assert snap["geometry"]["zones_not_evaluated"] == [
        {"zone_id": "zone-a", "reason": "uncalibrated"}
    ]
    assert snap["state"] == STATE_ONLINE  # capture is healthy; geometry is not


def test_incompatible_framing_produces_zero_decisions(db_camera: None) -> None:
    _zone()  # reference 640x360 (16:9)
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    _run(worker, detector, clock, [INSIDE], 3.0, shape=(480, 640))  # 4:3 framing
    assert _incidents() == []
    reasons = {i["reason"] for i in worker.snapshot()["geometry"]["zones_not_evaluated"]}
    assert reasons == {"aspect_mismatch"}


def test_calibration_change_suspends_zone(db_camera: None) -> None:
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector, calibration="cal-OTHER")
    _run(worker, detector, clock, [INSIDE], 3.0)
    assert _incidents() == []
    (issue,) = worker.snapshot()["geometry"]["zones_not_evaluated"]
    assert issue["reason"] == "calibration_changed"


def test_resolution_640x360_and_1280x720_give_same_transitions(db_camera: None) -> None:
    results = []
    for shape, scale in (((360, 640), 1), ((720, 1280), 2)):
        _reset_incidents()
        _zone()
        clock = ManualClock()
        detector = ScriptedDetector()
        worker = _worker(clock, detector)
        scaled = tuple(v * scale for v in INSIDE)
        _run(worker, detector, clock, [scaled], 3.0, shape=shape)
        _run(worker, detector, clock, [OUTSIDE], 4.0, shape=shape)
        results.append(
            [(i.condition_state, round(float(i.duration_seconds or 0), 1)) for i in _incidents()]
        )
    assert results[0] == results[1]
    assert results[0][0][0] == "ended"


def _reset_incidents() -> None:
    """Remove incidents and zones so each resolution starts from an empty scene."""
    with get_session() as session:
        session.query(Incident).delete()
        session.query(Zone).delete()


def _utc() -> Any:
    from datetime import datetime, timezone

    return datetime(2026, 11, 14, tzinfo=timezone.utc)


# ----------------------------------------------------------------------
# Health contract
# ----------------------------------------------------------------------
def test_health_states_follow_capture_timeline(db_camera: None) -> None:
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    assert worker.snapshot()["state"] == STATE_CONNECTING
    _run(worker, detector, clock, [OUTSIDE], 0.5)
    assert worker.snapshot()["state"] == STATE_ONLINE
    # Frames keep arriving but no observation is processed for longer than the gap.
    worker.on_frame(np.zeros((360, 640, 3), dtype=np.uint8))
    clock.advance(1.5)
    worker.on_frame(np.zeros((360, 640, 3), dtype=np.uint8))
    assert worker.snapshot()["state"] == STATE_STALE
    # No frames at all for the offline window.
    clock.advance(6.0)
    assert worker.snapshot()["state"] == STATE_OFFLINE


def test_health_snapshot_never_contains_url_or_secret(db_camera: None) -> None:
    clock = ManualClock()
    worker = _worker(clock, ScriptedDetector())
    worker.last_reason = "connect_failed"
    text = json.dumps(worker.snapshot())
    assert "rtsp://" not in text
    assert "hunter2" not in text
    assert "10.0.0.5" not in text
    assert "connect_failed" in text


def test_health_reports_drop_and_processing_counters(db_camera: None) -> None:
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    for _ in range(3):  # three frames, none taken: the slot keeps the newest
        worker.on_frame(np.zeros((360, 640, 3), dtype=np.uint8))
    snap = worker.snapshot()
    assert snap["frames_received"] == 3
    assert snap["frames_dropped"] == 2  # two unprocessed frames were replaced


def test_reconcile_closes_orphaned_incident_once(db_camera: None) -> None:
    _zone()
    clock = ManualClock()
    detector = ScriptedDetector()
    worker = _worker(clock, detector)
    _run(worker, detector, clock, [INSIDE], 3.0)
    # Simulate a crash: the incident stays open with no owning session.
    with get_session() as session:
        for inc in session.execute(select(Incident)).scalars():
            inc.condition_state = "active"
            inc.interrupted_at = None
    with get_session() as session:
        orphaned = reconcile_persisted_incidents(session)
    assert len(orphaned) == 1
    with get_session() as session:
        assert reconcile_persisted_incidents(session) == []
    (incident,) = _incidents()
    assert incident.condition_state == "observation_unavailable"
    assert incident.interruption_reason == "service_restart"
