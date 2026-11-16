"""Phase 3A: incident severity, contractor routing, and the initial alert job.

These tests drive ``apply_zone_changes`` with real database writes.  Nothing is sent.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from app.config import settings
from app.database import get_session
from app.models.db import Contractor, ContractorRoute, Incident, NotificationJob, Zone
from app.services import frame_processing, routing
from app.services.database import create_camera, ensure_default_site
from app.services.frame_processing import apply_zone_changes
from app.services.routing import (
    ContractorFile,
    RoutingConfigError,
    load_contractor_config,
    recover_unrouted,
    sync_contractors,
)
from app.services.zones import create_zone, record_interruption

CAM = "cam_gate"
POLY = [[0, 0], [100, 0], [100, 100], [0, 100]]


@pytest.fixture
def sending(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sending switched on for the test.  RTSP stays gated unless a test opts in."""
    monkeypatch.setattr(settings, "notifications_send_enabled", True)


def _scene(severity: str | None = "major", zone_id: str = "zone-a") -> None:
    with get_session() as session:
        ensure_default_site(session)
        create_camera(
            session,
            camera_id=CAM,
            name="Gate",
            source="rtsp (configured)",
            site_id="site_local",
        )
        zone = create_zone(session, camera_id=CAM, zone_id=zone_id, name="Zone", polygon=POLY)
        zone.incident_severity = severity


def _contractors(
    *,
    routes: list[dict[str, str]] | None = None,
    email: str | None = "ops@contractor-a.example",
    status: str = "active",
    extra: list[dict[str, Any]] | None = None,
    zones: list[dict[str, str]] | None = None,
) -> ContractorFile:
    contractors = [{"contractor_id": "ctr_a", "name": "A", "email": email, "status": status}]
    contractors += extra or []
    return ContractorFile.model_validate(
        {
            "contractors": contractors,
            "routes": routes
            if routes is not None
            else [{"contractor_id": "ctr_a", "scope": "camera", "scope_id": CAM}],
            "zones": zones or [],
        }
    )


def _sync(cfg: ContractorFile) -> None:
    with get_session() as session:
        sync_contractors(session, cfg)


def _change(state: str, track: str = "t1", zone: str = "zone-a") -> dict[str, Any]:
    return {
        "camera_id": CAM,
        "track_id": track,
        "zone_id": zone,
        "condition_state": state,
        "timestamp": 0.0,
    }


def _apply(changes: list[dict[str, Any]], source: str | None = "live_webcam") -> None:
    with get_session() as session:
        apply_zone_changes(session, CAM, changes, source=source)


def _incidents() -> list[Incident]:
    with get_session() as session:
        rows = session.query(Incident).order_by(Incident.id).all()
        for row in rows:
            session.expunge(row)
        return rows


def _jobs() -> list[NotificationJob]:
    with get_session() as session:
        rows = session.query(NotificationJob).order_by(NotificationJob.id).all()
        for row in rows:
            session.expunge(row)
        return rows


def _counts() -> tuple[int, int]:
    return len(_incidents()), len(_jobs())


# ----------------------------------------------------------------------
# Confirmation writes the incident and exactly one initial job
# ----------------------------------------------------------------------
def test_confirmed_live_incident_writes_incident_and_one_job(sending: None) -> None:
    _scene(severity="major")
    _sync(_contractors())
    _apply([_change("pending_confirmation"), _change("active")])

    (incident,) = _incidents()
    (job,) = _jobs()
    assert incident.severity == "major"
    assert incident.routing_status == "assigned"
    assert incident.contractor_id == "ctr_a"
    assert incident.source == "live_webcam"
    assert incident.detection_type == "zone_presence"
    assert job.incident_id == incident.id
    assert job.kind == "initial"
    assert job.contractor_id == "ctr_a"
    assert job.status == "queued"
    assert job.hold_reason is None


def test_same_event_never_queues_twice(sending: None) -> None:
    _scene()
    _sync(_contractors())
    # Pending dwell, repeated active frames, a clearance, and re-entry before the end.
    _apply([_change("pending_confirmation")])
    _apply([_change("active")])
    _apply([_change("active")])
    _apply([_change("pending_clearance")])
    _apply([_change("active")])
    assert _counts() == (1, 1)


def test_later_visit_gets_its_own_alert(sending: None) -> None:
    _scene()
    _sync(_contractors())
    _apply([_change("pending_confirmation"), _change("active")])
    _apply([_change("pending_clearance"), _change("ended")])
    _apply([_change("pending_confirmation", track="t2"), _change("active", track="t2")])
    incidents = _incidents()
    jobs = _jobs()
    assert len(incidents) == 2
    assert len(jobs) == 2
    assert {j.incident_id for j in jobs} == {i.id for i in incidents}


def test_dwell_replay_and_unsourced_changes_create_no_jobs(sending: None) -> None:
    _scene()
    _sync(_contractors())
    _apply([_change("pending_confirmation")])
    assert _counts() == (1, 0)  # pending dwell only: recorded, no alert
    assert _incidents()[0].routing_status == "pending"

    _apply([_change("active", track="r1")], source="replay")
    replay = next(i for i in _incidents() if i.track_id == "r1")
    assert replay.routing_status == "not_applicable"
    assert replay.source == "replay"

    _apply([_change("active", track="f1")], source=None)  # fixtures and tests
    fixture = next(i for i in _incidents() if i.track_id == "f1")
    assert fixture.routing_status == "not_applicable"
    assert _jobs() == []


def test_alert_is_not_sent_before_confirmation_or_after_exit_only(sending: None) -> None:
    _scene()
    _sync(_contractors())
    _apply([_change("pending_confirmation"), _change("pending_clearance")])
    _apply([_change("ended")])
    assert _counts() == (1, 0)


# ----------------------------------------------------------------------
# Atomicity
# ----------------------------------------------------------------------
def test_failure_before_commit_leaves_neither_incident_nor_job(sending: None) -> None:
    _scene()
    _sync(_contractors())
    with pytest.raises(RuntimeError, match="simulated"), get_session() as session:
        apply_zone_changes(
            session,
            CAM,
            [_change("pending_confirmation"), _change("active")],
            source="live_webcam",
        )
        raise RuntimeError("simulated failure before commit")  # noqa: TRY003
    assert _counts() == (0, 0)

    _apply([_change("pending_confirmation"), _change("active")])  # retry
    assert _counts() == (1, 1)


def test_job_write_failure_rolls_back_the_incident_too(
    sending: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The job is written after the incident.  A failure there must not keep the incident."""
    _scene()
    _sync(_contractors())
    real = routing.route_confirmed_incident

    def route_then_fail(session: Any, incident: Any, source: str) -> None:
        real(session, incident, source)
        raise RuntimeError("job insert failed")  # noqa: TRY003

    monkeypatch.setattr(frame_processing, "route_confirmed_incident", route_then_fail)
    with pytest.raises(RuntimeError, match="job insert failed"):
        _apply([_change("pending_confirmation"), _change("active")])
    assert _counts() == (0, 0)


# ----------------------------------------------------------------------
# Routing failures keep the incident and can be recovered explicitly
# ----------------------------------------------------------------------
def test_missing_route_keeps_incident_and_recovers_explicitly(sending: None) -> None:
    _scene()
    _sync(_contractors(routes=[]))
    _apply([_change("pending_confirmation"), _change("active")])
    (incident,) = _incidents()
    assert incident.routing_status == "unrouted"
    assert incident.routing_detail == "no_route"
    assert incident.contractor_id is None
    assert _jobs() == []

    _sync(_contractors())  # route added
    with get_session() as session:
        result = recover_unrouted(session)
    assert result["recovered"] == [incident.id]
    (incident,) = _incidents()
    assert incident.contractor_id == "ctr_a"
    assert len(_jobs()) == 1

    with get_session() as session:  # a second recovery is a no-op
        assert recover_unrouted(session)["recovered"] == []
    assert len(_jobs()) == 1


def test_missing_severity_is_surfaced_and_recovered(sending: None) -> None:
    _scene(severity=None)
    _sync(_contractors())
    _apply([_change("pending_confirmation"), _change("active")])
    (incident,) = _incidents()
    assert incident.routing_detail == "missing_severity"
    assert incident.severity is None
    assert _jobs() == []

    _sync(_contractors(zones=[{"zone_id": "zone-a", "incident_severity": "minor"}]))
    with get_session() as session:
        recover_unrouted(session)
    (incident,) = _incidents()
    assert incident.severity == "minor"
    assert len(_jobs()) == 1


def test_ambiguous_database_routes_are_reported_not_guessed(sending: None) -> None:
    _scene()
    _sync(_contractors(extra=[{"contractor_id": "ctr_b", "name": "B", "email": "b@example.com"}]))
    with get_session() as session:  # bypass the file validator to model a bad database
        session.add(ContractorRoute(contractor_id="ctr_b", scope="camera", scope_id=CAM))
    _apply([_change("pending_confirmation"), _change("active")])
    (incident,) = _incidents()
    assert incident.routing_detail == "ambiguous_route"
    assert incident.contractor_id is None
    assert _jobs() == []


def test_zone_route_takes_precedence_over_camera_route(sending: None) -> None:
    _scene()
    _sync(
        _contractors(
            routes=[
                {"contractor_id": "ctr_a", "scope": "camera", "scope_id": CAM},
                {"contractor_id": "ctr_b", "scope": "zone", "scope_id": "zone-a"},
            ],
            extra=[{"contractor_id": "ctr_b", "name": "B", "email": "b@example.com"}],
        )
    )
    _apply([_change("pending_confirmation"), _change("active")])
    (incident,) = _incidents()
    assert incident.contractor_id == "ctr_b"


# ----------------------------------------------------------------------
# Contractor state, delivery gates, and contact changes
# ----------------------------------------------------------------------
def test_disabled_contractor_holds_the_job(sending: None) -> None:
    _scene()
    _sync(_contractors(status="disabled"))
    _apply([_change("pending_confirmation"), _change("active")])
    (job,) = _jobs()
    assert job.status == "held"
    assert job.hold_reason == "contractor_disabled"


def test_sending_switch_off_holds_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "notifications_send_enabled", False)
    _scene()
    _sync(_contractors())
    _apply([_change("pending_confirmation"), _change("active")])
    (job,) = _jobs()
    assert (job.status, job.hold_reason) == ("held", "sending_disabled")


def test_rtsp_alerts_stay_held_until_rtsp_delivery_is_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "notifications_send_enabled", True)
    monkeypatch.setattr(settings, "notifications_rtsp_enabled", False)
    _scene()
    _sync(_contractors())
    _apply([_change("pending_confirmation"), _change("active")], source="live_rtsp")
    (job,) = _jobs()
    assert (job.status, job.hold_reason) == ("held", "rtsp_delivery_disabled")


def test_missing_recipient_holds_the_job(sending: None) -> None:
    _scene()
    _sync(_contractors(email=None))
    _apply([_change("pending_confirmation"), _change("active")])
    (job,) = _jobs()
    assert (job.status, job.hold_reason) == ("held", "no_recipient")


def test_reassignment_and_contact_change_never_move_past_incidents(sending: None) -> None:
    _scene()
    _sync(
        _contractors(
            extra=[{"contractor_id": "ctr_b", "name": "B", "email": "b@example.com"}],
        )
    )
    _apply([_change("pending_confirmation"), _change("active")])

    _sync(
        _contractors(
            email="new-ops@contractor-a.example",
            routes=[{"contractor_id": "ctr_b", "scope": "camera", "scope_id": CAM}],
            extra=[{"contractor_id": "ctr_b", "name": "B", "email": "b@example.com"}],
        )
    )
    _apply([_change("pending_confirmation", track="t9"), _change("active", track="t9")])

    old, new = sorted(_incidents(), key=lambda i: i.started_at)
    assert old.contractor_id == "ctr_a"
    assert new.contractor_id == "ctr_b"
    jobs = {j.incident_id: j for j in _jobs()}
    assert jobs[old.id].contractor_id == "ctr_a"
    assert jobs[new.id].contractor_id == "ctr_b"
    with get_session() as session:
        contractor_a = session.get(Contractor, "ctr_a")
        assert contractor_a is not None
        assert contractor_a.email == "new-ops@contractor-a.example"
        assert contractor_a.email_changed_at is not None


def test_disabled_contractor_still_keeps_their_past_assignment(sending: None) -> None:
    _scene()
    _sync(_contractors())
    _apply([_change("pending_confirmation"), _change("active")])
    _sync(_contractors(status="disabled"))
    (incident,) = _incidents()
    assert incident.contractor_id == "ctr_a"  # history intact; delivery suspended


# ----------------------------------------------------------------------
# Interruptions and continuation
# ----------------------------------------------------------------------
def test_reconfirmation_after_an_outage_is_a_new_incident_with_its_own_job(sending: None) -> None:
    _scene()
    _sync(_contractors())
    _apply([_change("pending_confirmation"), _change("active")])
    # Outage: the confirmed incident is interrupted, not exited.
    _apply([_change("observation_unavailable")])
    interrupted = _incidents()[0]
    assert interrupted.condition_state == "observation_unavailable"
    assert interrupted.ended_at is None

    # Feed returns; the new session confirms the same person under a new track id.
    _apply([_change("pending_confirmation", track="t2"), _change("active", track="t2")])
    second = next(i for i in _incidents() if i.track_id == "t2")
    # Gap (b): a different person may have entered during the outage, so the
    # reconfirmation is never treated as a continuation.  It alerts on its own.
    assert second.routing_status == "assigned"
    assert second.continues_incident_id is None
    assert len(_jobs()) == 2


def test_recovery_ignores_legacy_rows_and_old_unrouted_incidents(sending: None) -> None:
    _scene()
    _sync(_contractors(routes=[]))
    _apply([_change("pending_confirmation"), _change("active")])
    with get_session() as session:
        old = session.query(Incident).one()
        old.confirmed_at = datetime.now(timezone.utc) - timedelta(days=3)
        legacy = Incident(
            id="inc_legacy",
            camera_id=CAM,
            track_id="old",
            zone_id="zone-a",
            condition_state="ended",
            review_state="new",
            started_at=datetime.now(timezone.utc),
            confirmed_at=datetime.now(timezone.utc),
            routing_status="legacy",
        )
        session.add(legacy)
    _sync(_contractors())
    with get_session() as session:
        result = recover_unrouted(session, max_age=timedelta(hours=24))
    assert result["recovered"] == []
    assert _jobs() == []


def test_recovery_dry_run_changes_nothing(sending: None) -> None:
    _scene()
    _sync(_contractors(routes=[]))
    _apply([_change("pending_confirmation"), _change("active")])
    _sync(_contractors())
    with get_session() as session:
        result = recover_unrouted(session, dry_run=True)
    assert result["dry_run"] is True
    assert _jobs() == []


# ----------------------------------------------------------------------
# Configuration file
# ----------------------------------------------------------------------
def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "contractors.toml"
    path.write_text(body, encoding="utf-8")
    return path


def test_config_rejects_ambiguous_camera_routes(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
[[contractors]]
contractor_id = "ctr_a"
name = "A"
email = "a@example.com"

[[contractors]]
contractor_id = "ctr_b"
name = "B"
email = "b@example.com"

[[routes]]
contractor_id = "ctr_a"
scope = "camera"
scope_id = "cam_gate"

[[routes]]
contractor_id = "ctr_b"
scope = "camera"
scope_id = "cam_gate"
""",
    )
    with pytest.raises(RoutingConfigError, match="ambiguous"):
        load_contractor_config(path)


def test_config_errors_never_echo_the_value(tmp_path: Path) -> None:
    secret_email = "not-an-address-secret-value"  # noqa: S105 - test value, not a credential
    path = _write(
        tmp_path,
        f"""
[[contractors]]
contractor_id = "ctr_a"
name = "A"
email = "{secret_email}"
""",
    )
    with pytest.raises(RoutingConfigError) as exc:
        load_contractor_config(path)
    assert secret_email not in str(exc.value)
    assert "email" in str(exc.value)


def test_config_rejects_bad_severity_and_unknown_contractor(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
[[contractors]]
contractor_id = "ctr_a"
name = "A"

[[zones]]
zone_id = "zone-a"
incident_severity = "high"
""",
    )
    with pytest.raises(RoutingConfigError):
        load_contractor_config(path)

    path = _write(
        tmp_path,
        """
[[routes]]
contractor_id = "ctr_missing"
scope = "camera"
scope_id = "cam_gate"
""",
    )
    with pytest.raises(RoutingConfigError, match="unknown contractor"):
        load_contractor_config(path)


def test_sync_rejects_unknown_camera_before_writing(tmp_path: Path) -> None:
    _scene()
    cfg = _contractors(routes=[{"contractor_id": "ctr_a", "scope": "camera", "scope_id": "nope"}])
    with pytest.raises(RoutingConfigError, match="unknown id"), get_session() as session:
        sync_contractors(session, cfg)
    with get_session() as session:
        assert session.query(Contractor).count() == 0


def test_sync_reports_zones_not_created_yet_without_failing() -> None:
    _scene()
    cfg = _contractors(zones=[{"zone_id": "zone-later", "incident_severity": "minor"}])
    with get_session() as session:
        report = sync_contractors(session, cfg)
    assert report.pending_zones == ["zone-later"]


def test_phase_3a_zone_severity_is_applied_on_sync() -> None:
    _scene(severity=None)
    _sync(_contractors(zones=[{"zone_id": "zone-a", "incident_severity": "minor"}]))
    with get_session() as session:
        zone = session.query(Zone).filter(Zone.zone_id == "zone-a").one()
        assert zone.incident_severity == "minor"


def test_interruption_helper_still_records_interval() -> None:
    """Regression: the Phase 2 interruption fields are untouched by routing."""
    _scene()
    _apply([_change("pending_confirmation"), _change("active")], source=None)
    with get_session() as session:
        incident = session.query(Incident).one()
        record_interruption(
            session,
            incident.id,
            {"start": 1.0, "end": None, "reason": "feed_read_failed"},
            datetime.now(timezone.utc),
        )
    (incident,) = _incidents()
    assert incident.interruption_reason == "feed_read_failed"


def test_unrouted_visit_is_routed_when_it_reconfirms_after_an_outage(sending: None) -> None:
    """A visit that never alerted (missing severity) is routed normally on reconfirmation."""
    _scene(severity=None)
    _sync(_contractors())
    _apply([_change("pending_confirmation"), _change("active")])
    _apply([_change("observation_unavailable")])
    _sync(_contractors(zones=[{"zone_id": "zone-a", "incident_severity": "major"}]))
    _apply([_change("pending_confirmation", track="t2"), _change("active", track="t2")])
    second = next(i for i in _incidents() if i.track_id == "t2")
    assert second.routing_status == "assigned"
    assert len(_jobs()) == 1
