"""Reusable frame-processing path shared by webcam, replay, and future RTSP inputs.

A frame's detections are associated into tracks (per camera and session), the
tracks are evaluated against the camera's danger zones, and the resulting
condition changes are applied to persistent incidents.  Callers provide the
detector and the tracker session; this module owns no transport concerns.

``ZoneSession`` holds the per-camera state that outlives one frame:

* observation gaps: when usable observations stop for longer than the allowed
  maximum, open conditions end as ``observation_unavailable`` and a new
  tracking session begins at the next frame;
* geometry: a zone whose reference frame does not match the decoded frame is
  suspended, and its open conditions are interrupted the same way;
* the rule evaluator for the camera.

Time
----
Frame times are optional.  Live callers pass ``None`` so dwell is measured
with the monotonic clock.  Replay callers pass explicit frame timestamps so a
recorded clip produces the same incidents on every run.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.db import Zone, ZoneCondition
from app.models.detector import Detection
from app.models.track import Track
from app.services.geometry import ReferenceFrame, zone_polygon_for_frame
from app.services.routing import (
    DETECTION_TYPE_ZONE_PRESENCE,
    LIVE_SOURCES,
    ROUTING_NOT_APPLICABLE,
    ROUTING_PENDING,
    route_confirmed_incident,
)
from app.services.rules import ZoneRuleEvaluator, get_evaluator
from app.services.tracking import CameraTracker
from app.services.zones import (
    create_incident,
    find_active_incident,
    record_interruption,
    update_incident_condition,
)

REASON_OBSERVATION_GAP = "observation_gap"
REASON_CALIBRATION_CHANGED = "calibration_changed"


def advance_tracks(
    tracker: CameraTracker,
    detections: list[Detection],
    frame_time: float | None = None,
) -> list[Track]:
    """Associate one frame's detections with the tracker's tracks."""
    return tracker.update(detections, frame_time=frame_time)


class ZoneSession:
    """Per-camera zone evaluation state that spans frames.

    Not thread-safe.  Callers that share a session across threads must hold
    their own lock (the live camera worker does).
    """

    def __init__(
        self,
        camera_id: str,
        evaluator: ZoneRuleEvaluator,
        *,
        max_gap_seconds: float | None = None,
    ) -> None:
        self.camera_id = camera_id
        self.evaluator = evaluator
        # None disables gap detection (webcam input is client-driven).
        self.max_gap_seconds = max_gap_seconds
        # Number of tracking sessions started by observation gaps or invalidation.
        self.session_number = 0
        self.last_observation: float | None = None
        # zone primary key -> reason the zone is suspended.
        self._suspended: dict[str, str] = {}

    @property
    def has_open_session(self) -> bool:
        """True while the current tracking session has received observations."""
        return self.last_observation is not None

    def invalidate(self, reason: str, now: float) -> list[dict[str, Any]]:
        """End the current tracking session because observation stopped.

        Open conditions become ``observation_unavailable`` with ``reason``.
        Dwell timers are discarded, so the next session starts clean.  Calling
        this again with no open session returns no changes.
        """
        if self.last_observation is None:
            return []
        gap_start = self.last_observation
        changes = self.evaluator.interrupt(
            reason=reason,
            gap_start=gap_start,
            gap_end=now,
        )
        self.evaluator.clear_session()
        self.session_number += 1
        self.last_observation = None
        return changes

    def observe(self, frame_time: float) -> tuple[bool, list[dict[str, Any]]]:
        """Check the observation gap before a frame is tracked.

        Returns ``(new_session, changes)``.  When ``new_session`` is True the
        caller must start a fresh tracker.  ``changes`` interrupt open
        conditions from the previous session and must be applied.
        """
        if self.max_gap_seconds is None or self.last_observation is None:
            return False, []
        if frame_time - self.last_observation <= self.max_gap_seconds:
            return False, []
        changes = self.invalidate(REASON_OBSERVATION_GAP, frame_time)
        return True, changes

    def evaluate(
        self,
        tracks: list[Track],
        zones: list[Zone],
        frame_time: float | None,
        frame_width: int,
        frame_height: int,
        *,
        require_reference: bool,
        calibration_version: str | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Evaluate one frame and return ``(changes, zone_issues)``.

        ``zone_issues`` lists zones that are not evaluated on this frame, with a
        reason code (``uncalibrated``, ``aspect_mismatch``, ``calibration_changed``).

        ``calibration_version`` is the camera's current calibration.  When it is
        given, a zone validated under a different version is suspended.
        """
        now = frame_time if frame_time is not None else time.perf_counter()
        usable: list[Zone] = []
        polygons: dict[str, list[list[float]]] = {}
        issues: list[dict[str, Any]] = []
        changes: list[dict[str, Any]] = []

        for zone in zones:
            if not zone.active:
                continue
            reference = None
            if zone.reference_width is not None and zone.reference_height is not None:
                reference = ReferenceFrame(int(zone.reference_width), int(zone.reference_height))
            polygon, reason = zone_polygon_for_frame(
                json.loads(zone.polygon_json),
                reference,
                frame_width,
                frame_height,
                require_reference=require_reference,
            )
            if (
                reason is None
                and calibration_version is not None
                and reference is not None
                and zone.calibration_version != calibration_version
            ):
                polygon, reason = None, REASON_CALIBRATION_CHANGED
            prev = self._suspended.get(zone.id)
            if reason is None and polygon is not None:
                usable.append(zone)
                polygons[zone.id] = polygon
                if prev is not None:
                    del self._suspended[zone.id]
                continue

            issues.append({"zone_id": zone.zone_id, "reason": reason})
            if prev != reason:
                # Geometry or calibration changed: interrupt open conditions for this zone only.
                changes.extend(
                    self.evaluator.interrupt(
                        reason=f"geometry_{reason}",
                        gap_start=now,
                        gap_end=None,
                        zone_ids={zone.id},
                    )
                )
                self.evaluator.discard_zone(zone.id)
                self._suspended[zone.id] = reason or "unknown"

        self.evaluator.update_zones(usable, polygons)
        changes.extend(self.evaluator.evaluate(tracks, frame_time=now))
        self.last_observation = now
        return changes, issues


_zone_sessions: dict[str, ZoneSession] = {}


def get_zone_session(camera_id: str, zones: list[Zone]) -> ZoneSession:
    """Return the live (webcam) zone session for a camera, creating it if needed."""
    if camera_id not in _zone_sessions:
        _zone_sessions[camera_id] = ZoneSession(camera_id, get_evaluator(camera_id, zones))
    return _zone_sessions[camera_id]


def apply_zone_changes(
    db_session: Session,
    camera_id: str,
    changes: list[dict[str, Any]],
    *,
    source: str | None = None,
) -> list[dict[str, Any]]:
    """Apply condition changes to incidents and return incident summaries.

    Deduplication: a long violation updates one incident per
    (camera, track, zone) rather than creating a new one per frame.

    ``source`` names where the observations came from (see ``app.services.routing``).
    Only live sources can create notification jobs.  ``None`` (tests, fixtures) and
    replay never alert.  The initial alert is written in this transaction, on the
    first confirmation of an incident.  The caller commits.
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
                incident.source = source
                incident.detection_type = DETECTION_TYPE_ZONE_PRESENCE
                incident.routing_status = (
                    ROUTING_PENDING if source in LIVE_SOURCES else ROUTING_NOT_APPLICABLE
                )
            was_confirmed = incident.confirmed_at is not None
            update_incident_condition(db_session, incident.id, condition_state)
            if (
                condition_state == ZoneCondition.active.value
                and not was_confirmed
                and source in LIVE_SOURCES
            ):
                # First durable confirmation of this incident: one initial alert, same commit.
                route_confirmed_incident(db_session, incident, source)
        elif condition_state == ZoneCondition.observation_unavailable.value:
            # Interruption: not an exit.  Unconfirmed dwell is kept as an
            # observation_unavailable row with confirmed_at unset.
            if incident is not None:
                update_incident_condition(db_session, incident.id, condition_state)
                gap = change.get("gap") or {
                    "start": change["timestamp"],
                    "end": None,
                    "reason": "observation_unavailable",
                }
                record_interruption(
                    db_session,
                    incident.id,
                    {**gap, "clock": gap.get("clock", "monotonic")},
                    datetime.now(timezone.utc),
                )
        elif incident is not None:
            # ended, pending_clearance, and clear all update an existing incident.
            update_incident_condition(
                db_session,
                incident.id,
                condition_state,
                dwell_seconds=change.get("dwell_seconds"),
            )

        if incident is not None:
            incident_summaries.append(incident.to_dict())

    return incident_summaries
