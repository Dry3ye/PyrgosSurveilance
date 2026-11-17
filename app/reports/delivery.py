"""Email delivery for contractor reports.

Uses the incident delivery rules from ``app.notifications.worker``: one conditional claim
with a lease and token, short write transactions, no network I/O inside a transaction,
bounded backoff with jitter, reconciliation before any resend of an abandoned claim, and
an explicit requeue for terminal failures.

The message is built from the stored artifacts, not from the database.  Before each send,
the CSV's SHA-256 is checked against the value recorded when the report was made.  A
mismatch is a terminal failure: the stored artifact no longer matches its record.
"""

from __future__ import annotations

import hashlib
import logging
import random
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from app.config import Settings, settings
from app.database import get_session
from app.models.db import Contractor, ReportDelivery, ReportRun
from app.notifications.provider import (
    AmbiguousSendError,
    Attachment,
    EmailProvider,
    OutgoingEmail,
    PermanentSendError,
    SendOutcome,
    SendResult,
    TransientSendError,
)
from app.notifications.worker import (
    ERR_AMBIGUOUS,
    ERR_PROVIDER_REJECTED,
    ERR_PROVIDER_UNAVAILABLE,
    ERR_RETRIES_EXHAUSTED,
    backoff_seconds,
)
from app.reports.store import summary_relpath

logger = logging.getLogger("pyrgos.reports.delivery")

ELIGIBLE_STATES = ("queued", "retry_wait")
ERR_ARTIFACT_MISMATCH = "artifact_mismatch"
ERR_ARTIFACT_MISSING = "artifact_missing"


def _db(value: datetime) -> datetime:
    return value.astimezone(timezone.utc).replace(tzinfo=None)


@dataclass(frozen=True)
class ReportClaim:
    delivery_id: str
    token: str
    attempt: int
    ambiguous: bool
    email: OutgoingEmail


def build_report_email(
    *,
    delivery_id: str,
    contractor_name: str,
    to: str,
    report_type: str,
    period_label: str,
    revision: int,
    summary: str,
    csv_bytes: bytes,
) -> OutgoingEmail:
    kind = report_type.capitalize()
    subject = f"Pyrgos {kind} report {period_label} (revision {revision}) for {contractor_name}"
    return OutgoingEmail(
        idempotency_key=delivery_id,
        to=to,
        subject=subject,
        body=summary,
        attachments=(
            Attachment(
                filename=f"pyrgos-{report_type}-{period_label}-r{revision}.csv",
                content_type="text/csv; charset=utf-8",
                data=csv_bytes,
            ),
        ),
    )


def claim_next_report(cfg: Settings, root: Path, now: datetime) -> ReportClaim | None:
    """Claim one eligible report delivery.  Short transaction; no network I/O."""
    now_db = _db(now)
    with get_session() as session:
        candidates = session.execute(
            select(ReportDelivery.id, ReportDelivery.status, ReportDelivery.claim_token)
            .join(Contractor, Contractor.id == ReportDelivery.contractor_id)
            .where(Contractor.status == "active")
            .where(Contractor.email.is_not(None))
            .where(
                or_(
                    and_(
                        ReportDelivery.status.in_(ELIGIBLE_STATES),
                        or_(
                            ReportDelivery.next_attempt_at.is_(None),
                            ReportDelivery.next_attempt_at <= now_db,
                        ),
                    ),
                    and_(
                        ReportDelivery.status == "in_progress",
                        ReportDelivery.claim_expires_at < now_db,
                    ),
                )
            )
            .order_by(ReportDelivery.created_at, ReportDelivery.id)
            .limit(20)
        ).all()
        for delivery_id, snap_status, snap_token in candidates:
            token = uuid.uuid4().hex
            abandoned = snap_status == "in_progress"
            values: dict[str, Any] = {
                "status": "in_progress",
                "claim_token": token,
                "claim_expires_at": _db(now + timedelta(seconds=cfg.notification_lease_seconds)),
                "attempt_count": ReportDelivery.attempt_count + 1,
                "updated_at": now_db,
            }
            if abandoned:
                values["last_error_code"] = ERR_AMBIGUOUS
            token_clause = (
                ReportDelivery.claim_token.is_(None)
                if snap_token is None
                else ReportDelivery.claim_token == snap_token
            )
            won = session.execute(
                update(ReportDelivery)
                .where(ReportDelivery.id == delivery_id)
                .where(ReportDelivery.status == snap_status)
                .where(token_clause)
                .values(**values)
            ).rowcount
            if won != 1:
                continue
            session.flush()
            claim = _load_report_claim(session, root, delivery_id, token, abandoned)
            if claim is None:
                return None
            return claim
    return None


def _load_report_claim(
    session: Session, root: Path, delivery_id: str, token: str, abandoned: bool
) -> ReportClaim | None:
    delivery = session.get(ReportDelivery, delivery_id)
    if delivery is None:
        return None
    run = session.get(ReportRun, delivery.report_run_id)
    contractor = session.get(Contractor, delivery.contractor_id)
    if run is None or contractor is None or not contractor.email:
        _release(session, delivery_id, token, ERR_ARTIFACT_MISSING)
        return None
    rel = Path(run.artifact_path)
    csv_path = root / rel
    sum_path = root / summary_relpath(rel)
    try:
        csv_bytes = csv_path.read_bytes()
        summary = sum_path.read_text(encoding="utf-8")
    except OSError:
        _release(session, delivery_id, token, ERR_ARTIFACT_MISSING)
        return None
    if hashlib.sha256(csv_bytes).hexdigest() != run.artifact_sha256:
        # Terminal: the stored file no longer matches the record.  Do not send it.
        session.execute(
            update(ReportDelivery)
            .where(ReportDelivery.id == delivery_id)
            .where(ReportDelivery.claim_token == token)
            .values(
                status="failed",
                claim_token=None,
                claim_expires_at=None,
                next_attempt_at=None,
                last_error_code=ERR_ARTIFACT_MISMATCH,
            )
        )
        logger.error("report_artifact_mismatch", extra={"delivery_id": delivery_id})
        return None
    email = build_report_email(
        delivery_id=delivery_id,
        contractor_name=contractor.name,
        to=contractor.email,
        report_type=run.report_type,
        period_label=run.period_label,
        revision=run.revision,
        summary=summary,
        csv_bytes=csv_bytes,
    )
    return ReportClaim(
        delivery_id=delivery_id,
        token=token,
        attempt=delivery.attempt_count,
        ambiguous=abandoned or delivery.last_error_code == ERR_AMBIGUOUS,
        email=email,
    )


def _release(session: Session, delivery_id: str, token: str, code: str) -> None:
    session.execute(
        update(ReportDelivery)
        .where(ReportDelivery.id == delivery_id)
        .where(ReportDelivery.claim_token == token)
        .values(
            status="queued",
            claim_token=None,
            claim_expires_at=None,
            last_error_code=code,
        )
    )


def _complete(delivery_id: str, token: str, values: dict[str, Any], now: datetime) -> bool:
    with get_session() as session:
        won = session.execute(
            update(ReportDelivery)
            .where(ReportDelivery.id == delivery_id)
            .where(ReportDelivery.claim_token == token)
            .where(ReportDelivery.status == "in_progress")
            .values(
                claim_token=None,
                claim_expires_at=None,
                updated_at=_db(now),
                **values,
            )
        ).rowcount
    if won != 1:
        logger.warning(
            "report_delivery_discarded", extra={"delivery_id": delivery_id, "reason": "lease_lost"}
        )
        return False
    return True


class ReportDeliveryWorker:
    """Sends queued report emails.  Shares the provider and the send switch with alerts."""

    def __init__(
        self,
        provider: EmailProvider,
        root: Path,
        cfg: Settings | None = None,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        rng: random.Random | None = None,
        max_threads: int = 2,
    ) -> None:
        self.provider = provider
        self.root = root
        self.cfg = cfg or settings
        self._now = now
        self._rng = rng or random.Random()  # noqa: S311 - jitter, not security
        self._pool = ThreadPoolExecutor(max_workers=max_threads, thread_name_prefix="report-send")

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    def run_once(self) -> bool:
        if not self.cfg.notifications_send_enabled:
            return False
        now = self._now()
        claim = claim_next_report(self.cfg, self.root, now)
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

    def _attempt(self, claim: ReportClaim) -> tuple[str, str | None, str | None, bool]:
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
            future.cancel()
            return "ambiguous", ERR_AMBIGUOUS, None, True
        except TransientSendError:
            return "transient", ERR_PROVIDER_UNAVAILABLE, None, True
        except PermanentSendError:
            return "failed", ERR_PROVIDER_REJECTED, None, False
        except AmbiguousSendError:
            return "ambiguous", ERR_AMBIGUOUS, None, True
        except Exception:
            logger.exception("report_send_error", extra={"delivery_id": claim.delivery_id})
            return "ambiguous", ERR_AMBIGUOUS, None, True
        if result.outcome is SendOutcome.ACCEPTED:
            return "accepted", None, result.provider_message_id, False
        if result.outcome is SendOutcome.PERMANENT:
            return "failed", ERR_PROVIDER_REJECTED, None, False
        return "transient", ERR_PROVIDER_UNAVAILABLE, None, True

    def _finish(
        self,
        claim: ReportClaim,
        outcome: str,
        code: str | None,
        message_id: str | None,
        retry: bool,
    ) -> None:
        now = self._now()
        if outcome == "ambiguous" and not self.provider.supports_reconcile:
            outcome, code, retry = "failed", ERR_AMBIGUOUS, False
        if outcome == "accepted":
            values: dict[str, Any] = {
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
        applied = _complete(claim.delivery_id, claim.token, values, now)
        logger.info(
            "report_delivery_result",
            extra={
                "delivery_id": claim.delivery_id,
                "outcome": values["status"] if applied else "discarded",
                "attempt": claim.attempt,
                "error_code": values.get("last_error_code"),
            },
        )


def requeue_failed_report(session: Session, delivery_id: str, now: datetime) -> bool:
    """Explicit operator retry for a terminal report failure.  Accepted rows are never requeued."""
    result = session.execute(
        update(ReportDelivery)
        .where(ReportDelivery.id == delivery_id)
        .where(ReportDelivery.status == "failed")
        .values(status="queued", next_attempt_at=None, last_error_code=None, updated_at=_db(now))
    )
    return result.rowcount == 1


def report_delivery_status(session: Session) -> dict[str, int]:
    """Counts only.  No addresses, links, or error text."""
    rows = session.execute(
        select(ReportDelivery.status, func.count()).group_by(ReportDelivery.status)
    ).all()
    return {str(s): int(n) for s, n in rows}
