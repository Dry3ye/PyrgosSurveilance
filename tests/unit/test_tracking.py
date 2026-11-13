"""Unit tests for per-camera person tracking (C01).

Tests cover:
* IoU matching of detections to tracks
* Track confirmation after N observations
* Track expiration after gap
* Per-camera/session isolation
* Reconnect boundary (new session = fresh tracker)
"""

from __future__ import annotations

from app.models.detector import Detection
from app.models.track import Track
from app.services.tracking import CameraTracker, TrackingService, tracking_service


def _det(x1: int, y1: int, x2: int, y2: int, conf: float = 0.9) -> Detection:
    return Detection("person", conf, x1, y1, x2, y2)


def test_iou_identical_boxes() -> None:
    from app.services.tracking import _iou

    box = (10, 20, 100, 220)
    assert _iou(box, box) == 1.0


def test_iou_no_overlap() -> None:
    from app.services.tracking import _iou

    assert _iou((0, 0, 10, 10), (100, 100, 110, 110)) == 0.0


def test_iou_partial_overlap() -> None:
    from app.services.tracking import _iou

    iou = _iou((0, 0, 100, 100), (50, 50, 150, 150))
    assert 0.0 < iou < 1.0
    # Intersection = 50*50 = 2500, union = 10000+10000-2500 = 17500
    assert abs(iou - 2500 / 17500) < 1e-6


def test_track_creation_and_confirmation() -> None:
    tracker = CameraTracker("cam_1", "sess_1", confirmation=3, gap_seconds=1.0)

    # First detection creates a tentative track.
    tracks = tracker.update([_det(10, 20, 100, 220)], frame_time=0.0)
    assert len(tracks) == 1
    assert tracks[0].lifecycle == "tentative"
    assert tracks[0].observation_count == 1
    assert tracks[0].track_id == "cam_1:sess_1:1"

    # Second observation.
    tracks = tracker.update([_det(12, 22, 102, 222)], frame_time=0.1)
    assert tracks[0].lifecycle == "tentative"
    assert tracks[0].observation_count == 2

    # Third observation confirms.
    tracks = tracker.update([_det(14, 24, 104, 224)], frame_time=0.2)
    assert tracks[0].lifecycle == "confirmed"
    assert tracks[0].observation_count == 3


def test_new_detection_creates_new_track() -> None:
    tracker = CameraTracker("cam_1", "sess_1", confirmation=1, gap_seconds=1.0)

    tracker.update([_det(10, 20, 100, 220)], frame_time=0.0)
    # A detection far away creates a second track.
    tracks = tracker.update([_det(400, 300, 500, 420)], frame_time=0.1)
    assert len(tracks) == 2
    ids = {t.local_track_id for t in tracks}
    assert ids == {1, 2}


def test_unmatched_track_becomes_lost() -> None:
    tracker = CameraTracker("cam_1", "sess_1", confirmation=1, gap_seconds=1.0)

    tracker.update([_det(10, 20, 100, 220)], frame_time=0.0)
    # Next frame has no matching detection → track becomes lost.
    tracks = tracker.update([], frame_time=0.2)
    lost = [t for t in tracks if t.lifecycle == "lost"]
    assert len(lost) == 1
    assert lost[0].lost_count == 1


def test_lost_track_expires_after_gap() -> None:
    tracker = CameraTracker("cam_1", "sess_1", confirmation=1, gap_seconds=0.1)

    tracker.update([_det(10, 20, 100, 220)], frame_time=0.0)
    tracker.update([], frame_time=0.2)  # lost
    # Advance time past the gap.
    tracker.update([], frame_time=0.5)
    expired = [t for t in tracker._tracks.values() if t.lifecycle == "expired"]
    assert len(expired) == 1


def test_per_camera_isolation() -> None:
    service = TrackingService()

    t1 = service.get_tracker("cam_1", "sess_1")
    t2 = service.get_tracker("cam_2", "sess_1")

    t1.update([_det(10, 20, 100, 220)], frame_time=0.0)
    t2.update([_det(300, 300, 400, 420)], frame_time=0.0)

    tracks_cam1 = t1.get_tracks()
    tracks_cam2 = t2.get_tracks()

    assert len(tracks_cam1) == 1
    assert len(tracks_cam2) == 1
    assert tracks_cam1[0].camera_id == "cam_1"
    assert tracks_cam2[0].camera_id == "cam_2"
    # Track IDs differ by camera.
    assert tracks_cam1[0].track_id != tracks_cam2[0].track_id


def test_per_session_isolation() -> None:
    service = TrackingService()

    t1 = service.get_tracker("cam_1", "sess_1")
    t2 = service.get_tracker("cam_1", "sess_2")

    t1.update([_det(10, 20, 100, 220)], frame_time=0.0)
    t2.update([_det(10, 20, 100, 220)], frame_time=0.0)

    tracks_s1 = t1.get_tracks()
    tracks_s2 = t2.get_tracks()

    assert len(tracks_s1) == 1
    assert len(tracks_s2) == 1
    # Same detection, same camera, different session → different track IDs.
    assert tracks_s1[0].track_id != tracks_s2[0].track_id
    assert tracks_s1[0].session_id == "sess_1"
    assert tracks_s2[0].session_id == "sess_2"


def test_reconnect_starts_fresh_tracker() -> None:
    service = TrackingService()

    # Session 1: create a track.
    t1 = service.get_tracker("cam_1", "sess_1")
    t1.update([_det(10, 20, 100, 220)], frame_time=0.0)
    assert len(t1.get_tracks()) == 1

    # Remove the tracker (session ended/reconnect).
    service.remove_tracker("cam_1", "sess_1")

    # New session: tracker is fresh, no old tracks.
    t2 = service.get_tracker("cam_1", "sess_2")
    assert len(t2.get_tracks()) == 0
    t2.update([_det(10, 20, 100, 220)], frame_time=0.0)
    # Local ID restarts at 1 for the new tracker.
    assert t2.get_tracks()[0].local_track_id == 1


def test_global_service_singleton() -> None:
    """The module-level tracking_service is a singleton."""
    from app.services.tracking import tracking_service as ts2

    assert tracking_service is ts2


def test_track_to_dict() -> None:
    track = Track(
        camera_id="cam_1",
        session_id="sess_1",
        local_track_id=5,
        lifecycle="confirmed",
        bbox=(10, 20, 100, 220),
        center=(55, 120),
        confidence=0.95,
        observation_count=7,
        lost_count=0,
    )
    d = track.to_dict()
    assert d["track_id"] == "cam_1:sess_1:5"
    assert d["lifecycle"] == "confirmed"
    assert d["bbox"] == (10, 20, 100, 220)
    assert d["center"] == (55, 120)
    assert d["confidence"] == 0.95
    assert d["observation_count"] == 7
    assert d["lost_count"] == 0


def test_expired_track_does_not_absorb_new_detection() -> None:
    """Regression: an expired track must not steal the next person's detection."""
    tracker = CameraTracker("cam", "s", gap_seconds=1.0, confirmation=1)
    tracker.update([Detection("person", 0.9, 100, 100, 160, 220)], frame_time=0.0)
    tracker.update([], frame_time=0.5)
    tracker.update([], frame_time=2.0)  # expired by now
    tracks = tracker.update([Detection("person", 0.9, 100, 100, 160, 220)], frame_time=2.1)
    assert len(tracks) == 1
    assert tracks[0].local_track_id == 2
