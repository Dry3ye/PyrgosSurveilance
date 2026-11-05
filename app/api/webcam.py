"""Live, person-only webcam testing over a request/response WebSocket.

Phase 0 Foundation: each WebSocket connection creates a ProcessingSession
record in the database, establishing camera/session boundaries.

Phase 1 Tracking: detections are associated into per-camera tracks with
stable temporary IDs.  Track state is maintained per camera and
serialized — mutable tracking state is never shared across cameras.

Phase 2 Zones and Dwell: tracks are evaluated against configured danger
zones.  Dwell duration is measured per (track, zone); after the configured
confirmation duration an incident is created.  Incidents follow a
condition lifecycle (clear → pending_confirmation → active →
pending_clearance → ended) and a human workflow (new → acknowledged →
reviewed → closed).
"""

from __future__ import annotations

# ruff: noqa: TRY003
import asyncio
import base64
import binascii
import hmac
import json
import logging
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from app.config import settings
from app.database import get_session
from app.models.db import ZoneCondition
from app.models.detector import BaseDetector, Detection
from app.models.pose import PoseResult
from app.models.pose_detector import PoseDetector, create_pose_detector
from app.models.yolo import create_person_detector
from app.services.database import (
    create_processing_session,
    end_processing_session,
    ensure_default_camera,
    get_active_session_for_camera,
)
from app.services.rules import get_evaluator, update_evaluator_zones
from app.services.tracking import tracking_service
from app.services.zones import (
    create_incident,
    find_active_incident,
    list_zones,
    update_incident_condition,
)

logger = logging.getLogger(__name__)
router = APIRouter()
MAX_FRAME_BYTES = 2 * 1024 * 1024
MAX_IMAGE_DIMENSION = 1920


@router.get("/webcam", response_class=FileResponse, tags=["webcam"])
def webcam_page() -> FileResponse:
    """Serve the browser webcam test page."""
    return FileResponse(Path(__file__).resolve().parents[1] / "dashboard" / "webcam.html")


def _get_zones_for_camera(camera_id: str) -> list[Any]:
    """Fetch zones for a camera from the database."""
    with get_session() as db_session:
        zones = list_zones(db_session, camera_id=camera_id)
        # Return copies so the evaluator can mutate without affecting DB objects.
        return zones


def _process_incident_changes(
    camera_id: str,
    changes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Apply condition changes to incidents and return incident summaries.

    Handles deduplication: a long violation updates one incident rather than
    creating a new one per frame.
    """
    incident_summaries: list[dict[str, Any]] = []
    with get_session() as db_session:
        for change in changes:
            track_id = change["track_id"]
            zone_id = change["zone_id"]
            condition_state = change["condition_state"]

            # Deduplicate: find existing active incident for this triple.
            incident = find_active_incident(db_session, camera_id, track_id, zone_id)

            if condition_state == ZoneCondition.active.value:
                if incident is None:
                    incident = create_incident(db_session, camera_id, track_id, zone_id)
                else:
                    update_incident_condition(db_session, incident.id, condition_state)
            elif condition_state == ZoneCondition.ended.value:
                if incident is not None:
                    update_incident_condition(db_session, incident.id, condition_state)
            elif condition_state == ZoneCondition.pending_confirmation.value:
                if incident is None:
                    incident = create_incident(db_session, camera_id, track_id, zone_id)
                else:
                    update_incident_condition(db_session, incident.id, condition_state)
            elif condition_state == ZoneCondition.pending_clearance.value:
                if incident is not None:
                    update_incident_condition(db_session, incident.id, condition_state)
            elif condition_state == ZoneCondition.clear.value:
                if incident is not None:
                    update_incident_condition(db_session, incident.id, condition_state)

            if incident is not None:
                incident_summaries.append(incident.to_dict())

    return incident_summaries


def _iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    """Intersection-over-union of two bounding boxes (x1, y1, x2, y2)."""
    x1 = max(a[0], b[0])
    y1 = max(a[1], b[1])
    x2 = min(a[2], b[2])
    y2 = min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    if inter <= 0:
        return 0.0
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    return inter / float(area_a + area_b - inter)


def _match_pose_to_tracks(
    pose_results: list[PoseResult],
    tracks: list[Any],
) -> dict[str, PoseResult]:
    """Match pose results to tracks by bounding-box IoU.

    Returns a mapping of track_id -> PoseResult for the best match above
    a 0.3 IoU threshold.
    """
    matched: dict[str, PoseResult] = {}
    used_pose = set()
    for track in tracks:
        tbbox = track.bbox
        if tbbox is None:
            continue
        best_iou = 0.3
        best_pose: PoseResult | None = None
        best_idx = -1
        for idx, result in enumerate(pose_results):
            if idx in used_pose or result.person_bbox is None:
                continue
            iou = _iou(tbbox, result.person_bbox)
            if iou > best_iou:
                best_iou = iou
                best_pose = result
                best_idx = idx
        if best_pose is not None:
            matched[track.track_id] = best_pose
            used_pose.add(best_idx)
    return matched


def detect_and_track(
    detector: BaseDetector,
    encoded: str,
    camera_id: str,
    session_id: str,
    pose_detector: PoseDetector | None = None,
) -> dict[str, Any]:
    """Decode, detect, track, and evaluate zones for a single frame.

    Optionally runs pose estimation alongside person detection and matches
    pose results to tracks for skeleton / head-movement / gesture overlay.

    Runs synchronously in an executor.  Returns detections, tracks, and
    incidents with condition lifecycle state.
    """
    if len(encoded) > ((MAX_FRAME_BYTES + 2) // 3) * 4:
        raise ValueError("Frame is too large")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Invalid base64 image") from exc
    if not data or len(data) > MAX_FRAME_BYTES:
        raise ValueError("Frame is empty or too large")
    frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError("Unable to decode image")
    height, width = frame.shape[:2]
    if min(height, width) < 128 or max(height, width) > MAX_IMAGE_DIMENSION:
        raise ValueError("Use image dimensions between 128 and 1920 pixels")

    started = time.perf_counter()
    detections = detector.detect(frame)
    person_count = len(detections)

    # Track detections into per-camera tracks.
    tracker = tracking_service.get_tracker(camera_id, session_id)
    tracks = tracker.update(detections)

    # Optional pose estimation.
    pose_by_track: dict[str, PoseResult] = {}
    if pose_detector is not None:
        pose_results = pose_detector.estimator.estimate(frame)
        pose_by_track = _match_pose_to_tracks(pose_results, tracks)
        # Merge pose-derived event detections into the tracking pipeline.
        for result in pose_results:
            if result.person_bbox is None:
                continue
            x1, y1, x2, y2 = result.person_bbox
            if result.fall_risk:
                detections.append(Detection("fall_risk", 0.9, x1, y1, x2, y2))
            if result.posture == "slouching":
                detections.append(Detection("posture_slouching", 0.8, x1, y1, x2, y2))
            elif result.posture == "bending":
                detections.append(Detection("posture_bending", 0.8, x1, y1, x2, y2))
            if "raised_hand" in result.gestures:
                detections.append(Detection("gesture_raised_hand", 0.85, x1, y1, x2, y2))

    # Evaluate tracks against zones.
    with get_session() as db_session:
        zones = list_zones(db_session, camera_id=camera_id)
    update_evaluator_zones(camera_id, zones)
    evaluator = get_evaluator(camera_id, zones)
    changes = evaluator.evaluate(tracks)

    # Apply condition changes to incidents.
    incidents = _process_incident_changes(camera_id, changes)

    # Build pose payload keyed by track_id.
    pose_payload: dict[str, dict[str, Any]] = {}
    for track_id, result in pose_by_track.items():
        pose_payload[track_id] = {
            "keypoints": [
                [lm.x, lm.y, lm.z, lm.visibility] if lm else None for lm in result.pose_landmarks
            ],
            "head_yaw": result.head_yaw,
            "head_pitch": result.head_pitch,
            "head_roll": result.head_roll,
            "torso_angle": result.torso_angle,
            "fall_risk": result.fall_risk,
            "posture": result.posture,
            "gestures": result.gestures,
            "bbox": result.person_bbox,
        }

    return {
        "detections": [d.to_dict() for d in detections],
        "tracks": [t.to_dict() for t in tracks],
        "incidents": incidents,
        "person_count": person_count,
        "track_count": len(tracks),
        "incident_count": len(incidents),
        "processing_ms": round((time.perf_counter() - started) * 1000, 2),
        "width": width,
        "height": height,
        "backend": settings.detector_backend,
        "pose": pose_payload,
        "pose_enabled": pose_detector is not None,
        "session_id": session_id,
    }


def _get_default_camera_id() -> str:
    """Return the ID of the default webcam camera, ensuring it exists."""
    with get_session() as db_session:
        camera = ensure_default_camera(db_session)
        return camera.id


def _ensure_camera_and_session(camera_id: str) -> str:
    """Ensure the camera exists and create a new processing session.

    Returns the new session ID.  Runs synchronously; call via run_in_executor.
    """
    with get_session() as db_session:
        ensure_default_camera(db_session)
        # End any previously active session for this camera (reconnect boundary).
        active = get_active_session_for_camera(db_session, camera_id)
        if active is not None:
            end_processing_session(db_session, active.id)
        new_session = create_processing_session(
            db_session, camera_id, reconnect_reason="new_connection"
        )
        return new_session.id


def _end_session(session_id: str | None) -> None:
    """End a processing session.  Runs synchronously; call via run_in_executor."""
    if session_id is None:
        return
    with get_session() as db_session:
        end_processing_session(db_session, session_id)


@router.websocket("/ws/people")
async def webcam_people(websocket: WebSocket) -> None:
    """Process one frame at a time using a separate detector per connection.

    A ProcessingSession is created on connect and ended on disconnect,
    establishing camera/session boundaries required by the product brief.
    Track IDs include camera_id and session_id so tracks from different
    cameras/sessions never collide.
    """
    await websocket.accept()
    # Import lazily to reuse the existing bounded detection thread pool.
    from app.api.routes import _detection_executor

    camera_id = await asyncio.get_running_loop().run_in_executor(
        _detection_executor, _get_default_camera_id
    )
    # Create the processing session immediately on connect (before auth),
    # so track IDs are always available.  Auth only gates the API key in
    # production mode.
    session_id = await asyncio.get_running_loop().run_in_executor(
        _detection_executor, _ensure_camera_and_session, camera_id
    )
    detector = None
    pose_detector = None
    authenticated = settings.demo_mode
    try:
        while True:
            raw = await websocket.receive_text()
            if len(raw) > 3 * MAX_FRAME_BYTES:
                await websocket.close(code=1009, reason="Frame is too large")
                return
            try:
                message = json.loads(raw)
                if not isinstance(message, dict):
                    await websocket.send_json({"error": "Expected a JSON object"})
                    continue
                if not authenticated:
                    key = message.get("api_key", "")
                    if (
                        not settings.api_key
                        or not isinstance(key, str)
                        or not hmac.compare_digest(key.encode(), settings.api_key.encode())
                    ):
                        await websocket.close(code=1008, reason="Invalid or missing API key")
                        return
                    authenticated = True
                encoded = message.get("frame")
                if not isinstance(encoded, str) or not encoded:
                    await websocket.send_json({"error": "Missing image frame"})
                    continue
                if detector is None:
                    detector = create_person_detector()
                if pose_detector is None and settings.pose_enabled:
                    pose_detector = create_pose_detector()
                result = await asyncio.get_running_loop().run_in_executor(
                    _detection_executor,
                    detect_and_track,
                    detector,
                    encoded,
                    camera_id,
                    session_id,
                    pose_detector,
                )
                await websocket.send_json(result)
            except (ValueError, cv2.error) as exc:
                await websocket.send_json({"error": str(exc)})
            except (RuntimeError, OSError, ImportError):
                logger.exception("webcam_detector_unavailable")
                await websocket.send_json(
                    {
                        "error": "Detector unavailable. Check server logs, install "
                        "ultralytics and download the YOLO model before starting "
                        "(pip install -r requirements.txt), "
                        "or set DETECTOR_BACKEND=hog to use the lightweight detector."
                    }
                )
                await websocket.close(code=1011, reason="Detector unavailable")
                return
    except WebSocketDisconnect:
        pass
    finally:
        if pose_detector is not None:
            pose_detector.close()
        await asyncio.get_running_loop().run_in_executor(
            _detection_executor, _end_session, session_id
        )
        # Discard the tracker for this ended session so reconnects
        # start fresh — old sessions never inherit new people.
        tracking_service.remove_tracker(camera_id, session_id)
