"""Phase 3B: delivery worker, claims, retries, reconciliation, and diagnostics.

Uses the fake email provider only.  No network, no real recipients.  Times are driven
by an injected clock so lease expiry and backoff are exact.
"""

from __future__ import annotations

import logging
import random
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from app.config import Settings, settings
from app.database import get_session
from app.models.db import Contractor, Incident, NotificationJob
from app.notifications.content import build_alert
from app.notifications.provider import FakeEmailProvider
from app.notifications.worker import (
    DeliveryWorker,
    ProviderNotConfiguredError,
    _complete,
    backoff_seconds,
    build_provider,
    claim_next,
    delivery_status,
    heartbeat,
    record_provider_event,
    requeue_failed,
)
from app.services.database import create_camera, ensure_default_site
from app.services.frame_processing import apply_zone_changes
from app.services.routing import ContractorFile, sync_contractors
from app.services.zones import create_zone

CAM = "cam_gate"
CAM_B = "cam_yard"
POLY = [[0, 0], [100, 0], [100, 100], [0, 100]]
ADDR_A = "ops@contractor-a.example"
ADDR_B = "ops@contractor-b.example"


class Clock:
    def __init__(self) -> None:
        # Real time, because created_at is written by the database clock.
        self.now = datetime.now(timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


@pytest.fixture
def cfg(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Sending on, fake provider, short timeouts.  Real RTSP sending stays off."""
    return settings.model_copy(
        update={
            "notifications_send_enabled": True,
            "email_provider": "fake",
            "notification_send_timeout_seconds": 2.0,
            "notification_lease_seconds": 30.0,
            "notification_max_attempts": 3,
            "notification_backoff_base_seconds": 10.0,
            "notification_backoff_cap_seconds": 100.0,
            "reporting_timezone": "Africa/Johannesburg",
        }
    )


def _world(
    cam_zones: list[tuple[str, str | None]] | None = None,
    yard_zones: list[tuple[str, str | None]] | None = None,
) -> None:
    """Two cameras, each with its own zones, so two contractors can be routed apart."""
    cam_zones = [("zone-a", "major")] if cam_zones is None else cam_zones
    yard_zones = [("zone-y", "major")] if yard_zones is None else yard_zones
    with get_session() as session:
        ensure_default_site(session)
        create_camera(
            session, camera_id=CAM, name="Gate", source="rtsp (configured)", site_id="site_local"
        )
        create_camera(
            session, camera_id=CAM_B, name="Yard", source="rtsp (configured)", site_id="site_local"
        )
        for camera, zones in ((CAM, cam_zones), (CAM_B, yard_zones)):
            for zone_id, severity in zones:
                zone = create_zone(
                    session, camera_id=camera, zone_id=zone_id, name=f"Zone {zone_id}", polygon=POLY
                )
                zone.incident_severity = severity


def _contractors(*, email_a: str | None = ADDR_A, status_a: str = "active") -> None:
    cfg = ContractorFile.model_validate(
        {
            "contractors": [
                {"contractor_id": "ctr_a", "name": "A", "email": email_a, "status": status_a},
                {"contractor_id": "ctr_b", "name": "B", "email": ADDR_B, "status": "active"},
            ],
            "routes": [
                {"contractor_id": "ctr_a", "scope": "camera", "scope_id": CAM},
                {"contractor_id": "ctr_b", "scope": "camera", "scope_id": CAM_B},
            ],
            "zones": [],
        }
    )
    with get_session() as session:
        sync_contractors(session, cfg)


def _confirm(track: str, zone: str = "zone-a", camera: str = CAM) -> None:
    def change(state: str) -> dict[str, Any]:
        return {
            "camera_id": camera,
            "track_id": track,
            "zone_id": zone,
            "condition_state": state,
            "timestamp": 0.0,
        }

    with get_session() as session:
        apply_zone_changes(
            session,
            camera,
            [change("pending_confirmation"), change("active")],
            source="live_webcam",
        )


def _jobs() -> list[NotificationJob]:
    with get_session() as session:
        rows = session.query(NotificationJob).order_by(NotificationJob.id).all()
        for row in rows:
            session.expunge(row)
        return rows


def _job_for(track: str) -> NotificationJob:
    with get_session() as session:
        incident = session.query(Incident).filter(Incident.track_id == track).one()
        job = (
            session.query(NotificationJob).filter(NotificationJob.incident_id == incident.id).one()
        )
        session.expunge(job)
        return job


def _worker(cfg: Settings, provider: FakeEmailProvider, clock: Clock) -> DeliveryWorker:
    return DeliveryWorker(provider, cfg, now=clock, rng=random.Random(7))  # noqa: S311 - deterministic test jitter


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def provider() -> FakeEmailProvider:
    return FakeEmailProvider()


@pytest.fixture
def one_contractor(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    # Routing reads the global switch when it decides hold or queue.
    monkeypatch.setattr(settings, "notifications_send_enabled", True)
    _world()
    _contractors()


# ----------------------------------------------------------------------
# One alert per confirmed incident
# ----------------------------------------------------------------------
def test_one_alert_per_confirmed_incident_for_minor_and_major(
    cfg: Settings, provider: FakeEmailProvider, clock: Clock
) -> None:
    _world([("zone-minor", "minor"), ("zone-major", "major")])
    _contractors()
    _confirm("t1", zone="zone-minor")
    _confirm("t2", zone="zone-major")
    assert _worker(cfg, provider, clock).drain() == 2
    assert len(provider.messages) == 2
    subjects = sorted(m.subject for m in provider.messages)
    assert subjects[0].startswith("[MAJOR]") and subjects[1].startswith("[MINOR]")
    assert {m.to for m in provider.messages} == {ADDR_A}


def test_dwell_and_repeats_create_no_extra_jobs(
    cfg: Settings, provider: FakeEmailProvider, clock: Clock, one_contractor: None
) -> None:
    def change(state: str) -> dict[str, Any]:
        return {
            "camera_id": CAM,
            "track_id": "t1",
            "zone_id": "zone-a",
            "condition_state": state,
            "timestamp": 0.0,
        }

    with get_session() as session:
        apply_zone_changes(session, CAM, [change("pending_confirmation")], source="live_webcam")
    for _ in range(5):
        with get_session() as session:
            apply_zone_changes(session, CAM, [change("active")], source="live_webcam")
    with get_session() as session:
        apply_zone_changes(session, CAM, [change("ended")], source="live_webcam")
    assert len(_jobs()) == 1
    assert _worker(cfg, provider, clock).drain() == 1
    assert len(provider.messages) == 1


# ----------------------------------------------------------------------
# Claims, leases, and stale results
# ----------------------------------------------------------------------
def test_claim_is_exclusive(cfg: Settings, clock: Clock, one_contractor: None) -> None:
    _confirm("t1")
    first = claim_next(cfg, clock.now)
    second = claim_next(cfg, clock.now)
    assert first is not None and second is None


def test_expired_lease_is_reclaimed_and_stale_result_is_discarded(
    cfg: Settings, clock: Clock, one_contractor: None
) -> None:
    _confirm("t1")
    old = claim_next(cfg, clock.now)
    assert old is not None and not old.ambiguous
    clock.advance(cfg.notification_lease_seconds + 1)
    new = claim_next(cfg, clock.now)
    assert new is not None and new.job_id == old.job_id and new.token != old.token
    # The reclaimed attempt must reconcile first, because the old holder may have sent.
    assert new.ambiguous
    assert new.attempt == 2
    # The old holder reports a result after losing the lease: nothing is written.
    assert _complete(old.job_id, old.token, {"status": "failed"}, clock.now) is False
    assert _job_for("t1").status == "in_progress"


def test_restart_after_send_before_completion_does_not_duplicate(
    cfg: Settings, clock: Clock, provider: FakeEmailProvider, one_contractor: None
) -> None:
    """Worker dies after the provider accepted but before the result was written."""
    _confirm("t1")
    dead = claim_next(cfg, clock.now)
    assert dead is not None
    provider.send(dead.email)  # accepted by the provider; the process is then killed
    assert len(provider.messages) == 1

    clock.advance(cfg.notification_lease_seconds + 1)
    restarted = _worker(cfg, provider, clock)
    assert restarted.drain() == 1
    assert len(provider.messages) == 1  # reconciled, not resent
    job = _job_for("t1")
    assert job.status == "accepted" and job.provider_message_id is not None


def test_completed_job_is_never_claimed_again(
    cfg: Settings, clock: Clock, provider: FakeEmailProvider, one_contractor: None
) -> None:
    _confirm("t1")
    _worker(cfg, provider, clock).drain()
    clock.advance(10_000)
    assert claim_next(cfg, clock.now) is None


# ----------------------------------------------------------------------
# Provider acceptance, lost acknowledgements, and reconciliation
# ----------------------------------------------------------------------
def test_accepted_then_connection_dropped_is_reconciled_not_resent(
    cfg: Settings, clock: Clock, one_contractor: None
) -> None:
    provider = FakeEmailProvider(script=["accept_then_drop"])
    _confirm("t1")
    worker = _worker(cfg, provider, clock)
    worker.drain()
    job = _job_for("t1")
    assert job.status == "retry_wait" and job.last_error_code == "ambiguous_outcome"
    assert len(provider.messages) == 1

    clock.advance(cfg.notification_backoff_cap_seconds + 1)
    worker.drain()
    assert len(provider.attempts) == 1  # no second send call at all
    assert len(provider.messages) == 1
    assert _job_for("t1").status == "accepted"


def test_ambiguous_without_reconcile_support_fails_and_is_not_resent(
    cfg: Settings, clock: Clock, one_contractor: None
) -> None:
    provider = FakeEmailProvider(script=["drop_before_accept"], supports_reconcile=False)
    _confirm("t1")
    _worker(cfg, provider, clock).drain()
    clock.advance(cfg.notification_backoff_cap_seconds + 1)
    assert _worker(cfg, provider, clock).drain() == 0
    job = _job_for("t1")
    assert job.status == "failed" and job.last_error_code == "ambiguous_outcome"
    assert len(provider.attempts) == 1


def test_expired_claim_without_reconcile_support_is_not_resent(
    cfg: Settings, clock: Clock, one_contractor: None
) -> None:
    provider = FakeEmailProvider(supports_reconcile=False)
    _confirm("t1")
    claim_next(cfg, clock.now)  # holder dies before sending
    clock.advance(cfg.notification_lease_seconds + 1)
    _worker(cfg, provider, clock).drain()
    assert provider.attempts == []
    assert _job_for("t1").status == "failed"


def test_send_timeout_is_ambiguous_and_reconciled(
    cfg: Settings, clock: Clock, one_contractor: None
) -> None:
    provider = FakeEmailProvider(script=["block"])
    short = cfg.model_copy(update={"notification_send_timeout_seconds": 0.2})
    _confirm("t1")
    worker = _worker(short, provider, clock)
    try:
        worker.drain()
        assert _job_for("t1").status == "retry_wait"
        # The blocked send finishes late and is accepted.  Reconciliation must see it.
        provider.release.set()
        worker_later = _worker(short, provider, clock)
        clock.advance(cfg.notification_backoff_cap_seconds + 1)
        worker_later.drain()
        assert len(provider.messages) == 1
        assert _job_for("t1").status == "accepted"
    finally:
        provider.release.set()
        worker.close()


# ----------------------------------------------------------------------
# Retries, backoff, and terminal failures
# ----------------------------------------------------------------------
def test_transient_failure_retries_with_bounded_backoff(
    cfg: Settings, clock: Clock, one_contractor: None
) -> None:
    provider = FakeEmailProvider(script=["transient"])
    _confirm("t1")
    _worker(cfg, provider, clock).drain()
    job = _job_for("t1")
    assert job.status == "retry_wait" and job.attempt_count == 1
    wait = (_utc(job.next_attempt_at) - clock.now).total_seconds()
    assert 0 < wait <= cfg.notification_backoff_base_seconds
    assert _worker(cfg, provider, clock).drain() == 0  # not yet due
    clock.advance(wait + 0.1)
    assert _worker(cfg, provider, clock).drain() == 1
    assert _job_for("t1").status == "accepted"


def _utc(value: datetime | None) -> datetime:
    assert value is not None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def test_backoff_is_capped_and_jittered(cfg: Settings) -> None:
    rng = random.Random(1)  # noqa: S311 - deterministic test jitter
    for attempt in range(1, 40):
        delay = backoff_seconds(attempt, cfg, rng)
        assert 0 < delay <= cfg.notification_backoff_cap_seconds


def test_exhausted_retries_are_terminal_until_explicit_requeue(
    cfg: Settings, clock: Clock, one_contractor: None
) -> None:
    provider = FakeEmailProvider(script=["transient"] * cfg.notification_max_attempts)
    _confirm("t1")
    worker = _worker(cfg, provider, clock)
    for _ in range(cfg.notification_max_attempts):
        worker.drain()
        clock.advance(cfg.notification_backoff_cap_seconds + 1)
    job = _job_for("t1")
    assert job.status == "failed" and job.last_error_code == "retries_exhausted"
    assert worker.drain() == 0  # terminal jobs are not retried automatically

    with get_session() as session:
        assert requeue_failed(session, job.id, clock.now) is True
    assert worker.drain() == 1
    assert _job_for("t1").status == "accepted"


def test_permanent_failure_is_terminal_and_incident_stays_for_reports(
    cfg: Settings, clock: Clock, one_contractor: None
) -> None:
    provider = FakeEmailProvider(script=["permanent"])
    _confirm("t1")
    _worker(cfg, provider, clock).drain()
    job = _job_for("t1")
    assert job.status == "failed" and job.last_error_code == "provider_rejected"
    with get_session() as session:
        incident = session.query(Incident).filter(Incident.track_id == "t1").one()
        # The send failed, but the confirmed incident is still there for reports.
        assert incident.routing_status == "assigned"
        assert incident.confirmed_at is not None
        assert incident.contractor_id == "ctr_a"
        assert delivery_status(session, clock.now)["terminal_failures"] == 1


# ----------------------------------------------------------------------
# Restart safety for accepted results, and provider events
# ----------------------------------------------------------------------
def test_delivery_and_bounce_are_recorded_separately_from_acceptance(
    cfg: Settings, clock: Clock, provider: FakeEmailProvider, one_contractor: None
) -> None:
    _confirm("t1")
    _worker(cfg, provider, clock).drain()
    message_id = _job_for("t1").provider_message_id
    assert message_id is not None
    with get_session() as session:
        assert record_provider_event(session, message_id, "delivered", clock.now)
    job = _job_for("t1")
    assert job.status == "accepted" and job.delivered_at is not None and job.bounced_at is None
    with get_session() as session:
        assert record_provider_event(session, message_id, "bounced", clock.now)
    job = _job_for("t1")
    assert job.bounced_at is not None and job.status == "accepted"


# ----------------------------------------------------------------------
# Contractor state, recipient resolution, and isolation
# ----------------------------------------------------------------------
def test_disabled_contractor_suspends_delivery_until_enabled(
    cfg: Settings, clock: Clock, provider: FakeEmailProvider, one_contractor: None
) -> None:
    _confirm("t1")
    _contractors(status_a="disabled")
    assert _worker(cfg, provider, clock).drain() == 0
    assert provider.messages == []
    _contractors(status_a="active")
    assert _worker(cfg, provider, clock).drain() == 1


def test_contact_change_applies_at_delivery_time(
    cfg: Settings, clock: Clock, provider: FakeEmailProvider, one_contractor: None
) -> None:
    _confirm("t1")
    _contractors(email_a="new-ops@contractor-a.example")
    _worker(cfg, provider, clock).drain()
    assert [m.to for m in provider.messages] == ["new-ops@contractor-a.example"]


def test_two_contractors_never_receive_each_others_alerts(
    cfg: Settings, clock: Clock, provider: FakeEmailProvider
) -> None:
    _world()
    _contractors()
    _confirm("t1", zone="zone-a", camera=CAM)
    _confirm("t2", zone="zone-y", camera=CAM_B)
    _worker(cfg, provider, clock).drain()
    assert len(provider.messages) == 2
    routed = {m.to: m.body for m in provider.messages}
    assert "Camera: Gate" in routed[ADDR_A] and "Camera: Yard" not in routed[ADDR_A]
    assert "Camera: Yard" in routed[ADDR_B] and "Camera: Gate" not in routed[ADDR_B]


def test_reassignment_keeps_frozen_contractor_on_existing_incident(
    cfg: Settings, clock: Clock, provider: FakeEmailProvider
) -> None:
    """Route moves to contractor B after confirmation.  The queued job still goes to A."""
    _world()
    _contractors()
    _confirm("t1", zone="zone-a", camera=CAM)
    reassigned = ContractorFile.model_validate(
        {
            "contractors": [
                {"contractor_id": "ctr_a", "name": "A", "email": ADDR_A, "status": "active"},
                {"contractor_id": "ctr_b", "name": "B", "email": ADDR_B, "status": "active"},
            ],
            "routes": [{"contractor_id": "ctr_b", "scope": "camera", "scope_id": CAM}],
            "zones": [],
        }
    )
    with get_session() as session:
        sync_contractors(session, reassigned)
    _worker(cfg, provider, clock).drain()
    assert [m.to for m in provider.messages] == [ADDR_A]


def test_send_disabled_holds_then_releases_when_enabled(
    cfg: Settings,
    clock: Clock,
    provider: FakeEmailProvider,
    one_contractor: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "notifications_send_enabled", False)
    off = cfg.model_copy(update={"notifications_send_enabled": False})
    _confirm("t2", zone="zone-a")
    assert _worker(off, provider, clock).run_once() is False
    assert provider.attempts == []
    held = _job_for("t2")
    assert held.status == "held" and held.hold_reason == "sending_disabled"
    # Switching sending on releases the hold, and the job is sent exactly once.
    monkeypatch.setattr(settings, "notifications_send_enabled", True)
    assert _worker(cfg, provider, clock).drain() == 1
    assert _job_for("t2").status == "accepted"
    assert len(provider.messages) == 1


# ----------------------------------------------------------------------
# A slow provider does not block capture or change incident counts
# ----------------------------------------------------------------------
def test_slow_provider_does_not_block_incident_writes(
    cfg: Settings, clock: Clock, one_contractor: None
) -> None:
    provider = FakeEmailProvider(script=["block"])
    slow = cfg.model_copy(update={"notification_send_timeout_seconds": 30.0})
    _confirm("t1")
    worker = _worker(slow, provider, clock)
    thread = threading.Thread(target=worker.run_once)
    thread.start()
    try:
        # Wait until the send is in flight (no transaction should be open now).
        assert provider.entered.wait(timeout=10), "send never started"
        errors: list[BaseException] = []

        def write() -> None:
            try:
                _confirm("t2")
            except BaseException as exc:  # surfaced to the test below
                errors.append(exc)

        writer = threading.Thread(target=write)
        writer.start()
        writer.join(timeout=10)
        assert not writer.is_alive(), "incident write was blocked by the provider"
        assert errors == [], errors
        with get_session() as session:
            assert session.query(Incident).count() == 2
    finally:
        provider.release.set()
        thread.join(timeout=10)
        worker.close()
    assert len(provider.messages) == 1


# ----------------------------------------------------------------------
# Logs, configuration, and diagnostics
# ----------------------------------------------------------------------
def test_logs_never_contain_recipient_addresses(
    cfg: Settings, clock: Clock, caplog: pytest.LogCaptureFixture, one_contractor: None
) -> None:
    provider = FakeEmailProvider(script=["transient", "accept_then_drop"])
    _confirm("t1")
    caplog.set_level(logging.DEBUG)
    worker = _worker(cfg, provider, clock)
    worker.drain()
    clock.advance(cfg.notification_backoff_cap_seconds + 1)
    worker.drain()
    text = "\n".join(record.getMessage() + str(record.__dict__) for record in caplog.records)
    assert ADDR_A not in text
    assert "contractor-a.example" not in text


def test_alert_text_shows_severity_reference_site_camera_zone_and_outcome(
    clock: Clock, one_contractor: None
) -> None:
    from app.models.db import Camera, Site, Zone

    _confirm("t1")
    with get_session() as session:
        incident = session.query(Incident).one()
        camera = session.get(Camera, CAM)
        zone = session.query(Zone).filter(Zone.zone_id == "zone-a").one()
        site = session.get(Site, camera.site_id)
        subject, body = build_alert(incident, camera, zone, site, "Africa/Johannesburg")
    assert subject.startswith("[MAJOR]") and incident.id in subject
    assert "Confirmed (local time): " in body and "SAST" in body  # Africa/Johannesburg
    assert "Outcome at send time: Active at time of alert" in body
    assert "http" not in body  # no evidence links yet


def test_build_provider_requires_explicit_configuration() -> None:
    with pytest.raises(ProviderNotConfiguredError):
        build_provider(settings.model_copy(update={"email_provider": "none"}))
    assert isinstance(
        build_provider(settings.model_copy(update={"email_provider": "fake"})), FakeEmailProvider
    )


def test_lease_must_outlast_send_timeout() -> None:
    with pytest.raises(ValueError, match="NOTIFICATION_LEASE_SECONDS"):
        Settings(notification_lease_seconds=10, notification_send_timeout_seconds=20)


def test_status_reports_queue_depth_age_failures_routing_and_heartbeat(
    cfg: Settings, clock: Clock, provider: FakeEmailProvider, one_contractor: None
) -> None:
    _confirm("t1")
    clock.advance(120)
    with get_session() as session:
        heartbeat("delivery", 1234, clock.now)
    with get_session() as session:
        status = delivery_status(session, clock.now)
    assert status["queue_depth"] == 1
    assert (
        status["oldest_pending_age_seconds"] is not None
        and status["oldest_pending_age_seconds"] >= 120
    )
    assert status["terminal_failures"] == 0
    assert status["unresolved_routing"] == 0
    assert status["worker_last_seen_age_seconds"] == 0.0
    # Diagnostics never carry addresses or links.
    assert ADDR_A not in repr(status)


def test_unrouted_incident_is_counted_as_unresolved_routing(
    cfg: Settings, clock: Clock, provider: FakeEmailProvider
) -> None:
    _world([("zone-a", None)])  # no severity: recorded but unrouted
    _contractors()
    _confirm("t1")
    with get_session() as session:
        assert delivery_status(session, clock.now)["unresolved_routing"] == 1
    assert _worker(cfg, provider, clock).drain() == 0
    assert provider.messages == []


def test_contractor_without_email_is_not_claimed(
    cfg: Settings, clock: Clock, provider: FakeEmailProvider
) -> None:
    _world()
    _contractors(email_a=None)
    _confirm("t1")
    assert _worker(cfg, provider, clock).drain() == 0
    with get_session() as session:
        assert session.query(Contractor).filter(Contractor.id == "ctr_a").one().email is None


# ----------------------------------------------------------------------
# Worker process loop and command-line diagnostics
# ----------------------------------------------------------------------
def test_run_forever_heartbeats_drains_and_stops(
    cfg: Settings, clock: Clock, provider: FakeEmailProvider, one_contractor: None
) -> None:
    from app.notifications.worker import WORKER_NAME, run_forever

    _confirm("t1")
    worker = _worker(cfg, provider, clock)
    stop = threading.Event()

    run_forever(worker, _StopWhenIdle(stop), cfg)
    assert len(provider.messages) == 1
    with get_session() as session:
        from app.models.db import WorkerHeartbeat

        beat = session.get(WorkerHeartbeat, WORKER_NAME)
        assert beat is not None and beat.pid > 0


class _StopWhenIdle:
    """Event-like object: set once the loop has had one idle pass."""

    def __init__(self, event: threading.Event) -> None:
        self._event = event
        self._checks = 0

    def is_set(self) -> bool:
        self._checks += 1
        return self._checks > 3

    def wait(self, seconds: float) -> bool:
        return True


def test_cli_status_prints_diagnostics_without_addresses(
    cfg: Settings,
    clock: Clock,
    provider: FakeEmailProvider,
    one_contractor: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from app.notifications.worker import main

    _confirm("t1")
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert '"queue_depth"' in out
    assert ADDR_A not in out


def test_cli_retry_requeues_only_failed_jobs(
    cfg: Settings, clock: Clock, one_contractor: None
) -> None:
    from app.notifications.worker import main

    _confirm("t1")
    provider = FakeEmailProvider(script=["permanent"])
    _worker(cfg, provider, clock).drain()
    job = _job_for("t1")
    assert main(["retry", job.id]) == 0
    assert main(["retry", job.id]) == 1  # no longer failed
