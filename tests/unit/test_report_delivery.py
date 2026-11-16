"""Phase 3C delivery: report emails through the worker, with the fake provider only.

Covers zero-incident reports, failed incident alerts, restarts, lost acknowledgements,
transient and permanent failures, a slow provider, an abandoned claim, a tampered
artifact, a disabled contractor, and a changed contact.  Times come from an injected
clock.  No network and no real addresses.
"""

# ruff: noqa: F811 - the report fixtures are shared with test_reports.py by import
from __future__ import annotations

import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from app.config import Settings
from app.database import get_session
from app.models.db import Contractor, ReportDelivery
from app.notifications.provider import FakeEmailProvider
from app.notifications.worker import DeliveryWorker, run_forever
from app.reports.delivery import (
    ReportDeliveryWorker,
    claim_next_report,
    report_delivery_status,
    requeue_failed_report,
)
from app.reports.periods import weekly_period
from app.reports.service import ReportScheduler, catch_up, generate

from tests.unit.test_reports import (  # noqa: F401 - fixtures and helpers
    CAM,
    CAM_B,
    _incident,
    _local,
    _seed_contractors,
    rcfg,
    world,
)

TZ = ZoneInfo("Africa/Johannesburg")
NOW = datetime(2026, 11, 16, 8, 30, tzinfo=TZ).astimezone(timezone.utc)
ADDR_A = "a@a.invalid"
ADDR_B = "b@b.invalid"


class Clock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


@pytest.fixture
def send_cfg(rcfg: Settings) -> Settings:
    return rcfg.model_copy(
        update={
            "notifications_send_enabled": True,
            "email_provider": "fake",
            "notification_send_timeout_seconds": 0.5,
            "notification_lease_seconds": 30.0,
            "notification_max_attempts": 3,
            "notification_backoff_base_seconds": 10.0,
            "notification_backoff_cap_seconds": 100.0,
        }
    )


@pytest.fixture
def clock() -> Clock:
    return Clock(NOW)


def _worker(
    provider: FakeEmailProvider, cfg: Settings, root: Path, clock: Clock
) -> ReportDeliveryWorker:
    return ReportDeliveryWorker(provider, root, cfg, now=clock)


def _deliveries() -> list[dict[str, Any]]:
    with get_session() as session:
        rows = session.query(ReportDelivery).all()
        return [
            {
                "id": d.id,
                "run": d.report_run_id,
                "status": d.status,
                "attempts": d.attempt_count,
                "error": d.last_error_code,
                "contractor": d.contractor_id,
            }
            for d in rows
        ]


def _catch_up(cfg: Settings, root: Path, when: datetime = NOW) -> None:
    catch_up(cfg, root, now=when)


# ----------------------------------------------------------------------
def test_zero_incident_reports_are_sent_to_each_active_recipient(
    world: None, send_cfg: Settings, tmp_path: Path, clock: Clock
) -> None:
    _catch_up(send_cfg, tmp_path)
    provider = FakeEmailProvider()
    _worker(provider, send_cfg, tmp_path, clock).drain()
    assert len(provider.messages) == 4  # two contractors, weeks W45 and W46
    assert {m.to for m in provider.messages} == {ADDR_A, ADDR_B}
    for m in provider.messages:
        assert "No incidents were confirmed in this period." in m.body
        (att,) = m.attachments
        assert att.content_type.startswith("text/csv")
        assert att.data.decode("utf-8").splitlines() == [
            "incident_reference,confirmed_local,site,camera,zone,severity,latest_outcome,"
            "outcome_at_local,observed_seconds,interruption_reason,alert_status,snapshot_utc"
        ]
    assert {d["status"] for d in _deliveries()} == {"accepted"}


def test_failed_incident_alert_does_not_block_or_remove_the_report(
    world: None, send_cfg: Settings, tmp_path: Path, clock: Clock
) -> None:
    t = _local(2026, 11, 10, 9, 0)
    inc = _incident(confirmed=t, job_status="failed", job_error="provider_rejected")
    _catch_up(send_cfg, tmp_path)
    provider = FakeEmailProvider()
    _worker(provider, send_cfg, tmp_path, clock).drain()
    (msg,) = [m for m in provider.messages if m.to == ADDR_A and "W46" in m.subject]
    csv_text = msg.attachments[0].data.decode("utf-8")
    assert inc in csv_text and "failed (provider_rejected)" in csv_text
    assert "Incidents: 1" in msg.body


def test_each_contractor_gets_only_its_own_incidents(
    world: None, send_cfg: Settings, tmp_path: Path, clock: Clock
) -> None:
    t = _local(2026, 11, 10, 9, 0)
    a = _incident(contractor="ctr_a", camera=CAM, zone="zone-a", confirmed=t)
    b = _incident(contractor="ctr_b", camera=CAM_B, zone="zone-y", confirmed=t)
    _catch_up(send_cfg, tmp_path)
    provider = FakeEmailProvider()
    _worker(provider, send_cfg, tmp_path, clock).drain()
    w46 = [m for m in provider.messages if "W46" in m.subject]
    by_to = {m.to: m.attachments[0].data.decode("utf-8") for m in w46}
    assert a in by_to[ADDR_A] and b not in by_to[ADDR_A]
    assert b in by_to[ADDR_B] and a not in by_to[ADDR_B]


def test_restart_neither_regenerates_nor_resends(
    world: None, send_cfg: Settings, tmp_path: Path, clock: Clock
) -> None:
    _catch_up(send_cfg, tmp_path)
    provider = FakeEmailProvider()
    _worker(provider, send_cfg, tmp_path, clock).drain()
    sent_before = len(provider.messages)
    runs_before = sorted(d["run"] for d in _deliveries())
    # Restart: new scheduler and worker, same provider account, same stored state.
    sched = ReportScheduler(send_cfg, tmp_path, clock=lambda: 0.0, wall=lambda: NOW)
    assert sched.tick() == []
    restarted = _worker(provider, send_cfg, tmp_path, clock)
    assert restarted.drain() == 0
    assert len(provider.messages) == sent_before
    assert sorted(d["run"] for d in _deliveries()) == runs_before


def test_lost_acknowledgement_is_reconciled_not_resent(
    world: None, send_cfg: Settings, tmp_path: Path, clock: Clock
) -> None:
    _catch_up(send_cfg, tmp_path)
    provider = FakeEmailProvider(script=["accept_then_drop"])
    worker = _worker(provider, send_cfg, tmp_path, clock)
    worker.run_once()  # sent, then the acknowledgement was lost
    clock.advance(3600)
    worker.drain()
    keys = [m.idempotency_key for m in provider.messages]
    assert len(keys) == len(set(keys))  # one accepted message per delivery
    assert len(provider.attempts) == len(provider.messages)  # reconciled, not resent
    assert {d["status"] for d in _deliveries()} == {"accepted"}


def test_transient_failures_back_off_then_succeed(
    world: None, send_cfg: Settings, tmp_path: Path, clock: Clock
) -> None:
    _catch_up(send_cfg, tmp_path)
    provider = FakeEmailProvider(script=["transient", "transient"])
    worker = _worker(provider, send_cfg, tmp_path, clock)
    worker.run_once()
    assert {d["status"] for d in _deliveries()} == {"retry_wait", "queued"}
    worker.run_once()
    clock.advance(3600)
    worker.drain()
    assert {d["status"] for d in _deliveries()} == {"accepted"}
    assert len(provider.attempts) == 6  # two transient failures, then four accepted sends
    assert len(provider.messages) == 4


def test_permanent_failure_is_terminal_until_an_explicit_retry(
    world: None, send_cfg: Settings, tmp_path: Path, clock: Clock
) -> None:
    _catch_up(send_cfg, tmp_path)
    provider = FakeEmailProvider(script=["permanent"])
    worker = _worker(provider, send_cfg, tmp_path, clock)
    worker.run_once()
    failed = [d for d in _deliveries() if d["status"] == "failed"]
    assert len(failed) == 1 and failed[0]["error"] == "provider_rejected"
    clock.advance(3600)
    worker.drain()
    assert len([d for d in _deliveries() if d["status"] == "failed"]) == 1  # not retried
    with get_session() as session:
        assert requeue_failed_report(session, failed[0]["id"], clock())
    worker.drain()
    assert len([d for d in _deliveries() if d["status"] == "accepted"]) == 4


def test_exhausted_retries_become_terminal(
    world: None, send_cfg: Settings, tmp_path: Path, clock: Clock
) -> None:
    _catch_up(send_cfg, tmp_path)
    provider = FakeEmailProvider(script=["transient"] * 3)
    worker = _worker(provider, send_cfg, tmp_path, clock)
    for _ in range(3):  # the same delivery is first in line each time, so it is the one that fails
        worker.run_once()
        clock.advance(3600)
    failed = [d for d in _deliveries() if d["status"] == "failed"]
    assert len(failed) == 1 and failed[0]["error"] == "retries_exhausted"


def test_slow_provider_is_bounded_and_its_late_send_is_not_repeated(
    world: None, send_cfg: Settings, tmp_path: Path, clock: Clock
) -> None:
    _catch_up(send_cfg, tmp_path)
    provider = FakeEmailProvider(script=["block"])
    worker = _worker(provider, send_cfg, tmp_path, clock)
    worker.run_once()  # times out while the provider is still busy
    assert provider.entered.wait(2.0)
    assert [d["status"] for d in _deliveries()].count("retry_wait") == 1
    provider.release.set()  # the slow send completes after we stopped waiting
    for _ in range(50):
        if provider.messages:
            break
        threading.Event().wait(0.02)
    clock.advance(3600)
    worker.drain()
    assert len(provider.messages) == len({m.idempotency_key for m in provider.messages})
    assert {d["status"] for d in _deliveries()} == {"accepted"}


def test_abandoned_claim_is_recovered_after_a_crash(
    world: None, send_cfg: Settings, tmp_path: Path, clock: Clock
) -> None:
    _catch_up(send_cfg, tmp_path)
    claim_next_report(send_cfg, tmp_path, clock())  # a worker claims, then dies
    provider = FakeEmailProvider()
    clock.advance(3600)  # its lease expires
    _worker(provider, send_cfg, tmp_path, clock).drain()
    keys = [m.idempotency_key for m in provider.messages]
    assert len(keys) == len(set(keys)) == 4
    assert {d["status"] for d in _deliveries()} == {"accepted"}


def test_a_tampered_artifact_is_never_sent(
    world: None, send_cfg: Settings, tmp_path: Path, clock: Clock
) -> None:
    _incident(confirmed=_local(2026, 11, 10, 9, 0))
    generate("ctr_a", weekly_period(date(2026, 11, 9), TZ), send_cfg, tmp_path)
    csv_file = next(tmp_path.rglob("ctr_a/weekly/2026-W46-r1.csv"))
    csv_file.write_bytes(b"incident_reference\nforged\n")
    provider = FakeEmailProvider()
    _worker(provider, send_cfg, tmp_path, clock).drain()
    assert all(m.to != ADDR_A for m in provider.attempts)
    statuses = {d["contractor"]: (d["status"], d["error"]) for d in _deliveries()}
    assert statuses["ctr_a"] == ("failed", "artifact_mismatch")


def test_disabled_contractor_suspends_delivery_then_resumes(
    world: None, send_cfg: Settings, tmp_path: Path, clock: Clock
) -> None:
    _catch_up(send_cfg, tmp_path)
    with get_session() as session:
        session.get(Contractor, "ctr_a").status = "disabled"  # type: ignore[union-attr]
    provider = FakeEmailProvider()
    worker = _worker(provider, send_cfg, tmp_path, clock)
    worker.drain()
    assert {m.to for m in provider.attempts} == {ADDR_B}
    with get_session() as session:
        session.get(Contractor, "ctr_a").status = "active"  # type: ignore[union-attr]
    worker.drain()
    assert {m.to for m in provider.messages} == {ADDR_A, ADDR_B}


def test_changed_contact_applies_at_send_time(
    world: None, send_cfg: Settings, tmp_path: Path, clock: Clock
) -> None:
    _catch_up(send_cfg, tmp_path)
    with get_session() as session:
        session.get(Contractor, "ctr_a").email = "new@a.invalid"  # type: ignore[union-attr]
    provider = FakeEmailProvider()
    _worker(provider, send_cfg, tmp_path, clock).drain()
    assert "new@a.invalid" in {m.to for m in provider.messages}
    assert ADDR_A not in {m.to for m in provider.messages}


def test_sending_is_off_by_default(
    world: None, rcfg: Settings, tmp_path: Path, clock: Clock
) -> None:
    _catch_up(rcfg, tmp_path)
    provider = FakeEmailProvider()
    assert ReportDeliveryWorker(provider, tmp_path, rcfg, now=clock).drain() == 0
    assert provider.attempts == []
    with get_session() as session:
        assert set(report_delivery_status(session)) == {"queued"}


def test_worker_loop_runs_catch_up_and_report_sends_together(
    world: None, send_cfg: Settings, tmp_path: Path
) -> None:
    provider = FakeEmailProvider()
    worker = DeliveryWorker(provider, send_cfg)
    reports = ReportDeliveryWorker(provider, tmp_path, send_cfg, now=lambda: NOW)
    sched = ReportScheduler(send_cfg, tmp_path, clock=lambda: 0.0, wall=lambda: NOW)

    class StopAfter:  # the loop runs until is_set() has been asked enough times
        def __init__(self, n: int) -> None:
            self.n = n

        def is_set(self) -> bool:
            self.n -= 1
            return self.n < 0

        def wait(self, _timeout: float) -> bool:
            return True

    run_forever(
        worker,
        StopAfter(8),
        send_cfg,
        extra_steps=[reports.run_once],
        ticks=[lambda: sched.tick()],
    )
    assert len(provider.messages) == 4
    assert len({m.idempotency_key for m in provider.messages}) == 4


def test_monthly_report_is_sent_on_the_first_at_the_delivery_hour(
    world: None, send_cfg: Settings, tmp_path: Path
) -> None:
    cfg = send_cfg.model_copy(update={"report_rollout_date": "2026-09-01"})
    before = datetime(2026, 11, 1, 7, 59, tzinfo=TZ).astimezone(timezone.utc)
    at = datetime(2026, 11, 1, 8, 0, tzinfo=TZ).astimezone(timezone.utc)
    clock = Clock(before)
    provider = FakeEmailProvider()
    worker = ReportDeliveryWorker(provider, tmp_path, cfg, now=clock)
    _catch_up(cfg, tmp_path, before)
    worker.drain()
    assert not any("2026-10" in m.subject for m in provider.messages)  # not yet due
    clock.now = at
    _catch_up(cfg, tmp_path, at)
    worker.drain()
    october = [m for m in provider.messages if "Monthly report 2026-10" in m.subject]
    assert {m.to for m in october} == {ADDR_A, ADDR_B}  # zero-incident monthly reports, both
    # Weekly reports sent earlier are not sent again.
    keys = [m.idempotency_key for m in provider.messages]
    assert len(keys) == len(set(keys))
