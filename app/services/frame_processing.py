"""Reusable frame-processing path shared by webcam, replay, and future RTSP inputs.

A frame's detections are associated into tracks (per camera and session), the
tracks are evaluated against the camera's danger zones, and the resulting
condition changes are applied to persistent incidents.  Callers provide the
detector and the tracker session; this module owns no transport concerns.

Time
----
``frame_time`` is optional.  Live callers pass ``None`` so dwell is measured
with the monotonic clock.  Replay callers pass explicit frame timestamps so a
recorded clip produces the same incidents on every run.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models.db import Zone, ZoneCondition
from app.models.detector import Detection
from app.models.track import Track
from app.services.rules import ZoneRuleEvaluator, get_evaluator
from app.services.tracking import CameraTracker
from app.services.zones import create_incident, find_active_incident, update_incident_condition


def advance_tracks(
    tracker: CameraTracker,
    detections: list[Detection],
    frame_time: float | None = None,
) -> list[Track]:
    """Associate one frame's detections with the tracker's tracks."""
    return tracker.update(detections, frame_time=frame_time)


def evaluate_zone_changes(
    camera_id: str,
    tracks: list[Track],
    zones: list[Zone],
    frame_time: float | None = None,
    evaluator: ZoneRuleEvaluator | None = None,
) -> list[dict[str, Any]]:
    """Evaluate tracks against zones and return condition changes.

    Uses the per-camera evaluator registry unless an explicit ``evaluator`` is
    supplied (replay uses a fresh one so repeated runs start from clear state).
    """
    if evaluator is None:
        evaluator = get_evaluator(camera_id, zones)
    evaluator.update_zones(zones)
    return evaluator.evaluate(tracks, frame_time=frame_time)


def apply_zone_changes(
    db_session: Session,
    camera_id: str,
    changes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Apply condition changes to incidents and return incident summaries.

    Deduplication: a long violation updates one incident per
    (camera, track, zone) rather than creating a new one per frame.
    """
    incident_summaries: list[dict[str, Any]] = []
    for change in changes:
        track_id = change["track_id"]
        zone_id = change["zone_id"]
        condition_state = change["condition_state"]

        incident = find_active_incident(db_session, camera_id, track_id, zone_id)

        if condition_state in (
            ZoneCondition.active.value,
            ZoneCondition.pending_confirmation.value,
        ):
            if incident is None:
                incident = create_incident(db_session, camera_id, track_id, zone_id)
            update_incident_condition(db_session, incident.id, condition_state)
        elif incident is not None:
            # ended, pending_clearance, and clear all update an existing incident.
            update_incident_condition(db_session, incident.id, condition_state)

        if incident is not None:
            incident_summaries.append(incident.to_dict())

    return incident_summaries
