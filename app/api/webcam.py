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
from app.models.detector import BaseDetector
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


def detect_and_track(
    detector: BaseDetector,
    encoded: str,
    camera_id: str,
    session_id: str,
) -> dict[str, Any]:
    """Decode, detect, track, and evaluate zones for a single frame.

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

    # Track detections into per-camera tracks.
    tracker = tracking_service.get_tracker(camera_id, session_id)
    tracks = tracker.update(detections)

    # Evaluate tracks against zones.
    with get_session() as db_session:
        zones = list_zones(db_session, camera_id=camera_id)
    update_evaluator_zones(camera_id, zones)
    evaluator = get_evaluator(camera_id, zones)
    changes = evaluator.evaluate(tracks)

    # Apply condition changes to incidents.
    incidents = _process_incident_changes(camera_id, changes)

    return {
        "detections": [d.to_dict() for d in detections],
        "tracks": [t.to_dict() for t in tracks],
        "incidents": incidents,
        "person_count": len(detections),
        "track_count": len(tracks),
        "incident_count": len(incidents),
        "processing_ms": round((time.perf_counter() - started) * 1000, 2),
        "width": width,
        "height": height,
        "backend": settings.detector_backend,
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
                result = await asyncio.get_running_loop().run_in_executor(
                    _detection_executor,
                    detect_and_track,
                    detector,
                    encoded,
                    camera_id,
                    session_id,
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
        await asyncio.get_running_loop().run_in_executor(
            _detection_executor, _end_session, session_id
        )
        # Discard the tracker for this ended session so reconnects
        # start fresh — old sessions never inherit new people.
        tracking_service.remove_tracker(camera_id, session_id)
