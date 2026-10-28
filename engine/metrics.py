"""Turn dispositions into numbers, with the uncertainty and the bias stated.

Every surveillance product claims a precision figure. Almost none of them say how it was
measured, and the honest answer in a pilot is uncomfortable: **you do not have ground truth, you
have operator behaviour**. A supervisor who dismisses an alert with `false_positive_occlusion` is
giving you evidence, not proof, and the behaviour is biased in both directions:

- operators dismiss faster than they confirm, so precision tends to be *understated*;
- operators dismiss with the cheapest reason code available, so the reason mix is noisy;
- a genuine hazard that nobody notices is invisible here entirely: this measures precision,
  and says nothing about recall, which needs the separate protocol in `docs/04`.

So this module reports a **proxy** with a confidence interval, always alongside the caveat, and
never as a headline number. The point is to make the trend legible ("this camera has been getting
worse since the lens was re-aimed") rather than to win a slide.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from statistics import median
from typing import Any, Iterable

from .model import DismissReason, EventStatus

FALSE_POSITIVE_REASONS = frozenset(
    {
        DismissReason.FALSE_POSITIVE_OCCLUSION.value,
        DismissReason.FALSE_POSITIVE_LIGHTING.value,
        DismissReason.FALSE_POSITIVE_ZONE_POLYGON.value,
        DismissReason.FALSE_POSITIVE_MODEL.value,
    }
)
EXCEPTION_REASONS = frozenset(
    {DismissReason.LEGITIMATE_EXCEPTION.value, DismissReason.ALREADY_CORRECTED.value}
)

PRECISION_PROXY_CAVEAT = (
    "Precision is estimated from operator dispositions, not from verified ground truth. "
    "Dismissals are biased toward whatever reason code is quickest, confirmations under-report "
    "because acting on an alert is slower than dismissing one, and recall cannot be estimated "
    "from this data at all -- a real hazard nobody noticed leaves no trace here. Read this as a "
    "trend per rule and per camera, never as a headline."
)


class Disposition(str, Enum):
    TRUE_POSITIVE = "true_positive"          # somebody acted on it
    EXCEPTION = "exception"                  # real observation, legitimately not actionable
    FALSE_POSITIVE = "false_positive"        # dismissed with a false-positive reason code
    DUPLICATE = "duplicate"                  # the same condition reported twice
    UNRESOLVED = "unresolved"                # open, acknowledged, or escalated and ignored
    OTHER = "other"                          # dismissed without a usable reason


def wilson_interval(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for a proportion.

    Used instead of the normal approximation because alert precision in a pilot is routinely
    near 1.0 and the sample is small, which is exactly where the normal interval produces
    impossible values above 100% or a zero-width interval from eleven alerts.
    """
    if total <= 0:
        return (0.0, 1.0)
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    centre = (p + z2 / (2 * total)) / denom
    margin = (z * math.sqrt(p * (1 - p) / total + z2 / (4 * total * total))) / denom
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def classify(event: dict[str, Any]) -> Disposition:
    status = event.get("status")
    if status in (EventStatus.ACTIONED.value, EventStatus.CLOSED.value):
        return Disposition.TRUE_POSITIVE
    if status == EventStatus.DISMISSED.value:
        reason = event.get("dismiss_reason")
        if reason in FALSE_POSITIVE_REASONS:
            return Disposition.FALSE_POSITIVE
        if reason in EXCEPTION_REASONS:
            return Disposition.EXCEPTION
        if reason == DismissReason.DUPLICATE.value:
            return Disposition.DUPLICATE
        return Disposition.OTHER
    return Disposition.UNRESOLVED


@dataclass
class DispositionSummary:
    counts: dict[Disposition, int] = field(default_factory=dict)

    def add(self, disposition: Disposition) -> None:
        self.counts[disposition] = self.counts.get(disposition, 0) + 1

    def count(self, disposition: Disposition) -> int:
        return self.counts.get(disposition, 0)

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    @property
    def decided(self) -> int:
        """Alerts that somebody actually judged."""
        return self.total - self.count(Disposition.UNRESOLVED)

    @property
    def correct(self) -> int:
        return self.count(Disposition.TRUE_POSITIVE) + self.count(Disposition.EXCEPTION)

    @property
    def precision(self) -> float | None:
        judged = self.correct + self.count(Disposition.FALSE_POSITIVE) + self.count(Disposition.OTHER)
        return self.correct / judged if judged else None

    @property
    def precision_interval(self) -> tuple[float, float] | None:
        judged = self.correct + self.count(Disposition.FALSE_POSITIVE) + self.count(Disposition.OTHER)
        if not judged:
            return None
        return wilson_interval(self.correct, judged)

    @property
    def actionable_rate(self) -> float | None:
        return self.count(Disposition.TRUE_POSITIVE) / self.decided if self.decided else None

    @property
    def false_positive_rate(self) -> float | None:
        return self.count(Disposition.FALSE_POSITIVE) / self.decided if self.decided else None

    def as_dict(self) -> dict[str, Any]:
        interval = self.precision_interval
        return {
            "total": self.total,
            "decided": self.decided,
            "counts": {d.value: self.count(d) for d in Disposition},
            "precision": None if self.precision is None else round(self.precision, 3),
            "precision_ci": None if interval is None else [round(interval[0], 3), round(interval[1], 3)],
            "actionable_rate": None if self.actionable_rate is None else round(self.actionable_rate, 3),
            "false_positive_rate": (
                None if self.false_positive_rate is None else round(self.false_positive_rate, 3)
            ),
        }


def summarise(events: Iterable[dict[str, Any]]) -> DispositionSummary:
    summary = DispositionSummary()
    for event in events:
        summary.add(classify(event))
    return summary


def _grouped(events: Iterable[dict[str, Any]], key: str) -> dict[str, DispositionSummary]:
    grouped: dict[str, DispositionSummary] = defaultdict(DispositionSummary)
    for event in events:
        grouped[str(event.get(key) or "unknown")].add(classify(event))
    return dict(grouped)


def by_rule(events: Iterable[dict[str, Any]]) -> dict[str, DispositionSummary]:
    return _grouped(events, "rule_id")


def by_camera(events: Iterable[dict[str, Any]]) -> dict[str, DispositionSummary]:
    return _grouped(events, "camera_id")


def by_severity(events: Iterable[dict[str, Any]]) -> dict[str, DispositionSummary]:
    return _grouped(events, "severity")


# --------------------------------------------------------------------------------------
# Response times and escalation
# --------------------------------------------------------------------------------------


@dataclass
class ResponseStats:
    acknowledged: int = 0
    within_sla: int = 0
    escalated: int = 0
    never_acknowledged: int = 0
    times_s: list[float] = field(default_factory=list)
    sla_s: float = 300.0

    @property
    def median_s(self) -> float | None:
        return median(self.times_s) if self.times_s else None

    @property
    def p90_s(self) -> float | None:
        if not self.times_s:
            return None
        ordered = sorted(self.times_s)
        index = min(len(ordered) - 1, int(round(0.9 * (len(ordered) - 1))))
        return ordered[index]

    @property
    def within_sla_rate(self) -> float | None:
        return self.within_sla / self.acknowledged if self.acknowledged else None

    def as_dict(self) -> dict[str, Any]:
        return {
            "responded": self.acknowledged,
            "no_response": self.never_acknowledged,
            "within_sla": self.within_sla,
            "sla_s": self.sla_s,
            "within_sla_rate": None if self.within_sla_rate is None else round(self.within_sla_rate, 3),
            "median_ack_s": None if self.median_s is None else round(self.median_s, 1),
            "p90_ack_s": None if self.p90_s is None else round(self.p90_s, 1),
            "escalated": self.escalated,
            "never_acknowledged": self.never_acknowledged,
        }


HUMAN_RESPONSE_ACTIONS = frozenset({"acknowledged", "action_taken", "closed", "dismissed"})


def response_stats(
    events: Iterable[dict[str, Any]],
    audit: Iterable[dict[str, Any]],
    sla_s: float = 300.0,
) -> ResponseStats:
    """Time from an event being raised to the first thing a human did about it.

    "Acknowledged" is too narrow a definition of response: a supervisor who walks over and fixes
    the scaffold records `action_taken` without ever pressing acknowledge, and a metric that
    counts that as "never responded" is measuring button discipline rather than attention. Any
    human action counts, dismissal included.

    Escalation is not a failure of the operator; it is the system keeping its promise. What
    matters is the rate, because an alert stream where half the P1s escalate is an alert stream
    that is structurally understaffed.
    """
    first_ack: dict[str, float] = {}
    for entry in audit:
        if entry.get("action") not in HUMAN_RESPONSE_ACTIONS or entry.get("actor") == "engine":
            continue
        key = str(entry.get("event_id"))
        ts = float(entry.get("ts") or 0.0)
        if key not in first_ack or ts < first_ack[key]:
            first_ack[key] = ts

    stats = ResponseStats(sla_s=sla_s)
    for event in events:
        event_id = str(event.get("event_id"))
        if event.get("escalated"):
            stats.escalated += 1
        ack_ts = first_ack.get(event_id)
        if ack_ts is None:
            stats.never_acknowledged += 1
            continue
        stats.acknowledged += 1
        delta = max(0.0, ack_ts - float(event.get("ts") or 0.0))
        stats.times_s.append(delta)
        if delta <= sla_s:
            stats.within_sla += 1
    return stats


# --------------------------------------------------------------------------------------
# Coverage
# --------------------------------------------------------------------------------------


@dataclass
class CoverageRow:
    camera_id: str
    classifiable: int
    total: int
    by_reason: dict[str, int] = field(default_factory=dict)

    @property
    def coverage(self) -> float | None:
        return self.classifiable / self.total if self.total else None

    @property
    def is_adequate(self) -> bool:
        return (self.coverage or 0.0) >= 0.60


def coverage_rows(rows: Iterable[dict[str, Any]]) -> list[CoverageRow]:
    """Normalise coverage records, whether they came from the engine or the store."""
    out: list[CoverageRow] = []
    for row in rows:
        out.append(
            CoverageRow(
                camera_id=str(row.get("camera_id") or row.get("camera") or "unknown"),
                classifiable=int(row.get("classifiable") or 0),
                total=int(row.get("total") or 0),
                by_reason=dict(row.get("by_reason") or {}),
            )
        )
    return sorted(out, key=lambda r: (r.coverage if r.coverage is not None else 1.0))


def worst_camera(rows: list[CoverageRow]) -> CoverageRow | None:
    for row in rows:
        if row.coverage is not None:
            return row
    return None


# --------------------------------------------------------------------------------------
# Proportionality: is the alert volume survivable?
# --------------------------------------------------------------------------------------


@dataclass
class AlertLoad:
    hours: float
    alerts: int
    by_severity: dict[str, int] = field(default_factory=dict)

    @property
    def per_hour(self) -> float:
        return self.alerts / self.hours if self.hours > 0 else float("nan")

    def as_dict(self) -> dict[str, Any]:
        return {
            "hours": round(self.hours, 1),
            "alerts": self.alerts,
            "per_hour": round(self.per_hour, 2),
            "by_severity": self.by_severity,
        }


def alert_load(events: Iterable[dict[str, Any]], hours: float) -> AlertLoad:
    """Alerts per hour, by severity.

    A four-camera, six-rule pilot producing 10 alerts per hour is not a safety system, it is a
    second job. The threshold to argue about with a customer is their supervisor's spare
    attention, not a product metric -- but the arithmetic belongs in the weekly review.
    """
    events = list(events)
    counts: dict[str, int] = defaultdict(int)
    for event in events:
        counts[str(event.get("severity") or "unknown")] += 1
    return AlertLoad(hours=hours, alerts=len(events), by_severity=dict(counts))
