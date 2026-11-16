"""Incident severity, contractor routing, and initial notification jobs (Phase 3A).

A confirmed live incident is classified and routed in the same transaction that
records it.  The incident row and its single ``initial`` notification job are written
together, so either both exist or neither does.  Nothing here sends mail.  The
delivery worker (Phase 3B) drains the jobs.

Routing never discards an incident.  When the severity or contractor cannot be
determined, the incident stays recorded with ``routing_status = 'unrouted'`` and a
``routing_detail`` code.  ``recover_unrouted`` completes such incidents later.

Precedence for a route: zone, then camera, then site.  Two contractors on the same
scope key are ambiguous, and the configuration loader rejects them.

Command line (no network access, no sends)::

    python -m app.services.routing validate --file contractors.toml
    python -m app.services.routing sync --file contractors.toml
    python -m app.services.routing status
    python -m app.services.routing recover [--camera ID] [--max-age-hours 24] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.db import (
    Camera,
    Contractor,
    ContractorRoute,
    Incident,
    NotificationJob,
    Site,
    Zone,
    ZoneCondition,
)

SOURCE_LIVE_RTSP = "live_rtsp"
SOURCE_LIVE_WEBCAM = "live_webcam"
SOURCE_REPLAY = "replay"
LIVE_SOURCES = frozenset({SOURCE_LIVE_RTSP, SOURCE_LIVE_WEBCAM})

SEVERITIES = ("minor", "major")
SCOPES = ("zone", "camera", "site")
CONTRACTOR_STATUSES = ("active", "disabled")
DETECTION_TYPE_ZONE_PRESENCE = "zone_presence"
JOB_KIND_INITIAL = "initial"

ROUTING_PENDING = "pending"  # live, not yet confirmed
ROUTING_ASSIGNED = "assigned"  # contractor frozen; job exists (possibly held)
ROUTING_UNROUTED = "unrouted"  # could not be assigned; see routing_detail
ROUTING_CONTINUATION = "continuation"  # same interrupted visit; no new alert
ROUTING_NOT_APPLICABLE = "not_applicable"  # replay, fixtures, synthetic sources
ROUTING_LEGACY = "legacy"  # predates Phase 3; never alerted

DETAIL_NO_ROUTE = "no_route"
DETAIL_AMBIGUOUS_ROUTE = "ambiguous_route"
DETAIL_MISSING_SEVERITY = "missing_severity"

HOLD_SENDING_DISABLED = "sending_disabled"
HOLD_RTSP_DISABLED = "rtsp_delivery_disabled"
HOLD_CONTRACTOR_DISABLED = "contractor_disabled"
HOLD_NO_RECIPIENT = "no_recipient"

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class RoutingConfigError(ValueError):
    """Invalid contractor configuration.  Messages name fields, never values."""


# ----------------------------------------------------------------------
# Configuration file
# ----------------------------------------------------------------------
class ContractorEntry(BaseModel):
    contractor_id: str
    name: str = Field(min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    status: str = "active"

    @field_validator("contractor_id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not _ID.match(value):
            raise ValueError("contractor_id has an invalid format")  # noqa: TRY003
        return value

    @field_validator("email")
    @classmethod
    def _email(cls, value: str | None) -> str | None:
        if value is not None and not _EMAIL.match(value):
            raise ValueError("email is not a valid address")  # noqa: TRY003
        return value

    @field_validator("status")
    @classmethod
    def _status(cls, value: str) -> str:
        if value not in CONTRACTOR_STATUSES:
            raise ValueError("status must be active or disabled")  # noqa: TRY003
        return value


class RouteEntry(BaseModel):
    contractor_id: str
    scope: str
    scope_id: str = Field(min_length=1, max_length=64)

    @field_validator("scope")
    @classmethod
    def _scope(cls, value: str) -> str:
        if value not in SCOPES:
            raise ValueError("scope must be zone, camera, or site")  # noqa: TRY003
        return value


class ZoneSeverityEntry(BaseModel):
    zone_id: str = Field(min_length=1, max_length=64)
    incident_severity: str

    @field_validator("incident_severity")
    @classmethod
    def _severity(cls, value: str) -> str:
        if value not in SEVERITIES:
            raise ValueError("incident_severity must be minor or major")  # noqa: TRY003
        return value


class ContractorFile(BaseModel):
    contractors: list[ContractorEntry] = Field(default_factory=list)
    routes: list[RouteEntry] = Field(default_factory=list)
    zones: list[ZoneSeverityEntry] = Field(default_factory=list)


def load_contractor_config(path: Path) -> ContractorFile:
    """Parse and validate the contractor file.  Errors never echo values."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise RoutingConfigError("contractor file could not be read as TOML") from exc  # noqa: TRY003
    try:
        parsed = ContractorFile.model_validate(
            {
                "contractors": raw.get("contractors", []),
                "routes": raw.get("routes", []),
                "zones": raw.get("zones", []),
            }
        )
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()})
        raise RoutingConfigError(f"invalid contractor configuration fields: {fields}") from exc  # noqa: TRY003
    validate_contractor_file(parsed)
    return parsed


def validate_contractor_file(cfg: ContractorFile) -> None:
    """Reject duplicates, unknown references, and ambiguous scope mappings."""
    ids = [c.contractor_id for c in cfg.contractors]
    if len(set(ids)) != len(ids):
        raise RoutingConfigError("duplicate contractor_id")  # noqa: TRY003
    known = set(ids)
    seen_scope: dict[tuple[str, str], str] = {}
    for route in cfg.routes:
        if route.contractor_id not in known:
            raise RoutingConfigError("route refers to an unknown contractor_id")  # noqa: TRY003
        key = (route.scope, route.scope_id)
        owner = seen_scope.get(key)
        if owner is not None and owner != route.contractor_id:
            raise RoutingConfigError(  # noqa: TRY003
                f"ambiguous route: {route.scope} scope has two contractors"
            )
        seen_scope[key] = route.contractor_id
    zone_ids = [z.zone_id for z in cfg.zones]
    if len(set(zone_ids)) != len(zone_ids):
        raise RoutingConfigError("duplicate zone_id in zone severities")  # noqa: TRY003


# ----------------------------------------------------------------------
# Sync (startup or explicit command)
# ----------------------------------------------------------------------
@dataclass
class SyncReport:
    contractors: int = 0
    routes: int = 0
    zones: int = 0
    email_changes: list[str] = field(default_factory=list)  # contractor ids only
    pending_zones: list[str] = field(default_factory=list)  # zone ids not created yet


def sync_contractors(session: Session, cfg: ContractorFile) -> SyncReport:
    """Make the database match the file.  Validates every reference before writing."""
    validate_contractor_file(cfg)
    camera_ids = set(session.scalars(select(Camera.id)).all())
    site_ids = set(session.scalars(select(Site.id)).all())
    zone_business_ids = set(session.scalars(select(Zone.zone_id)).all())
    # Cameras and sites must exist: they come from the camera file and startup.  Zones are
    # created through the API, possibly after startup, so an unknown zone is reported as
    # pending instead of failing.  Re-run sync after creating zones.
    for route in cfg.routes:
        if route.scope == "zone":
            continue
        known = camera_ids if route.scope == "camera" else site_ids
        if route.scope_id not in known:
            raise RoutingConfigError(f"route {route.scope} refers to an unknown id")  # noqa: TRY003

    report = SyncReport()
    now = datetime.now(timezone.utc)
    for entry in cfg.contractors:
        row = session.get(Contractor, entry.contractor_id)
        if row is None:
            row = Contractor(id=entry.contractor_id, name=entry.name, status=entry.status)
            session.add(row)
        row.name = entry.name
        row.status = entry.status
        if row.email != entry.email:
            row.email = entry.email
            row.email_changed_at = now
            report.email_changes.append(entry.contractor_id)
        report.contractors += 1
    session.flush()

    session.query(ContractorRoute).delete()
    for route in cfg.routes:
        session.add(
            ContractorRoute(
                contractor_id=route.contractor_id, scope=route.scope, scope_id=route.scope_id
            )
        )
        report.routes += 1

    for zone_entry in cfg.zones:
        if zone_entry.zone_id not in zone_business_ids:
            report.pending_zones.append(zone_entry.zone_id)
            continue
        zone = session.scalars(select(Zone).where(Zone.zone_id == zone_entry.zone_id)).one()
        zone.incident_severity = zone_entry.incident_severity
        report.zones += 1
    session.flush()
    return report


# ----------------------------------------------------------------------
# Routing decisions
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class RouteDecision:
    contractor_id: str | None
    detail: str | None  # None when assigned


def resolve_contractor(session: Session, camera: Camera, zone: Zone) -> RouteDecision:
    """Return the contractor for a zone, using the most specific matching scope."""
    scopes: list[tuple[str, str]] = [("zone", zone.zone_id), ("camera", camera.id)]
    if camera.site_id is not None:
        scopes.append(("site", camera.site_id))
    for scope, scope_id in scopes:
        owners = set(
            session.scalars(
                select(ContractorRoute.contractor_id)
                .where(ContractorRoute.scope == scope)
                .where(ContractorRoute.scope_id == scope_id)
            ).all()
        )
        if len(owners) == 1:
            return RouteDecision(next(iter(owners)), None)
        if len(owners) > 1:
            return RouteDecision(None, DETAIL_AMBIGUOUS_ROUTE)
    return RouteDecision(None, DETAIL_NO_ROUTE)


def _hold_reason(source: str, contractor: Contractor) -> str | None:
    if contractor.status != "active":
        return HOLD_CONTRACTOR_DISABLED
    if not settings.notifications_send_enabled:
        return HOLD_SENDING_DISABLED
    if source == SOURCE_LIVE_RTSP and not settings.notifications_rtsp_enabled:
        return HOLD_RTSP_DISABLED
    if not contractor.email:
        return HOLD_NO_RECIPIENT
    return None


def find_continuation(session: Session, incident: Incident) -> Incident | None:
    """An open, interrupted incident for the same camera and zone.

    A confirmed visit interrupted by an outage is still open.  When the feed returns, the
    tracker starts a new session and may confirm the same person again.  That is the
    same visit, so it must not alert again.  Only a visit that already alerted counts:
    a visit that was never routed (for example, missing severity) has not alerted, so
    its reconfirmation is routed normally.  See docs/NOTIFICATIONS.md for the limit.
    """
    return session.scalars(
        select(Incident)
        .where(Incident.camera_id == incident.camera_id)
        .where(Incident.zone_id == incident.zone_id)
        .where(Incident.id != incident.id)
        .where(Incident.routing_status.in_([ROUTING_ASSIGNED, ROUTING_CONTINUATION]))
        .where(Incident.confirmed_at.is_not(None))
        .where(Incident.ended_at.is_(None))
        .where(Incident.interrupted_at.is_not(None))
        .where(Incident.condition_state == ZoneCondition.observation_unavailable.value)
        .order_by(Incident.started_at)
        .limit(1)
    ).first()


def _zone_for(session: Session, incident: Incident) -> Zone | None:
    """The zone an incident belongs to.

    ``incidents.zone_id`` holds the zone's business key (``zones.zone_id``), as written
    by the rule evaluator.  The ORM relationship expects the primary key, so it is not
    used here.
    """
    return session.scalars(select(Zone).where(Zone.zone_id == incident.zone_id)).first()


def route_confirmed_incident(
    session: Session, incident: Incident, source: str
) -> NotificationJob | None:
    """Classify and route one incident at confirmation.  Writes in the caller's transaction.

    Returns the initial job when one was created.  Otherwise it sets routing_status and
    routing_detail on the incident and returns None.
    """
    if incident.routing_status == ROUTING_ASSIGNED:
        return session.scalars(
            select(NotificationJob)
            .where(NotificationJob.incident_id == incident.id)
            .where(NotificationJob.kind == JOB_KIND_INITIAL)
        ).first()
    camera = incident.camera
    zone = _zone_for(session, incident)
    if zone is None:  # cannot happen for a recorded incident; fail closed
        incident.routing_status = ROUTING_UNROUTED
        incident.routing_detail = DETAIL_NO_ROUTE
        return None

    continuation = find_continuation(session, incident)
    if continuation is not None:
        incident.routing_status = ROUTING_CONTINUATION
        incident.routing_detail = None
        incident.continues_incident_id = continuation.id
        return None

    if zone.incident_severity not in SEVERITIES:
        incident.severity = None
        incident.routing_status = ROUTING_UNROUTED
        incident.routing_detail = DETAIL_MISSING_SEVERITY
        return None
    incident.severity = zone.incident_severity

    decision = resolve_contractor(session, camera, zone)
    if decision.contractor_id is None:
        incident.routing_status = ROUTING_UNROUTED
        incident.routing_detail = decision.detail
        return None

    contractor = session.get(Contractor, decision.contractor_id)
    if contractor is None:  # cannot happen after sync; fail closed
        incident.routing_status = ROUTING_UNROUTED
        incident.routing_detail = DETAIL_NO_ROUTE
        return None

    incident.contractor_id = contractor.id
    incident.routing_status = ROUTING_ASSIGNED
    incident.routing_detail = None
    hold = _hold_reason(source, contractor)
    job = NotificationJob(
        id=f"job_{uuid.uuid4().hex}",
        incident_id=incident.id,
        kind=JOB_KIND_INITIAL,
        contractor_id=contractor.id,
        status="held" if hold else "queued",
        hold_reason=hold,
        next_attempt_at=None,
    )
    session.add(job)
    session.flush()
    return job


def recover_unrouted(
    session: Session,
    *,
    camera_id: str | None = None,
    now: datetime | None = None,
    max_age: timedelta = timedelta(hours=24),
    dry_run: bool = False,
) -> dict[str, Any]:
    """Retry routing for live incidents left unrouted.

    Only incidents confirmed within ``max_age`` are considered, so an old incident is
    never alerted late.  The result is a first assignment, not a reassignment.  It
    records the contractor at recovery time and never changes an assigned row.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = now - max_age
    query = (
        select(Incident)
        .where(Incident.routing_status == ROUTING_UNROUTED)
        .where(Incident.source.in_(sorted(LIVE_SOURCES)))
        .where(Incident.confirmed_at.is_not(None))
        .where(Incident.confirmed_at >= cutoff)
        .order_by(Incident.confirmed_at)
    )
    if camera_id is not None:
        query = query.where(Incident.camera_id == camera_id)
    recovered: list[str] = []
    still_unrouted: list[dict[str, str | None]] = []
    for incident in session.scalars(query).all():
        if dry_run:
            continue
        source = incident.source or SOURCE_LIVE_WEBCAM
        route_confirmed_incident(session, incident, source)
        if incident.routing_status == ROUTING_UNROUTED:
            still_unrouted.append({"incident_id": incident.id, "detail": incident.routing_detail})
        else:
            recovered.append(incident.id)
    session.flush()
    return {"recovered": recovered, "still_unrouted": still_unrouted, "dry_run": dry_run}


def routing_status(session: Session) -> dict[str, Any]:
    """Diagnostics: unrouted incidents by reason, and job counts by status."""
    unrouted = session.execute(
        select(Incident.routing_detail, func.count())
        .where(Incident.routing_status == ROUTING_UNROUTED)
        .group_by(Incident.routing_detail)
    ).all()
    jobs = session.execute(
        select(NotificationJob.status, func.count()).group_by(NotificationJob.status)
    ).all()
    return {
        "unrouted_by_detail": {str(detail): int(n) for detail, n in unrouted},
        "jobs_by_status": {str(status): int(n) for status, n in jobs},
    }


# ----------------------------------------------------------------------
# Command line
# ----------------------------------------------------------------------
def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pyrgos contractor routing")
    sub = parser.add_subparsers(dest="command", required=True)
    p_validate = sub.add_parser("validate", help="check the file without writing")
    p_validate.add_argument("--file", type=Path, required=True)
    p_sync = sub.add_parser("sync", help="write the file's contractors and routes")
    p_sync.add_argument("--file", type=Path, required=True)
    sub.add_parser("status", help="unrouted incidents and job counts")
    p_recover = sub.add_parser("recover", help="retry routing for unrouted live incidents")
    p_recover.add_argument("--camera", default=None)
    p_recover.add_argument("--max-age-hours", type=float, default=24.0)
    p_recover.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    from app.database import get_session, init_db

    try:
        if args.command == "validate":
            cfg = load_contractor_config(args.file)
            print(
                json.dumps(
                    {"ok": True, "contractors": len(cfg.contractors), "routes": len(cfg.routes)}
                )
            )
            return 0
        init_db()
        if args.command == "sync":
            cfg = load_contractor_config(args.file)
            with get_session() as session:
                report = sync_contractors(session, cfg)
            print(
                json.dumps(
                    {
                        "ok": True,
                        "contractors": report.contractors,
                        "routes": report.routes,
                        "zones": report.zones,
                        "email_changed_for": report.email_changes,
                        "pending_zones": report.pending_zones,
                    },
                    indent=2,
                )
            )
            return 0
        if args.command == "status":
            with get_session() as session:
                print(json.dumps(routing_status(session), indent=2))
            return 0
        with get_session() as session:
            result = recover_unrouted(
                session,
                camera_id=args.camera,
                max_age=timedelta(hours=args.max_age_hours),
                dry_run=args.dry_run,
            )
        print(json.dumps(result, indent=2))
        return 0
    except RoutingConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
