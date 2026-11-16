"""Phase 3C: contractor weekly and month-end reports (artifacts, catch-up, scheduling).

Incidents are seeded directly.  Routing is covered in test_routing.py.  Local times are
Africa/Johannesburg (UTC+2, no DST) and are stored as UTC.
"""

from __future__ import annotations

import csv
import io
import os
import stat
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from app.config import settings
from app.database import get_session
from app.models.db import Incident, NotificationJob, ReportDelivery, ReportRun
from app.reports.data import CSV_COLUMNS, collect, escape_cell, summary_text, to_csv
from app.reports.periods import closed_periods_due, monthly_period, period_containing, weekly_period
from app.reports.service import ReportScheduler, catch_up, generate, preview
from app.reports.store import artifact_relpath, write_artifact
from app.services.database import create_camera, ensure_default_site
from app.services.routing import ContractorFile, sync_contractors
from app.services.zones import create_zone, get_zone
from sqlalchemy.exc import IntegrityError

TZ = ZoneInfo("Africa/Johannesburg")
CAM = "cam_gate"
CAM_B = "cam_yard"
POLY = [[0, 0], [100, 0], [100, 100], [0, 100]]


def _local(y: int, mo: int, d: int, h: int = 0, mi: int = 0, s: int = 0) -> datetime:
    """A local wall-clock time, as naive UTC (how the database stores it)."""
    return datetime(y, mo, d, h, mi, s, tzinfo=TZ).astimezone(timezone.utc).replace(tzinfo=None)


@pytest.fixture
def rcfg(tmp_path: Path) -> Any:
    return settings.model_copy(
        update={
            "report_rollout_date": "2026-11-02",
            "reporting_timezone": "Africa/Johannesburg",
            "report_delivery_hour": 8,
            "report_dir": str(tmp_path / "reports"),
            "report_max_batch": 50,
            "report_catchup_interval_seconds": 300.0,
        }
    )


def _seed_contractors(email_a: str | None = "a@a.invalid") -> None:
    cfg = ContractorFile.model_validate(
        {
            "contractors": [
                {
                    "contractor_id": "ctr_a",
                    "name": "Contractor A",
                    "email": email_a,
                    "status": "active",
                },
                {
                    "contractor_id": "ctr_b",
                    "name": "Contractor B",
                    "email": "b@b.invalid",
                    "status": "active",
                },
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


@pytest.fixture
def world() -> None:
    """Two cameras, two contractors, and zones with severities."""
    with get_session() as session:
        ensure_default_site(session)
        create_camera(
            session, camera_id=CAM, name="Gate", source="rtsp (configured)", site_id="site_local"
        )
        create_camera(
            session, camera_id=CAM_B, name="Yard", source="rtsp (configured)", site_id="site_local"
        )
        for cam, zid, sev in (
            (CAM, "zone-a", "major"),
            (CAM, "zone-m", "minor"),
            (CAM_B, "zone-y", "major"),
        ):
            zone = create_zone(
                session, camera_id=cam, zone_id=zid, name=f"Zone {zid}", polygon=POLY
            )
            zone.incident_severity = sev
    _seed_contractors()


_seq = [0]


def _incident(
    *,
    contractor: str = "ctr_a",
    camera: str = CAM,
    zone: str = "zone-a",
    confirmed: datetime,
    severity: str = "major",
    ended: datetime | None = None,
    interrupted: datetime | None = None,
    reason: str | None = None,
    routing: str = "assigned",
    job_status: str | None = "accepted",
    job_error: str | None = None,
) -> str:
    _seq[0] += 1
    inc_id = f"inc_{_seq[0]:04d}"
    with get_session() as session:
        zone_pk = get_zone(session, zone)
        assert zone_pk is not None
        session.add(
            Incident(
                id=inc_id,
                camera_id=camera,
                track_id=f"t{_seq[0]}",
                zone_id=zone_pk.id,
                condition_state=(
                    "observation_unavailable" if interrupted else ("ended" if ended else "active")
                ),
                review_state="new",
                started_at=confirmed,
                confirmed_at=confirmed,
                ended_at=ended,
                interrupted_at=interrupted,
                interruption_reason=reason,
                last_observed_at=interrupted or ended or confirmed,
                source="live_webcam",
                severity=severity,
                routing_status=routing,
                contractor_id=contractor if routing == "assigned" else None,
            )
        )
        if job_status is not None and routing == "assigned":
            session.add(
                NotificationJob(
                    id=f"job_{inc_id}",
                    incident_id=inc_id,
                    kind="initial",
                    contractor_id=contractor,
                    status=job_status,
                    last_error_code=job_error,
                )
            )
    return inc_id


def _reports(cid: str) -> list[ReportRun]:
    with get_session() as session:
        rows = session.query(ReportRun).filter(ReportRun.contractor_id == cid).all()
        for r in rows:
            session.expunge(r)
        return rows


def _csv_rows(path: Path) -> list[list[str]]:
    return list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))


# ----------------------------------------------------------------------
# Periods: half-open, local, converted to UTC
# ----------------------------------------------------------------------
def test_weekly_period_is_monday_to_monday_local() -> None:
    p = weekly_period(date(2026, 11, 9), TZ)
    assert p.label == "2026-W46"
    assert p.start_utc == _local(2026, 11, 9).replace(tzinfo=timezone.utc)
    assert p.end_utc == _local(2026, 11, 16).replace(tzinfo=timezone.utc)


def test_weekly_boundaries_are_half_open() -> None:
    before = period_containing("weekly", date(2026, 11, 15), TZ)  # Sunday
    after = period_containing("weekly", date(2026, 11, 16), TZ)  # Monday
    assert before.label == "2026-W46" and after.label == "2026-W47"
    assert _local(2026, 11, 15, 23, 59, 59) < before.end_utc.replace(tzinfo=None)
    assert _local(2026, 11, 16, 0, 0, 0) == after.start_utc.replace(tzinfo=None)


def test_monthly_boundaries_and_december_rollover() -> None:
    oct_ = monthly_period(2026, 10, TZ)
    dec = monthly_period(2026, 12, TZ)
    assert oct_.end_utc == _local(2026, 11, 1).replace(tzinfo=timezone.utc)
    assert dec.end_utc == _local(2027, 1, 1).replace(tzinfo=timezone.utc)


def test_coincident_schedules_are_independent() -> None:
    # 2024-07-01 is a Monday and the 1st.  Both reports are due at 08:00 local.
    before = datetime(2024, 7, 1, 7, 59, tzinfo=TZ).astimezone(timezone.utc)
    at = datetime(2024, 7, 1, 8, 0, tzinfo=TZ).astimezone(timezone.utc)
    kw = {"rollout": date(2024, 5, 1), "delivery_hour": 8, "tz": TZ}
    weekly_before = [p.label for p in closed_periods_due("weekly", now_utc=before, **kw)]
    monthly_before = [p.label for p in closed_periods_due("monthly", now_utc=before, **kw)]
    weekly_at = [p.label for p in closed_periods_due("weekly", now_utc=at, **kw)]
    monthly_at = [p.label for p in closed_periods_due("monthly", now_utc=at, **kw)]
    assert "2024-07" not in monthly_before and "2024-07" not in monthly_at
    assert monthly_before[-1] == "2024-05" and monthly_at[-1] == "2024-06"
    assert weekly_before[-1] == "2024-W25" and weekly_at[-1] == "2024-W26"


def test_no_pre_rollout_period_is_reported() -> None:
    # Rollout on a Wednesday.  The week that started before it is skipped.
    now = datetime(2026, 11, 16, 8, 30, tzinfo=TZ).astimezone(timezone.utc)
    labels = [
        p.label
        for p in closed_periods_due(
            "weekly", now_utc=now, rollout=date(2026, 11, 4), delivery_hour=8, tz=TZ
        )
    ]
    assert labels == ["2026-W46"]


# ----------------------------------------------------------------------
# Contents
# ----------------------------------------------------------------------
def test_incident_on_a_boundary_belongs_to_its_confirmation_period(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    last_sunday = _incident(confirmed=_local(2026, 11, 15, 23, 59, 59))
    first_monday = _incident(confirmed=_local(2026, 11, 16, 0, 0, 0))
    r46 = generate("ctr_a", weekly_period(date(2026, 11, 9), TZ), rcfg, tmp_path)
    r47 = generate("ctr_a", weekly_period(date(2026, 11, 16), TZ), rcfg, tmp_path)
    assert [row[0] for row in _csv_rows(r46.artifact)[1:]] == [last_sunday]
    assert [row[0] for row in _csv_rows(r47.artifact)[1:]] == [first_monday]


def test_incident_spanning_a_boundary_stays_in_its_confirmation_period(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    inc = _incident(confirmed=_local(2026, 11, 15, 23, 58), ended=_local(2026, 11, 16, 0, 5))
    r46 = generate("ctr_a", weekly_period(date(2026, 11, 9), TZ), rcfg, tmp_path)
    r47 = generate("ctr_a", weekly_period(date(2026, 11, 16), TZ), rcfg, tmp_path)
    assert [row[0] for row in _csv_rows(r46.artifact)[1:]] == [inc]
    assert _csv_rows(r47.artifact)[1:] == []


def test_outcomes_are_distinct_and_carry_reason_and_observed_time(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    t = _local(2026, 11, 10, 9, 0)
    _incident(confirmed=t, ended=t + timedelta(minutes=5))
    _incident(confirmed=t + timedelta(hours=1))
    _incident(
        confirmed=t + timedelta(hours=2),
        interrupted=t + timedelta(hours=2, seconds=90),
        reason="feed_stalled",
    )
    r = generate("ctr_a", weekly_period(date(2026, 11, 9), TZ), rcfg, tmp_path)
    rows = _csv_rows(r.artifact)
    header, body = rows[0], rows[1:]
    assert header == list(CSV_COLUMNS)
    outcomes = {row[header.index("latest_outcome")] for row in body}
    assert outcomes == {"confirmed exit", "active at generation", "observation unavailable"}
    unavailable = next(
        row for row in body if row[header.index("latest_outcome")] == "observation unavailable"
    )
    assert unavailable[header.index("interruption_reason")] == "feed_stalled"
    assert float(unavailable[header.index("observed_seconds")]) == 90.0
    exited = next(row for row in body if row[header.index("latest_outcome")] == "confirmed exit")
    assert exited[header.index("observed_seconds")] == "300.0"


def test_failed_and_held_alerts_stay_in_the_report(world: None, rcfg: Any, tmp_path: Path) -> None:
    t = _local(2026, 11, 10, 9, 0)
    failed = _incident(confirmed=t, job_status="failed", job_error="provider_rejected")
    held = _incident(confirmed=t + timedelta(hours=1), job_status="held")
    r = generate("ctr_a", weekly_period(date(2026, 11, 9), TZ), rcfg, tmp_path)
    rows = _csv_rows(r.artifact)
    header = rows[0]
    by_id = {row[0]: row for row in rows[1:]}
    assert set(by_id) == {failed, held}
    assert by_id[failed][header.index("alert_status")] == "failed (provider_rejected)"
    assert by_id[held][header.index("alert_status")] == "held"


def test_zero_incident_report_is_produced_and_says_so(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    p = weekly_period(date(2026, 11, 9), TZ)
    r = generate("ctr_b", p, rcfg, tmp_path)
    assert r.incident_count == 0
    assert _csv_rows(r.artifact) == [list(CSV_COLUMNS)]
    summary = (tmp_path / "ctr_b" / "weekly" / "2026-W46-r1.txt").read_text(encoding="utf-8")
    assert "No incidents were confirmed in this period." in summary


def test_totals_by_severity_zone_and_outcome(world: None, rcfg: Any) -> None:
    t = _local(2026, 11, 10, 9, 0)
    _incident(confirmed=t, severity="major", zone="zone-a")
    _incident(confirmed=t + timedelta(minutes=1), severity="minor", zone="zone-a")
    with get_session() as session:
        data = collect(
            session,
            "ctr_a",
            weekly_period(date(2026, 11, 9), TZ),
            revision=1,
            generated_at=t,
            snapshot_at=t,
            tz=TZ,
        )
    assert data.by_severity == {"major": 1, "minor": 1}
    assert data.by_zone == {"Zone zone-a": 2}
    assert data.by_outcome == {"active at generation": 2}


# ----------------------------------------------------------------------
# Scope: contractor isolation, frozen assignment, unrouted incidents
# ----------------------------------------------------------------------
def test_reports_are_scoped_to_the_frozen_contractor(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    t = _local(2026, 11, 10, 9, 0)
    a = _incident(contractor="ctr_a", camera=CAM, zone="zone-a", confirmed=t)
    b = _incident(contractor="ctr_b", camera=CAM_B, zone="zone-y", confirmed=t)
    ra = generate("ctr_a", weekly_period(date(2026, 11, 9), TZ), rcfg, tmp_path)
    rb = generate("ctr_b", weekly_period(date(2026, 11, 9), TZ), rcfg, tmp_path)
    assert [row[0] for row in _csv_rows(ra.artifact)[1:]] == [a]
    assert [row[0] for row in _csv_rows(rb.artifact)[1:]] == [b]


def test_reassignment_does_not_move_an_incident_into_another_report(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    t = _local(2026, 11, 10, 9, 0)
    inc = _incident(contractor="ctr_a", confirmed=t)
    cfg = ContractorFile.model_validate(
        {
            "contractors": [
                {
                    "contractor_id": "ctr_a",
                    "name": "Contractor A",
                    "email": "a@a.invalid",
                    "status": "active",
                },
                {
                    "contractor_id": "ctr_b",
                    "name": "Contractor B",
                    "email": "b@b.invalid",
                    "status": "active",
                },
            ],
            "routes": [{"contractor_id": "ctr_b", "scope": "camera", "scope_id": CAM}],
            "zones": [],
        }
    )
    with get_session() as session:
        sync_contractors(session, cfg)
    ra = generate("ctr_a", weekly_period(date(2026, 11, 9), TZ), rcfg, tmp_path)
    rb = generate("ctr_b", weekly_period(date(2026, 11, 9), TZ), rcfg, tmp_path)
    assert [row[0] for row in _csv_rows(ra.artifact)[1:]] == [inc]
    assert _csv_rows(rb.artifact)[1:] == []


def test_unrouted_incidents_are_in_no_contractor_report(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    t = _local(2026, 11, 10, 9, 0)
    _incident(routing="unrouted", confirmed=t)
    for cid in ("ctr_a", "ctr_b"):
        assert (
            generate(cid, weekly_period(date(2026, 11, 9), TZ), rcfg, tmp_path).incident_count == 0
        )


# ----------------------------------------------------------------------
# CSV safety
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw", ['=HYPERLINK("http://x")', "+SUM(1)", "-2+3", "@cmd", "\tTAB", "\rCR"]
)
def test_formula_prefixes_are_neutralised(raw: str) -> None:
    assert escape_cell(raw).startswith("'")


def test_plain_text_is_not_altered() -> None:
    assert escape_cell("Gate camera") == "Gate camera"
    assert escape_cell(None) == ""


def test_formula_in_names_is_escaped_in_the_artifact(rcfg: Any, tmp_path: Path) -> None:
    with get_session() as session:
        ensure_default_site(session)
        create_camera(
            session, camera_id=CAM, name="=evil()", source="rtsp (configured)", site_id="site_local"
        )
        create_camera(
            session, camera_id=CAM_B, name="Yard", source="rtsp (configured)", site_id="site_local"
        )
        zone = create_zone(
            session, camera_id=CAM, zone_id="zone-a", name="+cmd|' /c calc'!A0", polygon=POLY
        )
        zone.incident_severity = "major"
    _seed_contractors()
    _incident(confirmed=_local(2026, 11, 10, 9, 0))
    r = generate("ctr_a", weekly_period(date(2026, 11, 9), TZ), rcfg, tmp_path)
    rows = _csv_rows(r.artifact)
    header, row = rows[0], rows[1]
    assert row[header.index("camera")] == "'=evil()"
    assert row[header.index("zone")].startswith("'+cmd")


# ----------------------------------------------------------------------
# Durability, uniqueness, retry, artifact access
# ----------------------------------------------------------------------
def test_generating_twice_reuses_the_same_run_and_artifact(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    _incident(confirmed=_local(2026, 11, 10, 9, 0))
    p = weekly_period(date(2026, 11, 9), TZ)
    first = generate("ctr_a", p, rcfg, tmp_path)
    second = generate("ctr_a", p, rcfg, tmp_path)
    assert second.reused and second.run_id == first.run_id
    assert len(_reports("ctr_a")) == 1


def test_generate_queues_exactly_one_delivery_with_the_run(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    p = weekly_period(date(2026, 11, 9), TZ)
    r = generate("ctr_a", p, rcfg, tmp_path)
    with get_session() as session:
        rows = session.query(ReportDelivery).filter(ReportDelivery.report_run_id == r.run_id).all()
        assert [d.status for d in rows] == ["queued"]


def test_unique_key_rejects_a_duplicate_row(world: None, rcfg: Any, tmp_path: Path) -> None:
    p = weekly_period(date(2026, 11, 9), TZ)
    generate("ctr_a", p, rcfg, tmp_path)
    (run,) = _reports("ctr_a")
    with get_session() as session:
        session.add(
            ReportRun(
                id="dup",
                contractor_id="ctr_a",
                report_type="weekly",
                period_label=run.period_label,
                period_start=run.period_start,
                period_end=run.period_end,
                revision=run.revision,
                status="ready",
                incident_count=0,
                artifact_path="x",
                artifact_sha256="0" * 64,
                generated_at=run.generated_at,
                snapshot_at=run.snapshot_at,
            )
        )
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()


def test_crash_after_files_before_rows_retry_reuses_the_csv(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    _incident(confirmed=_local(2026, 11, 10, 9, 0))
    p = weekly_period(date(2026, 11, 9), TZ)
    first = generate("ctr_a", p, rcfg, tmp_path)
    before = first.artifact.read_bytes()
    with get_session() as session:
        session.query(ReportDelivery).delete()
        session.query(ReportRun).delete()  # crash after the files, before the rows
    again = generate("ctr_a", p, rcfg, tmp_path)
    assert again.artifact.read_bytes() == before
    assert len(_reports("ctr_a")) == 1


def test_crash_retry_reuses_the_artifact_even_after_outcomes_change(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    inc = _incident(confirmed=_local(2026, 11, 10, 9, 0))
    p = weekly_period(date(2026, 11, 9), TZ)
    first = generate("ctr_a", p, rcfg, tmp_path)
    original = first.artifact.read_bytes()
    with get_session() as session:
        session.query(ReportDelivery).delete()
        session.query(ReportRun).delete()
        inc_row = session.get(Incident, inc)
        assert inc_row is not None
        inc_row.ended_at = _local(2026, 11, 10, 9, 5)
        inc_row.condition_state = "ended"
    again = generate("ctr_a", p, rcfg, tmp_path, now=datetime(2026, 11, 17, tzinfo=timezone.utc))
    assert again.artifact.read_bytes() == original
    assert again.incident_count == 1


def test_snapshot_is_the_read_time_not_the_delivery_hour(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    _incident(confirmed=_local(2026, 11, 10, 9, 0))
    read = datetime(2026, 11, 16, 13, 30, tzinfo=timezone.utc)
    r = generate("ctr_a", weekly_period(date(2026, 11, 9), TZ), rcfg, tmp_path, now=read)
    (run,) = _reports("ctr_a")
    assert run.snapshot_at == read.replace(tzinfo=None)
    assert r.artifact.read_bytes().decode("utf-8").count("2026-11-16T13:30:00Z") == 1


def test_artifacts_are_restricted(world: None, rcfg: Any, tmp_path: Path) -> None:
    r = generate("ctr_a", weekly_period(date(2026, 11, 9), TZ), rcfg, tmp_path)
    assert stat.S_IMODE(os.stat(r.artifact).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(r.artifact.parent).st_mode) == 0o700


def test_artifact_is_never_overwritten_with_different_content(tmp_path: Path) -> None:
    p = weekly_period(date(2026, 11, 9), TZ)
    rel = artifact_relpath("ctr_a", p, 1)
    write_artifact(tmp_path, rel, b"original")
    with pytest.raises(FileExistsError):
        write_artifact(tmp_path, rel, b"different")
    assert (tmp_path / rel).read_bytes() == b"original"


# ----------------------------------------------------------------------
# Catch-up, rollout, scheduling, preview
# ----------------------------------------------------------------------
def test_catch_up_generates_closed_periods_once_in_bounded_batches(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    now = datetime(2026, 11, 16, 8, 30, tzinfo=TZ).astimezone(timezone.utc)
    cfg = rcfg.model_copy(update={"report_max_batch": 3})
    first = catch_up(cfg, tmp_path, now=now)
    assert len(first) == 3  # bounded
    rest = catch_up(cfg, tmp_path, now=now)
    again = catch_up(cfg.model_copy(update={"report_max_batch": 50}), tmp_path, now=now)
    total = len([r for r in first + rest + again if not r.reused])
    # Weekly: W45 and W46 for two contractors = 4 new runs.  November is still open.
    assert total == 4
    assert len(_reports("ctr_a")) == 2 and len(_reports("ctr_b")) == 2
    assert catch_up(cfg, tmp_path, now=now) == []


def test_catch_up_is_off_until_a_rollout_date_is_set(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    cfg = rcfg.model_copy(update={"report_rollout_date": ""})
    assert catch_up(cfg, tmp_path, now=datetime(2026, 12, 1, tzinfo=timezone.utc)) == []


def test_zero_incident_contractors_both_get_reports(world: None, rcfg: Any, tmp_path: Path) -> None:
    now = datetime(2026, 11, 16, 8, 30, tzinfo=TZ).astimezone(timezone.utc)
    out = catch_up(rcfg, tmp_path, now=now)
    assert {r.contractor_id for r in out} == {"ctr_a", "ctr_b"}
    assert all(r.incident_count == 0 for r in out)


def test_disabled_contractor_gets_no_new_reports(world: None, rcfg: Any, tmp_path: Path) -> None:
    with get_session() as session:
        from app.models.db import Contractor

        row = session.get(Contractor, "ctr_b")
        assert row is not None
        row.status = "disabled"
    now = datetime(2026, 11, 16, 8, 30, tzinfo=TZ).astimezone(timezone.utc)
    out = catch_up(rcfg, tmp_path, now=now)
    assert {r.contractor_id for r in out} == {"ctr_a"}


def test_monthly_catch_up_runs_on_the_first_at_the_delivery_hour(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    cfg = rcfg.model_copy(update={"report_rollout_date": "2026-09-01"})
    before = datetime(2026, 11, 1, 7, 59, tzinfo=TZ).astimezone(timezone.utc)
    at = datetime(2026, 11, 1, 8, 0, tzinfo=TZ).astimezone(timezone.utc)
    labels_before = {r.period_label for r in catch_up(cfg, tmp_path, now=before, max_batch=100)}
    assert "2026-10" not in labels_before
    labels_at = {r.period_label for r in catch_up(cfg, tmp_path, now=at, max_batch=100)}
    assert "2026-10" in labels_at


def test_scheduler_runs_at_startup_then_on_interval(world: None, rcfg: Any, tmp_path: Path) -> None:
    clock = {"t": 0.0}
    wall = {"t": datetime(2026, 11, 16, 8, 30, tzinfo=TZ).astimezone(timezone.utc)}
    sched = ReportScheduler(rcfg, tmp_path, clock=lambda: clock["t"], wall=lambda: wall["t"])
    assert len(sched.tick()) == 4  # startup
    assert sched.tick() == []  # within the interval
    clock["t"] = 299.0
    assert sched.tick() == []
    clock["t"] = 300.0
    assert sched.tick() == []  # interval passed, but nothing new is due


def test_scheduler_restart_neither_regenerates_nor_duplicates(
    world: None, rcfg: Any, tmp_path: Path
) -> None:
    now = datetime(2026, 11, 16, 8, 30, tzinfo=TZ).astimezone(timezone.utc)
    ReportScheduler(rcfg, tmp_path, clock=lambda: 0.0, wall=lambda: now).tick()
    rows_before = len(_reports("ctr_a")) + len(_reports("ctr_b"))
    restarted = ReportScheduler(rcfg, tmp_path, clock=lambda: 0.0, wall=lambda: now)
    assert restarted.tick() == []
    assert len(_reports("ctr_a")) + len(_reports("ctr_b")) == rows_before


def test_preview_writes_nothing_to_the_database(world: None, rcfg: Any, tmp_path: Path) -> None:
    _incident(confirmed=_local(2026, 11, 10, 9, 0))
    out = tmp_path / "preview"
    result = preview("ctr_a", "weekly", date(2026, 11, 10), rcfg, out_dir=out)
    assert result["incidents"] == 1
    assert (out / "2026-W46-preview.csv").exists()
    assert _reports("ctr_a") == []
    with get_session() as session:
        assert session.query(ReportDelivery).count() == 0
    assert not (tmp_path / "reports").exists()


def test_to_csv_is_utf8_with_header_for_an_empty_period(world: None, rcfg: Any) -> None:
    with get_session() as session:
        data = collect(
            session,
            "ctr_a",
            weekly_period(date(2026, 11, 9), TZ),
            revision=1,
            generated_at=datetime.now(timezone.utc),
            snapshot_at=datetime.now(timezone.utc),
            tz=TZ,
        )
    assert to_csv(data).decode("utf-8").splitlines() == [",".join(CSV_COLUMNS)]
    assert "Outcomes as of" in summary_text(data, "Africa/Johannesburg")
