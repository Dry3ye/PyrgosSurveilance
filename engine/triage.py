"""Turn dismissals into a work queue -- and argue with the reason codes on the way out.

Dispositions are the only labelled data the system generates for free (`docs/10` §5). This module
exports them for annotation and, more importantly, decides *who should look at each one*, because a
queue that says "2,400 dismissals" is not work, it is a filing cabinet.

Two things make this more than a database dump:

**Reason codes are cross-checked against what the camera recorded.** A supervisor who dismisses with
`false_positive_occlusion` when the engine measured occlusion at 0.05 is telling us something -- most
likely that the dismissal UI offered four buttons and one of them was nearest, which means the label
is poisoned. Those items are flagged as conflicts and routed to a human, not into a training set. A
small number of confidently wrong labels costs more than no labels at all.

**Sampling is deterministic.** Near-identical frames collapse into buckets and only a few survive
per bucket, chosen by a stable hash of the event id. Re-running the export produces the same dataset
from the same store, so "which frames were in the March dataset" has an answer, and a model trained
on it can be reproduced.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

# Observability envelopes the runtime enforces (mirrors engine/compliance.py). Duplicated as
# literals on purpose: this module reports on what the runtime *should* have gated, so it must not
# silently inherit a change to the gate.
_HELMET_MIN_PERSON_PX = 60.0
_VEST_MIN_PERSON_PX = 70.0
_MIN_LUX = 35.0


@dataclass(frozen=True)
class Route:
    key: str
    owner: str
    task: str
    description: str


ROUTES: dict[str, Route] = {
    "model": Route(
        "model",
        "ML team",
        "verify the attribute against the frame",
        "A confident presence/absence call that a supervisor judged wrong with nothing visibly "
        "degraded. This is the only reason code that should change the model.",
    ),
    "envelope": Route(
        "envelope",
        "ML team",
        "re-derive the resolution/threshold boundary",
        "The reading was at the edge of what this attribute can be assessed at. Either the envelope "
        "is too permissive for this camera, or the sensor geometry needs changing.",
    ),
    "camera": Route(
        "camera",
        "solutions engineering",
        "re-audit the camera (docs/09)",
        "The image itself is degraded -- occlusion, glare, blur, contamination. No model change "
        "fixes this; the fix is physical.",
    ),
    "configuration": Route(
        "configuration",
        "solutions engineering",
        "check the zone polygon against the site plan",
        "The person was inside a polygon they should not have been, or outside one they should "
        "have been in. This is a mapping error, and it reruns silently every day until it is fixed.",
    ),
    "rule_logic": Route(
        "rule_logic",
        "safety lead + product",
        "decide whether the exception should be modelled",
        "A real observation that a competent person judged not actionable. Either the rule needs a "
        "permitted-task exception, or the zone class is wrong. Dismissing it weekly is not a fix.",
    ),
    "dedupe": Route(
        "dedupe",
        "product",
        "confirm the per-subject dedupe key",
        "The same sustained condition reported twice. Repeated duplicates erode trust faster than "
        "false positives do, because they look like the system is not paying attention.",
    ),
    "manual": Route(
        "manual",
        "safety lead",
        "classify the dismissal",
        "Dismissed without a usable reason code. These are re-shown to the supervisor with the "
        "frame attached: an unexplained dismissal is a gap in the record, not a label.",
    ),
}

REASON_ROUTES: dict[str, str] = {
    "false_positive_model": "model",
    "false_positive_occlusion": "envelope",
    "false_positive_lighting": "envelope",
    "false_positive_zone_polygon": "configuration",
    "legitimate_exception": "rule_logic",
    "duplicate": "dedupe",
    "already_corrected": "none",
    "other": "manual",
}

# Reasons that carry no learning signal. Counted and reported, never exported.
EXCLUDED_REASONS = frozenset({"already_corrected"})


@dataclass
class TriageItem:
    event_id: str
    run_id: str
    rule_id: str
    camera_id: str
    zone: str | None
    severity: str
    reason: str
    route: str
    priority: float
    ts: float
    observability: dict[str, Any]
    evidence: dict[str, Any]
    conflicts: list[str] = field(default_factory=list)
    task: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "run_id": self.run_id,
            "rule_id": self.rule_id,
            "camera_id": self.camera_id,
            "zone": self.zone,
            "severity": self.severity,
            "dismiss_reason": self.reason,
            "route": self.route,
            "owner": ROUTES[self.route].owner,
            "task": self.task,
            "priority": round(self.priority, 2),
            "ts": self.ts,
            "observability": self.observability,
            "evidence": self.evidence,
            "conflicts": self.conflicts,
        }

    @property
    def bucket(self) -> tuple:
        """Coarse grouping so near-identical frames collapse instead of flooding the queue."""
        obs = self.observability or {}
        person_px = float(obs.get("person_px") or 0.0)
        occlusion = float(obs.get("occlusion") or 0.0)
        return (
            self.rule_id,
            self.camera_id,
            self.reason,
            _band(person_px, (60.0, 90.0, 140.0)),
            _band(occlusion, (0.15, 0.35, 0.6)),
        )

    @property
    def stable_key(self) -> str:
        return hashlib.sha256(f"{self.run_id}:{self.event_id}".encode()).hexdigest()


def _band(value: float, edges: tuple[float, ...]) -> int:
    for index, edge in enumerate(edges):
        if value < edge:
            return index
    return len(edges)


def _conflicts(item: dict[str, Any]) -> list[str]:
    """Reasons that contradict the measurements recorded at the same moment.

    Each of these is a real class of defect, and each is cheap to detect at export time. Exporting
    a contradicted label trains the model to reproduce the supervisor's mistake.
    """
    reason = item.get("dismiss_reason") or ""
    obs = item.get("observability") or {}
    out: list[str] = []

    occlusion = obs.get("occlusion")
    if reason == "false_positive_occlusion" and occlusion is not None and float(occlusion) < 0.25:
        out.append(
            f"dismissed as occlusion, but the engine measured occlusion={float(occlusion):.2f}: "
            "either the reason code or the occlusion estimate is wrong"
        )

    lux = obs.get("lux")
    if reason == "false_positive_lighting" and lux is not None and float(lux) >= _MIN_LUX:
        out.append(
            f"dismissed as lighting, but local illumination was {float(lux):.0f} (above the "
            f"{_MIN_LUX:.0f} operating minimum)"
        )

    if reason == "false_positive_model":
        person_px = obs.get("person_px")
        threshold = (
            _VEST_MIN_PERSON_PX if "vest" in str(item.get("rule_id")) else _HELMET_MIN_PERSON_PX
        )
        if person_px is not None and float(person_px) < threshold:
            out.append(
                f"dismissed as a model error at {float(person_px):.0f} px, below the "
                f"{threshold:.0f} px envelope: the reading should never have been asserted, so the "
                "defect is in the observability gate, not the classifier"
            )

    if reason == "false_positive_zone_polygon" and not item.get("zone"):
        out.append("dismissed as a zone polygon problem, but the event carries no zone")

    if not reason or reason == "other":
        out.append("no usable reason code: the dismissal cannot be turned into a label")

    return out


def _priority(item: dict[str, Any], conflicts: list[str], reason_counts: Counter) -> float:
    score = 1.0
    score += 2.0 * len(conflicts)
    if reason_counts.get(item.get("dismiss_reason"), 0) <= 2:
        score += 1.0  # a rare reason code is either a new defect class or a mis-click
    if str(item.get("severity")) == "P1":
        score += 0.5  # a dismissed immediate-danger alert deserves a second look
    return score


@dataclass
class TriageQueue:
    items: list[TriageItem] = field(default_factory=list)
    excluded: Counter = field(default_factory=Counter)
    collapsed: int = 0
    total_dismissed: int = 0
    max_per_bucket: int = 3

    def by_route(self) -> dict[str, list[TriageItem]]:
        grouped: dict[str, list[TriageItem]] = defaultdict(list)
        for item in self.items:
            grouped[item.route].append(item)
        return dict(grouped)

    def manifest(self) -> dict[str, Any]:
        routes = Counter(item.route for item in self.items)
        conflicts = sum(1 for item in self.items if item.conflicts)
        return {
            "format_version": 1,
            "dataset_hash": self.dataset_hash(),
            "dismissed_total": self.total_dismissed,
            "exported": len(self.items),
            "excluded": dict(self.excluded),
            "collapsed_as_duplicate_bucket": self.collapsed,
            "max_per_bucket": self.max_per_bucket,
            "by_route": {
                key: {"count": routes[key], "owner": ROUTES[key].owner, "task": ROUTES[key].task}
                for key in sorted(routes)
            },
            "conflicting_reason_codes": conflicts,
            "privacy": (
                "Items reference a bbox and a frame timestamp, not a person. Review frames before "
                "they leave the site; blur faces where identity is not needed for the label "
                "(docs/08 section 8). Audio is never captured."
            ),
            "note": (
                "Reason codes are operator behaviour, not ground truth. Conflicting items are "
                "flagged for a human and must not be exported to a training set until resolved."
            ),
        }

    def dataset_hash(self) -> str:
        """Stable fingerprint of the exported selection, so a model's training set is traceable."""
        parts = [
            f"{item.event_id}|{item.reason}|{round(float((item.observability or {}).get('person_px') or 0), 1)}"
            for item in sorted(self.items, key=lambda i: (i.run_id, i.event_id))
        ]
        return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]

    def to_jsonl(self) -> str:
        return "\n".join(json.dumps(item.to_dict(), sort_keys=True) for item in self.items)

    def csv_rows(self) -> list[dict[str, Any]]:
        """Flat form for spreadsheet-bound safety teams, who will ask for it anyway."""
        rows = []
        for item in self.items:
            obs = item.observability or {}
            rows.append(
                {
                    "event_id": item.event_id,
                    "run_id": item.run_id,
                    "rule_id": item.rule_id,
                    "camera_id": item.camera_id,
                    "zone": item.zone or "",
                    "severity": item.severity,
                    "dismiss_reason": item.reason,
                    "route": item.route,
                    "owner": ROUTES[item.route].owner,
                    "task": item.task,
                    "priority": round(item.priority, 2),
                    "person_px": obs.get("person_px", ""),
                    "occlusion": obs.get("occlusion", ""),
                    "blur": obs.get("blur", ""),
                    "lux": obs.get("lux", ""),
                    "conflicts": " | ".join(item.conflicts),
                }
            )
        return rows


def build_queue(
    events: Iterable[dict[str, Any]],
    max_per_bucket: int = 3,
) -> TriageQueue:
    """Select dismissals worth a human's attention, deterministically."""
    dismissed = [e for e in events if e.get("status") == "dismissed"]
    queue = TriageQueue(max_per_bucket=max_per_bucket, total_dismissed=len(dismissed))

    reason_counts = Counter(e.get("dismiss_reason") for e in dismissed)

    candidates: list[TriageItem] = []
    for event in dismissed:
        reason = event.get("dismiss_reason") or "other"
        if reason in EXCLUDED_REASONS:
            queue.excluded[reason] += 1
            continue
        route = REASON_ROUTES.get(reason, "manual")
        if route not in ROUTES:
            queue.excluded[f"unknown_reason:{reason}"] += 1
            continue
        conflicts = _conflicts(event)
        candidates.append(
            TriageItem(
                event_id=str(event.get("event_id")),
                run_id=str(event.get("run_id") or ""),
                rule_id=str(event.get("rule_id")),
                camera_id=str(event.get("camera_id")),
                zone=event.get("zone"),
                severity=str(event.get("severity")),
                reason=reason,
                route=route,
                priority=_priority(event, conflicts, reason_counts),
                ts=float(event.get("ts") or 0.0),
                observability=dict(event.get("observability") or {}),
                evidence=dict(event.get("evidence") or {}),
                conflicts=conflicts,
                task=ROUTES[route].task,
            )
        )

    # Deterministic selection: sort by priority then by a hash of the id, so the same store always
    # yields the same dataset, and re-running an export after a week does not reshuffle history.
    candidates.sort(key=lambda item: (-item.priority, item.stable_key))

    per_bucket: Counter = Counter()
    for item in candidates:
        key = item.bucket
        if per_bucket[key] >= max_per_bucket and item.priority < 3.0:
            queue.collapsed += 1
            continue
        per_bucket[key] += 1
        queue.items.append(item)

    queue.items.sort(key=lambda item: (-item.priority, -item.ts))
    return queue
