"""Unit tests for the zones service layer (zone CRUD + incident lifecycle).

Covers Zone CRUD, incident condition lifecycle, review workflow, and
find_active_incident deduplication.
"""

from __future__ import annotations

import json

from app.database import get_session
from app.models.db import IncidentReviewState, ZoneCondition
from app.services.database import ensure_default_camera
from app.services.zones import (
    create_incident,
    create_zone,
    delete_zone,
    ensure_default_site_and_camera,
    find_active_incident,
    get_incident,
    get_zone,
    list_incidents,
    list_zones,
    update_incident_condition,
    update_incident_review,
    update_zone,
)


def _default_camera(session) -> str:
    cam = ensure_default_camera(session)
    return cam.id


def _make_polygon() -> list[list[float]]:
    return [[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]]


# ---------------------------------------------------------------------------
# Zone CRUD
# ---------------------------------------------------------------------------


def test_create_zone() -> None:
    with get_session() as session:
        camera_id = _default_camera(session)
        zone = create_zone(
            session,
            camera_id=camera_id,
            zone_id="zone-1",
            name="Open excavation",
            polygon=_make_polygon(),
            severity="high",
            confirmation_duration_seconds=2.0,
            active=True,
        )
        assert zone.zone_id == "zone-1"
        assert zone.camera_id == camera_id
        assert zone.name == "Open excavation"
        assert json.loads(zone.polygon_json) == _make_polygon()
        assert zone.severity == "high"
        assert zone.confirmation_duration_seconds == 2.0
        assert zone.active is True
        assert zone.version == 1


def test_create_zone_uses_default_confirmation() -> None:
    with get_session() as session:
        camera_id = _default_camera(session)
        zone = create_zone(
            session,
            camera_id=camera_id,
            zone_id="zone-1",
            name="Zone",
            polygon=_make_polygon(),
        )
        assert zone.confirmation_duration_seconds == 2.0  # settings default


def test_get_zone_by_zone_id() -> None:
    with get_session() as session:
        camera_id = _default_camera(session)
        create_zone(
            session,
            camera_id=camera_id,
            zone_id="zone-1",
            name="Zone",
            polygon=_make_polygon(),
        )
        found = get_zone(session, "zone-1")
        assert found is not None
        assert found.zone_id == "zone-1"
        assert found.name == "Zone"

        missing = get_zone(session, "nonexistent")
        assert missing is None


def test_list_zones_all() -> None:
    with get_session() as session:
        camera_id = _default_camera(session)
        create_zone(
            session, camera_id=camera_id, zone_id="zone-1", name="Zone 1", polygon=_make_polygon()
        )
        create_zone(
            session, camera_id=camera_id, zone_id="zone-2", name="Zone 2", polygon=_make_polygon()
        )

        zones = list_zones(session)
        assert len(zones) == 2


def test_list_zones_filtered_by_camera() -> None:
    with get_session() as session:
        camera_id = _default_camera(session)
        # Create a second camera
        from app.services.database import create_camera

        cam2 = create_camera(
            session,
            camera_id="cam_2",
            site_id="site_1",
            name="Camera 2",
            source="/dev/video1",
        )
        create_zone(
            session, camera_id=camera_id, zone_id="zone-1", name="Zone 1", polygon=_make_polygon()
        )
        create_zone(
            session, camera_id=cam2.id, zone_id="zone-2", name="Zone 2", polygon=_make_polygon()
        )

        zones = list_zones(session, camera_id=camera_id)
        assert len(zones) == 1
        assert zones[0].zone_id == "zone-1"


def test_delete_zone() -> None:
    with get_session() as session:
        camera_id = _default_camera(session)
        create_zone(
            session, camera_id=camera_id, zone_id="zone-1", name="Zone", polygon=_make_polygon()
        )

        result = delete_zone(session, "zone-1")
        assert result is True
        assert get_zone(session, "zone-1") is None


def test_delete_missing_zone() -> None:
    with get_session() as session:
        result = delete_zone(session, "nonexistent")
        assert result is False


def test_update_zone() -> None:
    with get_session() as session:
        camera_id = _default_camera(session)
        create_zone(
            session,
            camera_id=camera_id,
            zone_id="zone-1",
            name="Original",
            polygon=_make_polygon(),
        )

        updated = update_zone(
            session,
            "zone-1",
            name="Renamed",
            polygon=[[0.2, 0.2], [0.5, 0.2], [0.5, 0.5], [0.2, 0.5]],
            severity="critical",
            active=False,
        )
        assert updated is not None
        assert updated.name == "Renamed"
        assert updated.severity == "critical"
        assert updated.active is False
        assert updated.version == 2  # bumped from 1

        # Partial update: only name
        updated2 = update_zone(session, "zone-1", name="Partial")
        assert updated2.name == "Partial"
        assert updated2.severity == "critical"  # unchanged
        assert updated2.version == 3


def test_update_missing_zone() -> None:
    with get_session() as session:
        result = update_zone(session, "nonexistent", name="X")
        assert result is None


# ---------------------------------------------------------------------------
# Incident lifecycle
# ---------------------------------------------------------------------------


def test_create_incident() -> None:
    with get_session() as session:
        camera_id = _default_camera(session)
        create_zone(
            session,
            camera_id=camera_id,
            zone_id="zone-1",
            name="Zone",
            polygon=_make_polygon(),
        )
        incident = create_incident(
            session,
            camera_id=camera_id,
            track_id="track-1",
            zone_id="zone-1",
        )
        assert incident.camera_id == camera_id
        assert incident.track_id == "track-1"
        assert incident.zone_id == "zone-1"
        assert incident.condition_state == ZoneCondition.pending_confirmation.value
        assert incident.review_state == IncidentReviewState.new.value
        assert incident.started_at is not None
        assert incident.confirmed_at is None
        assert incident.ended_at is None


def test_get_incident() -> None:
    with get_session() as session:
        camera_id = _default_camera(session)
        create_zone(
            session,
            camera_id=camera_id,
            zone_id="zone-1",
            name="Zone",
            polygon=_make_polygon(),
        )
        incident = create_incident(
            session, camera_id=camera_id, track_id="track-1", zone_id="zone-1"
        )
        found = get_incident(session, incident.id)
        assert found is not None
        assert found.id == incident.id
        assert get_incident(session, "nonexistent") is None


def test_list_incidents_filtered() -> None:
    with get_session() as session:
        camera_id = _default_camera(session)
        create_zone(
            session,
            camera_id=camera_id,
            zone_id="zone-1",
            name="Zone",
            polygon=_make_polygon(),
        )
        create_incident(session, camera_id=camera_id, track_id="track-1", zone_id="zone-1")
        create_incident(session, camera_id=camera_id, track_id="track-2", zone_id="zone-1")

        incidents = list_incidents(session)
        assert len(incidents) == 2

        incidents = list_incidents(
            session, condition_state=ZoneCondition.pending_confirmation.value
        )
        assert len(incidents) == 2

        incidents = list_incidents(session, review_state=IncidentReviewState.new.value)
        assert len(incidents) == 2


def test_update_incident_condition_to_active() -> None:
    with get_session() as session:
        camera_id = _default_camera(session)
        create_zone(
            session,
            camera_id=camera_id,
            zone_id="zone-1",
            name="Zone",
            polygon=_make_polygon(),
        )
        incident = create_incident(
            session, camera_id=camera_id, track_id="track-1", zone_id="zone-1"
        )

        updated = update_incident_condition(session, incident.id, ZoneCondition.active.value)
        assert updated is not None
        assert updated.condition_state == ZoneCondition.active.value
        assert updated.confirmed_at is not None


def test_update_incident_condition_to_ended() -> None:
    with get_session() as session:
        camera_id = _default_camera(session)
        create_zone(
            session,
            camera_id=camera_id,
            zone_id="zone-1",
            name="Zone",
            polygon=_make_polygon(),
        )
        incident = create_incident(
            session, camera_id=camera_id, track_id="track-1", zone_id="zone-1"
        )
        update_incident_condition(session, incident.id, ZoneCondition.active.value)
        update_incident_condition(session, incident.id, ZoneCondition.pending_clearance.value)

        updated = update_incident_condition(session, incident.id, ZoneCondition.ended.value)
        assert updated is not None
        assert updated.condition_state == ZoneCondition.ended.value
        assert updated.ended_at is not None
        assert updated.duration_seconds is not None
        assert updated.duration_seconds > 0


def test_update_incident_review() -> None:
    with get_session() as session:
        camera_id = _default_camera(session)
        create_zone(
            session,
            camera_id=camera_id,
            zone_id="zone-1",
            name="Zone",
            polygon=_make_polygon(),
        )
        incident = create_incident(
            session, camera_id=camera_id, track_id="track-1", zone_id="zone-1"
        )

        updated = update_incident_review(
            session, incident.id, IncidentReviewState.acknowledged.value
        )
        assert updated is not None
        assert updated.review_state == IncidentReviewState.acknowledged.value

        updated = update_incident_review(session, incident.id, IncidentReviewState.closed.value)
        assert updated.review_state == IncidentReviewState.closed.value


def test_update_incident_review_missing() -> None:
    with get_session() as session:
        result = update_incident_review(session, "nonexistent", IncidentReviewState.closed.value)
        assert result is None


def test_find_active_incident() -> None:
    with get_session() as session:
        camera_id = _default_camera(session)
        create_zone(
            session,
            camera_id=camera_id,
            zone_id="zone-1",
            name="Zone",
            polygon=_make_polygon(),
        )

        # No active incident yet
        found = find_active_incident(session, camera_id, "track-1", "zone-1")
        assert found is None

        # Create a pending_confirmation incident
        incident = create_incident(
            session, camera_id=camera_id, track_id="track-1", zone_id="zone-1"
        )
        found = find_active_incident(session, camera_id, "track-1", "zone-1")
        assert found is not None
        assert found.id == incident.id

        # End it
        update_incident_condition(session, incident.id, ZoneCondition.ended.value)
        found = find_active_incident(session, camera_id, "track-1", "zone-1")
        assert found is None


def test_ensure_default_site_and_camera_returns_none_when_empty() -> None:
    with get_session() as session:
        result = ensure_default_site_and_camera(session)
        assert result is None
