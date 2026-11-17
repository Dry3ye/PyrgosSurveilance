"""Delivery worker (Phase 3B).

One process, same host and SQLite volume as the capture service.  Each job moves
through these states:

    held -> (released by routing or operator; not handled here)
    queued / retry_wait --claim--> in_progress --send--> accepted
                                         |-- transient, attempts left --> retry_wait
                                         |-- transient exhausted / permanent /
                                         |   ambiguous with no reconcile --> failed

Rules that keep this safe:

* A claim is a single conditional UPDATE.  It sets a random token and a lease expiry.
  Only the holder of the current token can complete the job.  A completion whose token
  is stale updates nothing and is discarded, so an expired lease never overwrites a
  newer result.
* Write transactions are short.  The provider call runs with no transaction open, so a
  slow provider cannot block capture or change incident counts.
* A job whose lease expired may already have been sent.  It is marked ambiguous, so the
  next claim reconciles with the provider before any resend.  Without reconciliation
  support the job fails and needs an explicit retry.
* Each send uses the job id as its idempotency key.
* A disabled or unrouted contractor is not claimed.  The recipient is read from the
  contractor record at claim time, so a contact change applies to the next send.
"""

from __future__ import annotations

import logging
import os
import random
import socket
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Sequence

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from app.config import Settings, settings
from app.database import get_session
from app.models.db import (
    Camera,
    Contractor,
    Incident,
    NotificationJob,
    Site,
    WorkerHeartbeat,
    Zone,
)
from app.notifications.content import build_alert
from app.notifications.provider import (
    AmbiguousSendError,
    EmailProvider,
    FakeEmailProvider,
    OutgoingEmail,
    PermanentSendError,
    SendOutcome,
    SendResult,
    TransientSendError,
)
from app.services.routing import hold_reason_for

logger = logging.getLogger("pyrgos.notifications")

WORKER_NAME = "delivery"
JOB_KIND_INITIAL = "initial"
ELIGIBLE_STATES = ("queued", "retry_wait")
ERR_AMBIGUOUS = "ambiguous_outcome"
ERR_RETRIES_EXHAUSTED = "retries_exhausted"
ERR_PROVIDER_UNAVAILABLE = "provider_unavailable"
ERR_PROVIDER_REJECTED = "provider_rejected"
ERR_NO_RECIPIENT = "no_recipient"
ERR_INTERNAL = "internal_error"


class ProviderNotConfiguredError(RuntimeError):
    """Sending was enabled, but no provider is available for ``email_provider``.

    Real sending stays disabled until a provider is configured at deployment.
    """

    def __init__(self) -> None:
        super().__init__("no email provider configured")


def build_provider(cfg: Settings) -> EmailProvider:
    if cfg.email_provider == "fake":
        return FakeEmailProvider()
    raise ProviderNotConfiguredError()


def _db(value: datetime) -> datetime:
    """Store times as naive UTC.  SQLite drops tzinfo, so this keeps comparisons exact."""
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def backoff_seconds(attempt: int, cfg: Settings, rng: random.Random) -> float:
    """Exponential backoff, capped, with jitter in [50%, 100%] of the step."""
    step = min(
        cfg.notification_backoff_cap_seconds,
        cfg.notification_backoff_base_seconds * (2 ** max(0, attempt - 1)),
    )
    return float(step * rng.uniform(0.5, 1.0))


@dataclass(frozen=True)
class Claim:
    job_id: str
    token: str
    attempt: int
    ambiguous: bool
    email: OutgoingEmail


def claim_next(cfg: Settings, now: datetime) -> Claim | None:
    """Claim one eligible job.  Short transaction; no network I/O."""
    now_db = _db(now)
    with get_session() as session:
        _release_holds(session, cfg)
        session.flush()  # autoflush is off; the candidate query must see released holds
        candidates = session.execute(
            select(
                NotificationJob.id,
                NotificationJob.status,
                NotificationJob.claim_token,
            )
            .join(Contractor, Contractor.id == NotificationJob.contractor_id)
            .where(Contractor.status == "active")
            .where(Contractor.email.is_not(None))
            .where(
                or_(
                    and_(
                        NotificationJob.status.in_(ELIGIBLE_STATES),
                        or_(
                            NotificationJob.next_attempt_at.is_(None),
                            NotificationJob.next_attempt_at <= now_db,
                        ),
                    ),
                    and_(
                        NotificationJob.status == "in_progress",
                        NotificationJob.claim_expires_at < now_db,
                    ),
                )
            )
            .order_by(NotificationJob.created_at, NotificationJob.id)
            .limit(20)
        ).all()

        for job_id, snapshot_status, snapshot_token in candidates:
            token = uuid.uuid4().hex
            abandoned = snapshot_status == "in_progress"
            values: dict[str, Any] = {
                "status": "in_progress",
                "claim_token": token,
                "claim_expires_at": _db(now + timedelta(seconds=cfg.notification_lease_seconds)),
                "attempt_count": NotificationJob.attempt_count + 1,
                "updated_at": now_db,
            }
            if abandoned:
                # The previous holder may have sent before it stopped.
                values["last_error_code"] = ERR_AMBIGUOUS
            won = session.execute(
                update(NotificationJob)
                .where(NotificationJob.id == job_id)
                .where(NotificationJob.status == snapshot_status)
                .where(
                    NotificationJob.claim_token.is_(snapshot_token)
                    if snapshot_token is None
                    else NotificationJob.claim_token == snapshot_token
                )
                .values(**values)
            ).rowcount
            if won != 1:
                continue  # another claimant got there first
            session.flush()
            return _load_claim(session, job_id, token, abandoned)
    return None


def _release_holds(session: Session, cfg: Settings) -> None:
    """Re-check held jobs.  A hold lifts when its reason no longer applies.

    Contractor state, sending switch, and RTSP switch are all read here, so a held job
    is released by the same rules that created the hold.
    """
    rows = session.execute(
        select(NotificationJob, Incident.source, Contractor)
        .join(Incident, Incident.id == NotificationJob.incident_id)
        .join(Contractor, Contractor.id == NotificationJob.contractor_id)
        .where(NotificationJob.status == "held")
        .limit(200)
    ).all()
    for job, source, contractor in rows:
        reason = hold_reason_for(source or "", contractor, cfg)
        if reason is None:
            job.status = "queued"
            job.hold_reason = None
        elif reason != job.hold_reason:
            job.hold_reason = reason


def _load_claim(session: Session, job_id: str, token: str, abandoned: bool) -> Claim | None:
    job = session.get(NotificationJob, job_id)
    if job is None:  # cannot happen inside this transaction
        return None
    incident = session.get(Incident, job.incident_id)
    contractor = session.get(Contractor, job.contractor_id)
    if incident is None or contractor is None or not contractor.email:
        # Route data changed between the candidate query and the claim.  Release.
        session.execute(
            update(NotificationJob)
            .where(NotificationJob.id == job_id)
            .where(NotificationJob.claim_token == token)
            .values(
                status="queued",
                claim_token=None,
                claim_expires_at=None,
                last_error_code=ERR_NO_RECIPIENT,
            )
        )
        return None
    camera = session.get(Camera, incident.camera_id)
    zone = session.scalars(select(Zone).where(Zone.zone_id == incident.zone_id)).first()
    site = session.get(Site, camera.site_id) if camera and camera.site_id else None
    if camera is None or zone is None:
        return None
    subject, body = build_alert(incident, camera, zone, site, settings.reporting_timezone)
    email = OutgoingEmail(idempotency_key=job.id, to=contractor.email, subject=subject, body=body)
    ambiguous = abandoned or job.last_error_code == ERR_AMBIGUOUS
    return Claim(
        job_id=job.id, token=token, attempt=job.attempt_count, ambiguous=ambiguous, email=email
    )


def _complete(job_id: str, token: str, values: dict[str, Any], now: datetime) -> bool:
    """Apply a result only if this claim still holds the job.  False means discarded."""
    with get_session() as session:
        won = session.execute(
            update(NotificationJob)
            .where(NotificationJob.id == job_id)
            .where(NotificationJob.claim_token == token)
            .where(NotificationJob.status == "in_progress")
            .values(
                claim_token=None,
                claim_expires_at=None,
                updated_at=_db(now),
                **values,
            )
        ).rowcount
    if won != 1:
        logger.warning(
            "delivery_result_discarded", extra={"job_id": job_id, "reason": "lease_lost"}
        )
        return False
    return True


class DeliveryWorker:
    """Runs claims and sends.  One instance per process."""

    def __init__(
        self,
        provider: EmailProvider,
        cfg: Settings | None = None,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        rng: random.Random | None = None,
        max_threads: int = 4,
    ) -> None:
        self.provider = provider
        self.cfg = cfg or settings
        self._now = now
        self._rng = rng or random.Random()  # noqa: S311 - jitter, not security
        self._pool = ThreadPoolExecutor(max_workers=max_threads, thread_name_prefix="send")

    def close(self) -> None:
        # Sends that timed out may still be running.  Do not wait for them.
        self._pool.shutdown(wait=False, cancel_futures=True)

    def run_once(self) -> bool:
        """Process at most one job.  Returns True if a job was claimed."""
        if not self.cfg.notifications_send_enabled:
            return False
        now = self._now()
        claim = claim_next(self.cfg, now)
        if claim is None:
            return False
        outcome, code, message_id, retry = self._attempt(claim)
        self._finish(claim, outcome, code, message_id, retry)
        return True

    def drain(self, limit: int = 1000) -> int:
        done = 0
        while done < limit and self.run_once():
            done += 1
        return done

    def _attempt(self, claim: Claim) -> tuple[str, str | None, str | None, bool]:
        """Return ``(outcome, error_code, provider_message_id, retry_later)``."""
        if claim.ambiguous:
            if not self.provider.supports_reconcile:
                return "failed", ERR_AMBIGUOUS, None, False
            found = self.provider.find_accepted(claim.email.idempotency_key)
            if found is not None and found.outcome is SendOutcome.ACCEPTED:
                return "accepted", None, found.provider_message_id, False
        future = self._pool.submit(self.provider.send, claim.email)
        try:
            result: SendResult = future.result(timeout=self.cfg.notification_send_timeout_seconds)
        except FutureTimeout:
            # The send may still complete after we stop waiting, so the outcome is unknown.
            future.cancel()
            return "ambiguous", ERR_AMBIGUOUS, None, True
        except TransientSendError:
            return "transient", ERR_PROVIDER_UNAVAILABLE, None, True
        except PermanentSendError:
            return "failed", ERR_PROVIDER_REJECTED, None, False
        except AmbiguousSendError:
            return "ambiguous", ERR_AMBIGUOUS, None, True
        except Exception:
            # Unknown failure: the send may have happened, so treat it as ambiguous.
            logger.exception("delivery_send_error", extra={"job_id": claim.job_id})
            return "ambiguous", ERR_AMBIGUOUS, None, True
        if result.outcome is SendOutcome.ACCEPTED:
            return "accepted", None, result.provider_message_id, False
        if result.outcome is SendOutcome.PERMANENT:
            return "failed", ERR_PROVIDER_REJECTED, None, False
        return "transient", ERR_PROVIDER_UNAVAILABLE, None, True

    def _finish(
        self,
        claim: Claim,
        outcome: str,
        code: str | None,
        message_id: str | None,
        retry: bool,
    ) -> None:
        now = self._now()
        values: dict[str, Any]
        if outcome == "ambiguous" and not self.provider.supports_reconcile:
            # Without reconciliation a resend could duplicate the email.  Stop here; an
            # operator decides whether to requeue.  See docs/DELIVERY.md.
            outcome, code, retry = "failed", ERR_AMBIGUOUS, False
        if outcome == "accepted":
            values = {
                "status": "accepted",
                "provider_message_id": message_id,
                "accepted_at": _db(now),
                "next_attempt_at": None,
                "last_error_code": None,
            }
        elif retry and claim.attempt < self.cfg.notification_max_attempts:
            delay = backoff_seconds(claim.attempt, self.cfg, self._rng)
            values = {
                "status": "retry_wait",
                "next_attempt_at": _db(now + timedelta(seconds=delay)),
                "last_error_code": code,
            }
        elif retry:
            values = {
                "status": "failed",
                "next_attempt_at": None,
                "last_error_code": ERR_RETRIES_EXHAUSTED,
            }
        else:
            values = {"status": "failed", "next_attempt_at": None, "last_error_code": code}
        applied = _complete(claim.job_id, claim.token, values, now)
        logger.info(
            "delivery_result",
            extra={
                "job_id": claim.job_id,
                "outcome": values["status"] if applied else "discarded",
                "attempt": claim.attempt,
                "error_code": values.get("last_error_code"),
            },
        )


def requeue_failed(session: Session, job_id: str, now: datetime) -> bool:
    """Explicit operator retry for a terminal failure.  Accepted jobs are never requeued."""
    result = session.execute(
        update(NotificationJob)
        .where(NotificationJob.id == job_id)
        .where(NotificationJob.status == "failed")
        .values(status="queued", next_attempt_at=None, updated_at=_db(now))
    )
    return result.rowcount == 1


def record_provider_event(
    session: Session, provider_message_id: str, kind: str, now: datetime
) -> bool:
    """Record a provider callback (``delivered`` or ``bounced``).  Acceptance is not delivery."""
    column = {"delivered": NotificationJob.delivered_at, "bounced": NotificationJob.bounced_at}.get(
        kind
    )
    if column is None:
        raise ValueError("unknown provider event")  # noqa: TRY003
    result = session.execute(
        update(NotificationJob)
        .where(NotificationJob.provider_message_id == provider_message_id)
        .values({column.key: _db(now)})
    )
    return result.rowcount == 1


def heartbeat(name: str, pid: int, now: datetime) -> None:
    with get_session() as session:
        row = session.get(WorkerHeartbeat, name)
        if row is None:
            session.add(
                WorkerHeartbeat(name=name, pid=pid, last_seen_at=_db(now), started_at=_db(now))
            )
        else:
            row.pid = pid
            row.last_seen_at = _db(now)


def delivery_status(session: Session, now: datetime) -> dict[str, Any]:
    """Diagnostics.  Counts only.  No addresses, links, or error text."""
    counts: dict[str, int] = {
        str(status): int(total)
        for status, total in session.execute(
            select(NotificationJob.status, func.count()).group_by(NotificationJob.status)
        ).all()
    }
    pending_states = ("queued", "retry_wait", "in_progress")
    oldest = session.scalar(
        select(func.min(NotificationJob.created_at)).where(
            NotificationJob.status.in_(pending_states)
        )
    )
    unrouted = session.scalar(
        select(func.count()).select_from(Incident).where(Incident.routing_status == "unrouted")
    )
    beat = session.get(WorkerHeartbeat, WORKER_NAME)
    oldest_utc = _utc(oldest)
    return {
        "queue_depth": sum(counts.get(s, 0) for s in pending_states),
        "queued": counts.get("queued", 0),
        "in_progress": counts.get("in_progress", 0),
        "retry_wait": counts.get("retry_wait", 0),
        "accepted": counts.get("accepted", 0),
        "held": counts.get("held", 0),
        "terminal_failures": counts.get("failed", 0),
        "oldest_pending_age_seconds": (
            round((now - oldest_utc).total_seconds(), 1) if oldest_utc else None
        ),
        "unresolved_routing": unrouted or 0,
        "worker_last_seen_age_seconds": (
            round((now - _utc(beat.last_seen_at)).total_seconds(), 1)  # type: ignore[operator]
            if beat is not None
            else None
        ),
    }


def run_forever(
    worker: DeliveryWorker,
    stop: Any,
    cfg: Settings | None = None,
    *,
    extra_steps: Sequence[Callable[[], bool]] = (),
    ticks: Sequence[Callable[[], None]] = (),
) -> None:
    """Heartbeat, tick schedulers, drain, then sleep.  ``stop`` is a threading.Event.

    ``extra_steps`` are other delivery workers (for example, report emails).  Each returns
    True if it sent something.  ``ticks`` run once per loop (for example, report catch-up).
    A failing tick is logged and the loop continues, so capture is never stopped by it.
    """
    cfg = cfg or settings
    pid = os.getpid()
    logger.info("delivery_worker_started", extra={"host": socket.gethostname(), "pid": pid})
    while not stop.is_set():
        heartbeat(WORKER_NAME, pid, worker._now())
        for tick in ticks:
            try:
                tick()
            except Exception:
                logger.exception("worker_tick_failed")
        progressed = worker.run_once()
        for step in extra_steps:
            progressed = step() or progressed
        if not progressed:
            stop.wait(cfg.notification_poll_seconds)
    heartbeat(WORKER_NAME, pid, worker._now())
    worker.close()
    logger.info("delivery_worker_stopped", extra={"pid": pid})


def _report_tick(scheduler: Any) -> Callable[[], None]:
    def tick() -> None:
        scheduler.tick()

    return tick


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json
    import signal
    import threading

    parser = argparse.ArgumentParser(prog="python -m app.notifications.worker")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="Run the delivery worker until SIGTERM or SIGINT.")
    sub.add_parser("status", help="Print queue and worker diagnostics as JSON.")
    retry = sub.add_parser("retry", help="Requeue one terminally failed job.")
    retry.add_argument("job_id")
    args = parser.parse_args(argv)

    if args.cmd == "status":
        from app.reports.delivery import report_delivery_status

        with get_session() as session:
            status = delivery_status(session, datetime.now(timezone.utc))
            status["reports"] = report_delivery_status(session)
            print(json.dumps(status, indent=2))
        return 0
    if args.cmd == "retry":
        with get_session() as session:
            ok = requeue_failed(session, args.job_id, datetime.now(timezone.utc))
        print("requeued" if ok else "not a failed job")
        return 0 if ok else 1

    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    from pathlib import Path

    from app.reports.delivery import ReportDeliveryWorker
    from app.reports.service import ReportScheduler

    provider = build_provider(settings)
    worker = DeliveryWorker(provider)
    root = Path(settings.report_dir)
    reports = ReportDeliveryWorker(provider, root)
    scheduler = ReportScheduler(settings, root)
    try:
        run_forever(
            worker,
            stop,
            extra_steps=[reports.run_once],
            ticks=[_report_tick(scheduler)],
        )
    finally:
        reports.close()
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised by the operator, not by pytest
    raise SystemExit(main())
