"""Service layer for persistent zone and incident configuration.

Phase 2 Zones and Dwell: provides CRUD for Zone entities (polygonal danger
zones with pixel coordinates in a reference frame) and Incident entities (tracked dwell
events with condition lifecycle + human workflow).  All timestamps are
timezone-aware UTC.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.db import Camera, Incident, IncidentReviewState, Zone, ZoneCondition
from app.services.geometry import ReferenceFrame, validate_polygon, validate_reference_dimensions


def generate_id(prefix: str = "") -> str:
    """Generate a stable unique ID with an optional prefix."""
    return f"{prefix}{uuid.uuid4().hex}" if prefix else uuid.uuid4().hex


# ---------------------------------------------------------------------------
# Zone operations
# ---------------------------------------------------------------------------
def create_zone(
    session: Session,
    camera_id: str,
    zone_id: str,
    name: str,
    polygon: list[list[float]],
    severity: str = "high",
    confirmation_duration_seconds: float | None = None,
    active: bool = True,
    reference_width: int | None = None,
    reference_height: int | None = None,
    calibration_version: str | None = None,
) -> Zone:
    """Create a zone.

    ``polygon`` is in pixels of the reference frame.  Reference dimensions are
    optional but must be given together.  Without them the zone is legacy.
    """
    reference = validate_reference_dimensions(reference_width, reference_height)
    validate_polygon(polygon, reference)
    zone = Zone(
        id=generate_id("zone_"),
        zone_id=zone_id,
        camera_id=camera_id,
        name=name,
        polygon_json=json.dumps(polygon),
        reference_width=reference.width if reference else None,
        reference_height=reference.height if reference else None,
        calibration_version=calibration_version,
        severity=severity,
        confirmation_duration_seconds=(
            confirmation_duration_seconds
            if confirmation_duration_seconds is not None
            else settings.zone_confirmation_seconds
        ),
        active=active,
    )
    session.add(zone)
    session.flush()
    return zone


def get_zone(session: Session, zone_id: str) -> Zone | None:
    return session.execute(select(Zone).where(Zone.zone_id == zone_id)).scalar_one_or_none()


def list_zones(session: Session, camera_id: str | None = None) -> list[Zone]:
    stmt = select(Zone)
    if camera_id is not None:
        stmt = stmt.where(Zone.camera_id == camera_id)
    return list(session.execute(stmt).scalars().all())


def delete_zone(session: Session, zone_id: str) -> bool:
    zone = get_zone(session, zone_id)
    if zone is None:
        return False
    session.delete(zone)
    session.flush()
    return True


def update_zone(
    session: Session,
    zone_id: str,
    *,
    name: str | None = None,
    polygon: list[list[float]] | None = None,
    severity: str | None = None,
    confirmation_duration_seconds: float | None = None,
    active: bool | None = None,
    reference_width: int | None = None,
    reference_height: int | None = None,
    calibration_version: str | None = None,
    revalidate: bool = False,
) -> Zone | None:
    """Update a zone.

    ``revalidate=True`` is the operator's confirmation of the zone under the
    camera's current calibration.  It requires both reference dimensions and sets
    ``calibration_version``.  Without it, a changed calibration leaves the zone
    suspended.
    """
    zone = get_zone(session, zone_id)
    if zone is None:
        return None
    if revalidate and (reference_width is None or reference_height is None):
        raise ValueError("revalidation requires reference_width and reference_height")  # noqa: TRY003
    if reference_width is not None or reference_height is not None:
        # Setting reference dimensions is the operator's confirmation of the
        # frame the polygon was drawn on.  The pair must be complete and the
        # polygon must fit inside it.
        reference: ReferenceFrame | None = validate_reference_dimensions(
            reference_width, reference_height
        )
        effective_polygon = polygon if polygon is not None else json.loads(zone.polygon_json)
        validate_polygon(effective_polygon, reference)
        zone.reference_width = reference.width if reference else None
        zone.reference_height = reference.height if reference else None
    elif polygon is not None and zone.reference_width is not None:
        validate_polygon(
            polygon,
            ReferenceFrame(int(zone.reference_width), int(zone.reference_height or 0)),
        )
    if name is not None:
        zone.name = name
    if polygon is not None:
        zone.polygon_json = json.dumps(polygon)
    if severity is not None:
        zone.severity = severity
    if confirmation_duration_seconds is not None:
        zone.confirmation_duration_seconds = confirmation_duration_seconds
    if active is not None:
        zone.active = active
    if revalidate:
        zone.calibration_version = calibration_version
    zone.version += 1
    session.flush()
    return zone


# ---------------------------------------------------------------------------
# Incident operations
# ---------------------------------------------------------------------------
def create_incident(
    session: Session,
    camera_id: str,
    track_id: str,
    zone_id: str,
) -> Incident:
    incident_id = generate_id("inc_")
    incident = Incident(
        id=incident_id,
        camera_id=camera_id,
        track_id=track_id,
        zone_id=zone_id,
        condition_state=ZoneCondition.pending_confirmation.value,
        review_state=IncidentReviewState.new.value,
        started_at=datetime.now(timezone.utc),
    )
    session.add(incident)
    session.flush()
    return incident


def get_incident(session: Session, incident_id: str) -> Incident | None:
    return session.execute(select(Incident).where(Incident.id == incident_id)).scalar_one_or_none()


def list_incidents(
    session: Session,
    camera_id: str | None = None,
    zone_id: str | None = None,
    condition_state: str | None = None,
    review_state: str | None = None,
) -> list[Incident]:
    stmt = select(Incident)
    if camera_id is not None:
        stmt = stmt.where(Incident.camera_id == camera_id)
    if zone_id is not None:
        stmt = stmt.where(Incident.zone_id == zone_id)
    if condition_state is not None:
        stmt = stmt.where(Incident.condition_state == condition_state)
    if review_state is not None:
        stmt = stmt.where(Incident.review_state == review_state)
    return list(session.execute(stmt.order_by(Incident.started_at.desc())).scalars().all())


def update_incident_condition(
    session: Session,
    incident_id: str,
    condition_state: str,
    dwell_seconds: float | None = None,
) -> Incident | None:
    incident = get_incident(session, incident_id)
    if incident is None:
        return None
    now = datetime.now(timezone.utc)
    incident.condition_state = condition_state
    if condition_state != ZoneCondition.observation_unavailable.value:
        # Usable observation: an interruption does not refresh this timestamp.
        incident.last_observed_at = now

    if condition_state == ZoneCondition.active.value and incident.confirmed_at is None:
        incident.confirmed_at = now
    if condition_state == ZoneCondition.ended.value:
        incident.ended_at = now
        if dwell_seconds is not None:
            incident.duration_seconds = float(dwell_seconds)
        elif incident.started_at:
            # Fallback for callers without a frame clock: wall time.
            # SQLite returns naive datetimes; stored values are UTC.
            started = incident.started_at
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            incident.duration_seconds = (now - started).total_seconds()

    session.flush()
    return incident


def update_incident_review(
    session: Session,
    incident_id: str,
    review_state: str,
) -> Incident | None:
    incident = get_incident(session, incident_id)
    if incident is None:
        return None
    incident.review_state = review_state
    session.flush()
    return incident


def record_coverage_gap(
    session: Session,
    incident_id: str,
    gap: dict[str, Any],
) -> Incident | None:
    """Append an observation interruption to an incident, idempotently.

    The same (start, reason) pair is stored once, so a retried write does not
    duplicate the record.
    """
    incident = get_incident(session, incident_id)
    if incident is None:
        return None
    gaps: list[dict[str, Any]] = (
        json.loads(incident.coverage_gaps) if incident.coverage_gaps else []
    )
    if any(g.get("start") == gap["start"] and g.get("reason") == gap["reason"] for g in gaps):
        return incident
    gaps.append(gap)
    incident.coverage_gaps = json.dumps(gaps)
    session.flush()
    return incident


def record_interruption(
    session: Session,
    incident_id: str,
    gap: dict[str, Any],
    recorded_at: datetime,
) -> Incident | None:
    """Record an observation interruption on an incident, idempotently.

    The gap is appended only once per (start, reason).  The first recording sets
    ``interrupted_at`` and ``interruption_reason``.  A repeated call for the same
    interruption changes nothing.
    """
    incident = get_incident(session, incident_id)
    if incident is None:
        return None
    gaps: list[dict[str, Any]] = (
        json.loads(incident.coverage_gaps) if incident.coverage_gaps else []
    )
    if any(g.get("start") == gap["start"] and g.get("reason") == gap["reason"] for g in gaps):
        return incident
    gaps.append(gap)
    incident.coverage_gaps = json.dumps(gaps)
    incident.interrupted_at = recorded_at
    incident.interruption_reason = str(gap["reason"])[:64]
    session.flush()
    return incident


def reconcile_persisted_incidents(
    session: Session,
    *,
    now: datetime | None = None,
) -> list[str]:
    """Close incidents whose owning tracking session did not survive a restart.

    Called once at startup, before any camera worker runs, so no live session can
    own these incidents.  Each open incident becomes ``observation_unavailable``
    with reason ``service_restart``.  The unobserved interval runs from the last
    usable observation to the restart.  Returns the incident IDs changed.  A second
    call changes nothing, because the incidents are no longer open.
    """
    now = now or datetime.now(timezone.utc)
    open_states = [
        ZoneCondition.pending_confirmation.value,
        ZoneCondition.active.value,
        ZoneCondition.pending_clearance.value,
    ]
    rows = (
        session.execute(select(Incident).where(Incident.condition_state.in_(open_states)))
        .scalars()
        .all()
    )
    changed: list[str] = []
    for incident in rows:
        start = incident.last_observed_at or incident.started_at
        if start is not None and start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        gap = {
            "start": start.isoformat() if start else None,
            "end": now.isoformat(),
            "reason": "service_restart",
            "clock": "utc",
        }
        incident.condition_state = ZoneCondition.observation_unavailable.value
        record_interruption(session, incident.id, gap, now)
        changed.append(incident.id)
    session.flush()
    return changed


def find_active_incident(
    session: Session,
    camera_id: str,
    track_id: str,
    zone_id: str,
) -> Incident | None:
    """Find an active/pending incident for a (camera, track, zone) triple.

    Used for deduplication: a long violation updates one incident rather
    than creating a new one per frame.
    """
    return session.execute(
        select(Incident)
        .where(Incident.camera_id == camera_id)
        .where(Incident.track_id == track_id)
        .where(Incident.zone_id == zone_id)
        .where(
            Incident.condition_state.in_(
                [
                    ZoneCondition.pending_confirmation.value,
                    ZoneCondition.active.value,
                    ZoneCondition.pending_clearance.value,
                ]
            )
        )
        .order_by(Incident.started_at.desc())
        .limit(1)
    ).scalar_one_or_none()


def ensure_default_site_and_camera(session: Session) -> Camera | None:
    """Ensure a default site and webcam camera exist (Phase 0 pattern).

    Returns the default camera if one exists, None otherwise.
    """
    camera = session.execute(select(Camera).limit(1)).scalar_one_or_none()
    if camera is None:
        # Create minimal site+camera using zone service helpers would be circular;
        # caller is responsible.  Return None to signal "create first".
        return None
    return camera
