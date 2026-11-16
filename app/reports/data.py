"""Collect one contractor's incidents for one period, and render the CSV and summary.

* An incident counts once, by ``confirmed_at`` in the period and by its frozen
  ``contractor_id``.  Unrouted incidents are never in a contractor report.
* The outcome is the one at read time: confirmed exit, active at generation, or
  observation unavailable (with the reason and observed time where known).
* The alert status is shown but never excludes a row.
* Spreadsheet formula prefixes are neutralised with an apostrophe.
"""

from __future__ import annotations

import csv
import io
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db import Camera, Incident, NotificationJob, Site, Zone
from app.reports.periods import Period

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

CSV_COLUMNS = (
    "incident_reference",
    "confirmed_local",
    "site",
    "camera",
    "zone",
    "severity",
    "latest_outcome",
    "outcome_at_local",
    "observed_seconds",
    "interruption_reason",
    "alert_status",
    "snapshot_utc",
)


def escape_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    if text.startswith(FORMULA_PREFIXES):
        return "'" + text
    return text


def _aware(value: datetime) -> datetime:
    """Stored times are naive UTC on SQLite.  Treat them as UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _local(value: datetime, tz: ZoneInfo) -> str:
    return _aware(value).astimezone(tz).strftime("%Y-%m-%d %H:%M:%S %Z")


def _utc_text(value: datetime) -> str:
    return _aware(value).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Row:
    reference: str
    confirmed_local: str
    site: str
    camera: str
    zone: str
    severity: str
    latest_outcome: str
    outcome_at_local: str
    observed_seconds: float | None
    interruption_reason: str
    alert_status: str
    snapshot_utc: str


@dataclass
class ReportData:
    contractor_id: str
    period: Period
    revision: int
    generated_at: datetime
    snapshot_at: datetime
    rows: list[Row] = field(default_factory=list)
    by_severity: dict[str, int] = field(default_factory=dict)
    by_zone: dict[str, int] = field(default_factory=dict)
    by_outcome: dict[str, int] = field(default_factory=dict)

    @property
    def incident_count(self) -> int:
        return len(self.rows)


def _outcome(incident: Incident) -> tuple[str, datetime | None, str]:
    if incident.ended_at is not None:
        return "confirmed exit", incident.ended_at, ""
    if incident.interrupted_at is not None or incident.condition_state == "observation_unavailable":
        return (
            "observation unavailable",
            incident.interrupted_at or incident.last_observed_at,
            incident.interruption_reason or "",
        )
    return "active at generation", incident.last_observed_at, ""


def _alert_status(job: NotificationJob | None) -> str:
    if job is None:
        return "none"
    if job.status == "failed":
        return f"failed ({job.last_error_code})" if job.last_error_code else "failed"
    return str(job.status)


def collect(
    session: Session,
    contractor_id: str,
    period: Period,
    *,
    revision: int,
    generated_at: datetime,
    snapshot_at: datetime,
    tz: ZoneInfo,
) -> ReportData:
    """Read the period's incidents for one contractor.  Read-only."""
    start = period.start_utc.astimezone(timezone.utc).replace(tzinfo=None)
    end = period.end_utc.astimezone(timezone.utc).replace(tzinfo=None)
    incidents = list(
        session.scalars(
            select(Incident)
            .where(Incident.contractor_id == contractor_id)
            .where(Incident.routing_status == "assigned")
            .where(Incident.confirmed_at >= start)
            .where(Incident.confirmed_at < end)
            .order_by(Incident.confirmed_at, Incident.id)
        )
    )
    data = ReportData(contractor_id, period, revision, generated_at, snapshot_at)
    sev: Counter[str] = Counter()
    zones: Counter[str] = Counter()
    outcomes: Counter[str] = Counter()
    for inc in incidents:
        if inc.confirmed_at is None:  # the range filter already excludes these
            continue
        camera = session.get(Camera, inc.camera_id)
        zone = session.get(Zone, inc.zone_id)
        site = session.get(Site, camera.site_id) if camera and camera.site_id else None
        job = session.scalars(
            select(NotificationJob)
            .where(NotificationJob.incident_id == inc.id)
            .where(NotificationJob.kind == "initial")
        ).first()
        outcome, at, reason = _outcome(inc)
        observed: float | None = None
        if at is not None:
            observed = (_aware(at) - _aware(inc.confirmed_at)).total_seconds()
        severity = inc.severity or ""
        zone_name = zone.name if zone else inc.zone_id
        data.rows.append(
            Row(
                reference=inc.id,
                confirmed_local=_local(inc.confirmed_at, tz),
                site=site.name if site else "",
                camera=camera.name if camera else inc.camera_id,
                zone=zone_name,
                severity=severity,
                latest_outcome=outcome,
                outcome_at_local="" if at is None else _local(at, tz),
                observed_seconds=observed,
                interruption_reason=reason,
                alert_status=_alert_status(job),
                snapshot_utc=_utc_text(snapshot_at),
            )
        )
        sev[severity] += 1
        zones[zone_name] += 1
        outcomes[outcome] += 1
    data.by_severity = dict(sorted(sev.items()))
    data.by_zone = dict(sorted(zones.items()))
    data.by_outcome = dict(sorted(outcomes.items()))
    return data


def to_csv(data: ReportData) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for r in data.rows:
        writer.writerow(
            [
                escape_cell(r.reference),
                escape_cell(r.confirmed_local),
                escape_cell(r.site),
                escape_cell(r.camera),
                escape_cell(r.zone),
                escape_cell(r.severity),
                escape_cell(r.latest_outcome),
                escape_cell(r.outcome_at_local),
                "" if r.observed_seconds is None else f"{r.observed_seconds:.1f}",
                escape_cell(r.interruption_reason),
                escape_cell(r.alert_status),
                escape_cell(r.snapshot_utc),
            ]
        )
    return buf.getvalue().encode("utf-8")


def summary_text(data: ReportData, tz_name: str) -> str:
    p = data.period
    lines = [
        f"Contractor: {data.contractor_id}",
        f"Report: {p.report_type} {p.label} (revision {data.revision})",
        f"Period: {p.local_start.isoformat()} to {p.local_end.isoformat()} "
        f"({tz_name}, end exclusive)",
        f"Generated: {_utc_text(data.generated_at)}",
        f"Outcomes as of: {_utc_text(data.snapshot_at)}",
        "",
    ]
    if data.incident_count == 0:
        lines.append("No incidents were confirmed in this period.")
    else:
        lines.append(f"Incidents: {data.incident_count}")
        lines.append(
            "By severity: "
            + ", ".join(f"{k or 'unknown'} {v}" for k, v in data.by_severity.items())
        )
        lines.append("By zone: " + ", ".join(f"{k} {v}" for k, v in data.by_zone.items()))
        lines.append("By outcome: " + ", ".join(f"{k} {v}" for k, v in data.by_outcome.items()))
    lines.append("")
    lines.append("The attached CSV lists each incident. A failed or held alert does not remove it.")
    return "\n".join(lines) + "\n"
