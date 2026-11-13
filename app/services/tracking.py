"""Per-camera person tracking service (C01 Multi-person tracking).

Associates ordered detections across frames into stable, temporary track
identities.  Track state is maintained per camera and serialized so that
mutable tracking state is never shared across cameras or workers.

Design
------
* One :class:`CameraTracker` per camera, each with its own lock.
* Detections are matched to existing tracks by IoU (intersection over
  union) above a configurable threshold.  Unmatched detections start new
  tracks; unmatched tracks are marked lost and expire after a gap.
* Tracks are confirmed after ``track_confirmation`` observations and
  expired after ``track_gap_seconds`` without a matching detection.
* Track IDs combine camera ID, session ID, and a per-camera local integer
  so that tracks from different cameras/sessions never collide.
"""

from __future__ import annotations

import threading
import time
from collections import deque

from app.config import settings
from app.models.detector import Detection
from app.models.track import Track


def _iou(box_a: tuple[int, int, int, int], box_b: tuple[int, int, int, int]) -> float:
    """Intersection over union of two bounding boxes."""
    x1_a, y1_a, x2_a, y2_a = box_a
    x1_b, y1_b, x2_b, y2_b = box_b

    inter_x1 = max(x1_a, x1_b)
    inter_y1 = max(y1_a, y1_b)
    inter_x2 = min(x2_a, x2_b)
    inter_y2 = min(y2_a, y2_b)

    inter_w = max(0, inter_x2 - inter_x1)
    inter_h = max(0, inter_y2 - inter_y1)
    inter_area = inter_w * inter_h

    area_a = max(0, x2_a - x1_a) * max(0, y2_a - y1_a)
    area_b = max(0, x2_b - x1_b) * max(0, y2_b - y1_b)
    union_area = area_a + area_b - inter_area

    if union_area <= 0:
        return 0.0
    return inter_area / union_area


class CameraTracker:
    """Tracks persons for a single camera session.

    All mutable state is guarded by ``self._lock`` so callers from
    different threads (or async workers) cannot corrupt track state.
    """

    def __init__(
        self,
        camera_id: str,
        session_id: str,
        *,
        confirmation: int | None = None,
        gap_seconds: float | None = None,
        iou_threshold: float | None = None,
    ) -> None:
        self.camera_id = camera_id
        self.session_id = session_id
        self.confirmation = (
            confirmation if confirmation is not None else settings.track_confirmation
        )
        self.gap_seconds = gap_seconds if gap_seconds is not None else settings.track_gap_seconds
        self.iou_threshold = (
            iou_threshold if iou_threshold is not None else settings.track_iou_threshold
        )

        self._lock = threading.Lock()
        self._next_local_id = 1
        self._tracks: dict[int, Track] = {}
        self._last_frame_time: float | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def update(
        self,
        detections: list[Detection],
        frame_time: float | None = None,
    ) -> list[Track]:
        """Associate detections to tracks and return the updated track list.

        Runs synchronously; callers should execute it in an executor if
        they need to avoid blocking the async event loop.
        """
        now = frame_time if frame_time is not None else time.perf_counter()

        with self._lock:
            # Expire tracks that have been lost too long.
            self._expire_lost_tracks(now)

            # Match detections to existing tracks by IoU.
            matched_track_ids: set[int] = set()
            matched_detection_idx: set[int] = set()

            # Sort detections by confidence (highest first) for stable matching.
            detection_order = sorted(
                range(len(detections)),
                key=lambda i: detections[i].confidence,
                reverse=True,
            )

            for det_idx in detection_order:
                best_track_id: int | None = None
                best_iou = self.iou_threshold

                for track_id, track in self._tracks.items():
                    if track_id in matched_track_ids:
                        continue
                    # Only live tracks may absorb detections; expired tracks are
                    # ghosts and must not steal a new person's detection.
                    if track.lifecycle in ("lost", "expired"):
                        continue
                    iou = _iou(detections[det_idx].bbox, track.bbox)
                    if iou > best_iou:
                        best_iou = iou
                        best_track_id = track_id

                if best_track_id is not None:
                    self._update_track(best_track_id, detections[det_idx], now)
                    matched_track_ids.add(best_track_id)
                    matched_detection_idx.add(det_idx)

            # Create new tracks for unmatched detections.
            newly_created: set[int] = set()
            for det_idx in range(len(detections)):
                if det_idx not in matched_detection_idx:
                    new_track = self._create_track(detections[det_idx], now)
                    newly_created.add(new_track.local_track_id)

            # Mark unmatched (non-lost, non-expired) tracks as lost.
            # Newly created tracks are exempt — they were just born this frame.
            for track_id, track in self._tracks.items():
                if (
                    track_id not in matched_track_ids
                    and track_id not in newly_created
                    and track.lifecycle not in ("lost", "expired")
                ):
                    track.lifecycle = "lost"
                    track.lost_count += 1
                    track.last_seen = now

            return [t for t in self._tracks.values() if t.lifecycle != "expired"]

    def get_tracks(self) -> list[Track]:
        """Return a snapshot of current non-expired tracks."""
        with self._lock:
            return [t for t in self._tracks.values() if t.lifecycle != "expired"]

    def get_active_count(self) -> int:
        """Return the number of confirmed + tentative tracks."""
        with self._lock:
            return sum(
                1 for t in self._tracks.values() if t.lifecycle in ("tentative", "confirmed")
            )

    # ------------------------------------------------------------------
    # Internal helpers (caller must hold self._lock)
    # ------------------------------------------------------------------
    def _create_track(self, detection: Detection, now: float) -> Track:
        local_id = self._next_local_id
        self._next_local_id += 1
        track = Track(
            camera_id=self.camera_id,
            session_id=self.session_id,
            local_track_id=local_id,
            lifecycle="tentative",
            bbox=detection.bbox,
            center=detection.center,
            confidence=detection.confidence,
            first_seen=now,
            last_seen=now,
            observation_count=1,
            lost_count=0,
            history=deque([detection.center], maxlen=10),
        )
        self._tracks[local_id] = track
        return track

    def _update_track(self, local_id: int, detection: Detection, now: float) -> None:
        track = self._tracks[local_id]
        track.bbox = detection.bbox
        track.center = detection.center
        track.confidence = detection.confidence
        track.last_seen = now
        track.observation_count += 1
        track.lost_count = 0
        track.history.append(detection.center)

        if track.lifecycle == "tentative" and track.observation_count >= self.confirmation:
            track.lifecycle = "confirmed"

    def _expire_lost_tracks(self, now: float) -> None:
        """Mark lost tracks as expired if they've been lost too long."""
        for track in self._tracks.values():
            if track.lifecycle == "lost" and (now - track.last_seen) > self.gap_seconds:
                track.lifecycle = "expired"


class TrackingService:
    """Manages per-camera trackers.

    One CameraTracker per (camera_id, session_id) pair.  When a session
    ends (reconnect), its tracker is discarded so old sessions never
    inherit new people.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._trackers: dict[tuple[str, str], CameraTracker] = {}

    def get_tracker(self, camera_id: str, session_id: str) -> CameraTracker:
        """Return the tracker for a (camera, session) pair, creating it if needed."""
        key = (camera_id, session_id)
        with self._lock:
            if key not in self._trackers:
                self._trackers[key] = CameraTracker(camera_id, session_id)
            return self._trackers[key]

    def remove_tracker(self, camera_id: str, session_id: str) -> None:
        """Discard the tracker for a ended session (reconnect boundary)."""
        key = (camera_id, session_id)
        with self._lock:
            self._trackers.pop(key, None)

    def get_all_tracks(self, camera_id: str) -> list[Track]:
        """Return all non-expired tracks across sessions for a camera."""
        with self._lock:
            trackers = [t for (cid, _), t in self._trackers.items() if cid == camera_id]
        result: list[Track] = []
        for tracker in trackers:
            result.extend(tracker.get_tracks())
        return result


# Global tracking service instance.
tracking_service = TrackingService()
