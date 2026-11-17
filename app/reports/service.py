"""Generate reports and queue their delivery.

Order for one report: check the run key → read the data → write the summary and CSV
durably → insert the run row and its queued delivery in one transaction.  A crash
before the row leaves only files, and the retry reuses the CSV already on disk.  Nothing
is sent here.  Sending is the report delivery worker's job, behind the same
``notifications_send_enabled`` switch as incident alerts.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import get_session
from app.models.db import Contractor, ReportDelivery, ReportRun
from app.reports.data import collect, summary_text, to_csv
from app.reports.periods import (
    Period,
    ReportType,
    closed_periods_due,
    period_containing,
    scheduled_at,
)
from app.reports.store import artifact_relpath, summary_relpath, write_artifact

logger = logging.getLogger("pyrgos.reports")


@dataclass(frozen=True)
class Generated:
    run_id: str
    contractor_id: str
    period_label: str
    report_type: str
    incident_count: int
    reused: bool
    artifact: Path


def _tz(cfg: Settings) -> ZoneInfo:
    return ZoneInfo(cfg.reporting_timezone)


def _utc_naive(value: datetime) -> datetime:
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def run_id_for(contractor_id: str, period: Period, revision: int) -> str:
    return f"rpt_{contractor_id}_{period.report_type}_{period.label}_r{revision}"


def existing_run(
    session: Session, contractor_id: str, period: Period, revision: int
) -> ReportRun | None:
    return session.scalars(
        select(ReportRun)
        .where(ReportRun.contractor_id == contractor_id)
        .where(ReportRun.report_type == period.report_type)
        .where(ReportRun.period_start == _utc_naive(period.start_utc))
        .where(ReportRun.revision == revision)
    ).first()


def generate(
    contractor_id: str,
    period: Period,
    cfg: Settings,
    root: Path,
    *,
    revision: int = 1,
    now: datetime | None = None,
) -> Generated:
    """Generate one report and queue its delivery.  Reuses an existing run."""
    tz = _tz(cfg)
    now = now or datetime.now(timezone.utc)
    with get_session() as session:
        found = existing_run(session, contractor_id, period, revision)
        if found is not None:
            return Generated(
                found.id,
                contractor_id,
                period.label,
                period.report_type,
                found.incident_count,
                True,
                root / found.artifact_path,
            )
    rel = artifact_relpath(contractor_id, period, revision)
    csv_path = root / rel
    sum_rel = summary_relpath(rel)
    if csv_path.exists():
        # A previous attempt wrote the files and crashed before the row.  Reuse them as they are.
        content = csv_path.read_bytes()
        read_at = datetime.fromtimestamp(csv_path.stat().st_mtime, tz=timezone.utc)
        count = max(0, len(content.decode("utf-8").splitlines()) - 1)
    else:
        read_at = now  # the outcomes are read now, so the snapshot is now
        with get_session() as session:
            data = collect(
                session,
                contractor_id,
                period,
                revision=revision,
                generated_at=now,
                snapshot_at=read_at,
                tz=tz,
            )
        summary = summary_text(data, cfg.reporting_timezone).encode("utf-8")
        content = to_csv(data)
        count = data.incident_count
        # An orphaned summary from an interrupted attempt has no matching CSV; replace it.
        (root / sum_rel).unlink(missing_ok=True)
        write_artifact(root, sum_rel, summary)
    # Durable before the row exists.  Identical bytes are reused, so this also covers the reuse path.
    digest = write_artifact(root, rel, content)
    run_id = run_id_for(contractor_id, period, revision)
    with get_session() as session:
        session.add(
            ReportRun(
                id=run_id,
                contractor_id=contractor_id,
                report_type=period.report_type,
                period_label=period.label,
                period_start=_utc_naive(period.start_utc),
                period_end=_utc_naive(period.end_utc),
                revision=revision,
                status="ready",
                incident_count=count,
                artifact_path=rel.as_posix(),
                artifact_sha256=digest,
                generated_at=_utc_naive(now),
                snapshot_at=_utc_naive(read_at),
            )
        )
        session.add(
            ReportDelivery(
                id=f"rdl_{run_id}",
                report_run_id=run_id,
                contractor_id=contractor_id,
                status="queued",
                attempt_count=0,
                created_at=_utc_naive(now),
                updated_at=_utc_naive(now),
            )
        )
    logger.info(
        "report_generated",
        extra={
            "report_type": period.report_type,
            "period": period.label,
            "revision": revision,
            "incident_count": count,
        },
    )
    return Generated(
        run_id, contractor_id, period.label, period.report_type, count, False, csv_path
    )


def catch_up(
    cfg: Settings,
    root: Path,
    *,
    now: datetime | None = None,
    max_batch: int | None = None,
) -> list[Generated]:
    """Generate every due, closed, missing period for each active contractor, in batches.

    Safe to repeat: existing runs are skipped.  Without a rollout date, nothing runs.
    Disabled contractors get no new reports.
    """
    if not cfg.report_rollout_date:
        return []
    rollout = date.fromisoformat(cfg.report_rollout_date)
    now = now or datetime.now(timezone.utc)
    limit = cfg.report_max_batch if max_batch is None else max_batch
    tz = _tz(cfg)
    with get_session() as session:
        contractor_ids = list(
            session.scalars(
                select(Contractor.id).where(Contractor.status == "active").order_by(Contractor.id)
            )
        )
    done: list[Generated] = []
    for report_type in ("weekly", "monthly"):
        for period in closed_periods_due(
            report_type,  # type: ignore[arg-type]
            now_utc=now,
            rollout=rollout,
            delivery_hour=cfg.report_delivery_hour,
            tz=tz,
        ):
            for cid in contractor_ids:
                if len(done) >= limit:
                    return done
                with get_session() as session:
                    if existing_run(session, cid, period, 1) is not None:
                        continue
                done.append(generate(cid, period, cfg, root, now=now))
    return done


class ReportScheduler:
    """Runs catch-up at startup and then on an interval.  Called from the worker loop."""

    def __init__(
        self,
        cfg: Settings,
        root: Path,
        *,
        clock: Any = time.monotonic,
        wall: Any = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.cfg = cfg
        self.root = root
        self._clock = clock
        self._wall = wall
        self._next_at: float | None = None  # None means due now (startup)

    def tick(self) -> list[Generated]:
        mono = self._clock()
        if self._next_at is not None and mono < self._next_at:
            return []
        self._next_at = mono + self.cfg.report_catchup_interval_seconds
        return catch_up(self.cfg, self.root, now=self._wall())


def preview(
    contractor_id: str,
    report_type: ReportType,
    day: date,
    cfg: Settings,
    *,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    """Build one period locally.  Nothing is stored, nothing is queued, nothing is sent."""
    tz = _tz(cfg)
    period = period_containing(report_type, day, tz)
    now = datetime.now(timezone.utc)
    with get_session() as session:
        data = collect(
            session,
            contractor_id,
            period,
            revision=0,
            generated_at=now,
            snapshot_at=now,
            tz=tz,
        )
    csv_bytes = to_csv(data)
    text = summary_text(data, cfg.reporting_timezone)
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{period.label}-preview.csv").write_bytes(csv_bytes)
        (out_dir / f"{period.label}-preview.txt").write_text(text, encoding="utf-8")
    return {
        "period": period.label,
        "incidents": data.incident_count,
        "summary": text,
        "csv_bytes": len(csv_bytes),
        "scheduled_at": scheduled_at(period, cfg.report_delivery_hour, tz).isoformat(),
    }
