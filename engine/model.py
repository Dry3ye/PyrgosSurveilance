"""Core data model for the safety-event reasoning layer.

Everything here is deliberately small and serialisable: the same objects are produced on
an edge node, shipped over a store-and-forward queue, and rendered in the central dashboard.
No third-party dependencies.
"""

from __future__ import annotations

import itertools
import math
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


# --------------------------------------------------------------------------------------
# Enumerations
# --------------------------------------------------------------------------------------


class Compliance(str, Enum):
    """Three-valued compliance state.

    ``UNKNOWN`` is a first-class outcome, not an error. It means the region of interest was
    not observable well enough to make a claim in either direction. Only ``NON_COMPLIANT``
    may raise an alert -- see ``docs/03-ml-and-data-strategy.md`` section 2.
    """

    COMPLIANT = "compliant"
    NON_COMPLIANT = "non_compliant"
    UNKNOWN = "unknown"


class Severity(str, Enum):
    P1 = "P1"  # person in immediate danger
    P2 = "P2"  # active violation, correctable
    P3 = "P3"  # condition / precursor


SEVERITY_ORDER = {Severity.P1: 0, Severity.P2: 1, Severity.P3: 2}


class EventStatus(str, Enum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    ACTIONED = "actioned"
    ESCALATED = "escalated"
    CLOSED = "closed"
    DISMISSED = "dismissed"


class DismissReason(str, Enum):
    """Fixed taxonomy. This list is the training signal -- see docs/01 section 5.4."""

    FALSE_POSITIVE_OCCLUSION = "false_positive_occlusion"
    FALSE_POSITIVE_LIGHTING = "false_positive_lighting"
    FALSE_POSITIVE_ZONE_POLYGON = "false_positive_zone_polygon"
    FALSE_POSITIVE_MODEL = "false_positive_model"
    LEGITIMATE_EXCEPTION = "legitimate_exception"
    ALREADY_CORRECTED = "already_corrected"
    DUPLICATE = "duplicate"
    OTHER = "other"


# --------------------------------------------------------------------------------------
# Geometry
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class BBox:
    """Pixel-space bounding box, origin top-left."""

    x1: float
    y1: float
    x2: float
    y2: float

    @property
    def width(self) -> float:
        return max(0.0, self.x2 - self.x1)

    @property
    def height(self) -> float:
        return max(0.0, self.y2 - self.y1)

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0)

    def iou(self, other: "BBox") -> float:
        ix1, iy1 = max(self.x1, other.x1), max(self.y1, other.y1)
        ix2, iy2 = min(self.x2, other.x2), min(self.y2, other.y2)
        iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
        inter = iw * ih
        union = self.area + other.area - inter
        return inter / union if union > 0 else 0.0

    def head_region(self, fraction: float = 0.22) -> "BBox":
        """Approximate head crop: the top band of a person box, inset slightly."""
        inset = self.width * 0.18
        return BBox(
            self.x1 + inset,
            self.y1,
            self.x2 - inset,
            self.y1 + self.height * fraction,
        )

    def torso_region(self) -> "BBox":
        top, bottom = self.height * 0.18, self.height * 0.62
        inset = self.width * 0.10
        return BBox(self.x1 + inset, self.y1 + top, self.x2 - inset, self.y1 + bottom)


# --------------------------------------------------------------------------------------
# Observations
# --------------------------------------------------------------------------------------


@dataclass
class AttributeReading:
    """One PPE attribute as reported by the per-crop classifier.

    ``state`` is what the model *believes*. Whether that belief is strong enough to assert
    is decided downstream by ``engine.compliance`` -- the model never decides alone.
    """

    name: str
    state: Compliance
    confidence: float
    part_px: float = 0.0
    visible: bool = True
    note: str = ""


@dataclass
class Track:
    """A tracked person on one camera. IDs are camera-local and expire."""

    track_id: str
    camera_id: str
    bbox: BBox
    person_confidence: float = 0.9
    attributes: dict[str, AttributeReading] = field(default_factory=dict)
    zones: tuple[str, ...] = ()
    world_pos: tuple[float, float] | None = None
    world_sigma_m: float | None = None
    edge_distance_m: float | None = None
    # Observability inputs
    occlusion: float = 0.0          # 0..1 estimated fraction of the person occluded
    blur: float = 120.0             # variance-of-Laplacian proxy; higher is sharper
    lux: float = 400.0              # local illumination proxy
    truncated: bool = False         # clipped by the frame edge
    torso_upright: float = 1.0      # 1.0 upright, 0.0 horizontal (for person-down)

    @property
    def person_px(self) -> float:
        return self.bbox.height

    def attribute(self, name: str) -> AttributeReading | None:
        return self.attributes.get(name)

    def is_upright(self, threshold: float = 0.35) -> bool:
        return self.torso_upright >= threshold


@dataclass
class Frame:
    """One analysis tick for one camera."""

    camera_id: str
    ts: float
    tracks: list[Track] = field(default_factory=list)
    scene_ok: bool = True
    calibration_sigma_m: float | None = 0.25
    scene_notes: tuple[str, ...] = ()


# --------------------------------------------------------------------------------------
# Events
# --------------------------------------------------------------------------------------


_event_counter = itertools.count(1)


def _new_event_id() -> str:
    return f"EV-{next(_event_counter):06d}"


@dataclass
class AuditEntry:
    ts: float
    actor: str
    action: str
    detail: str = ""


@dataclass
class Evidence:
    """What a supervisor sees. Kept intentionally minimal in this reference implementation."""

    clip_pre_s: float = 10.0
    clip_post_s: float = 5.0
    annotated: bool = True
    bbox: BBox | None = None
    zone_outline: tuple[tuple[float, float], ...] = ()
    frame_ts: float = 0.0


@dataclass
class Event:
    """A hazard observation, with a full lifecycle and audit trail."""

    rule_id: str
    rule_version: int
    camera_id: str
    severity: Severity
    description: str
    ts: float
    confidence: float
    observability: dict[str, Any] = field(default_factory=dict)
    zone: str | None = None
    track_id: str | None = None
    basis: str = "site_policy"
    evidence: Evidence = field(default_factory=Evidence)
    event_id: str = field(default_factory=_new_event_id)
    status: EventStatus = EventStatus.OPEN
    confirmed_ts: float = 0.0      # when persistence was satisfied; ts is when the condition began
    last_seen_ts: float = 0.0
    escalate_after_s: float | None = 300.0
    escalated: bool = False
    dismiss_reason: str | None = None
    audit: list[AuditEntry] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.last_seen_ts:
            self.last_seen_ts = self.ts
        if not self.audit:
            self.audit.append(
                AuditEntry(ts=self.ts, actor="engine", action="created", detail=self.rule_id)
            )

    # -- lifecycle ---------------------------------------------------------------------

    def _transition(self, status: EventStatus, actor: str, action: str, detail: str = "", ts: float | None = None) -> None:
        self.status = status
        self.audit.append(
            AuditEntry(ts=self.ts if ts is None else ts, actor=actor, action=action, detail=detail)
        )

    def acknowledge(self, actor: str, ts: float) -> None:
        if self.status in (EventStatus.CLOSED, EventStatus.DISMISSED):
            raise ValueError("cannot acknowledge a closed event")
        self._transition(EventStatus.ACKNOWLEDGED, actor, "acknowledged", ts=ts)

    def action(self, actor: str, ts: float, note: str = "") -> None:
        self._transition(EventStatus.ACTIONED, actor, "action_taken", detail=note, ts=ts)

    def close(self, actor: str, ts: float, note: str = "") -> None:
        self._transition(EventStatus.CLOSED, actor, "closed", detail=note, ts=ts)

    def dismiss(self, actor: str, ts: float, reason: DismissReason, note: str = "") -> None:
        self.dismiss_reason = reason.value
        self._transition(EventStatus.DISMISSED, actor, "dismissed", detail=f"{reason.value} {note}".strip(), ts=ts)

    def escalate(self, actor: str, ts: float, to: str) -> None:
        if self.escalated:
            return
        self.escalated = True
        self._transition(EventStatus.ESCALATED, actor, "escalated", detail=to, ts=ts)

    def maybe_escalate(self, now: float, to: str = "site_safety") -> bool:
        """Escalate if nobody has acknowledged within the SLA. Returns True if escalated."""
        if self.escalate_after_s is None or self.escalated:
            return False
        if self.status not in (EventStatus.OPEN,):
            return False
        if now - self.ts >= self.escalate_after_s:
            self.escalate("engine", now, to)
            return True
        return False

    @property
    def is_open(self) -> bool:
        return self.status not in (EventStatus.CLOSED, EventStatus.DISMISSED)

    @property
    def age_s(self) -> float:
        return self.last_seen_ts - self.ts

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "rule_id": self.rule_id,
            "rule_version": self.rule_version,
            "camera_id": self.camera_id,
            "severity": self.severity.value,
            "description": self.description,
            "ts": self.ts,
            "confirmed_ts": self.confirmed_ts or self.ts,
            "last_seen_ts": self.last_seen_ts,
            "confidence": round(self.confidence, 3),
            "observability": self.observability,
            "zone": self.zone,
            "track_id": self.track_id,
            "basis": self.basis,
            "status": self.status.value,
            "escalated": self.escalated,
            "escalate_after_s": self.escalate_after_s,
            "dismiss_reason": self.dismiss_reason,
            "age_s": round(self.age_s, 1),
            "audit": [
                {"ts": a.ts, "actor": a.actor, "action": a.action, "detail": a.detail}
                for a in self.audit
            ],
            "evidence": {
                "clip_pre_s": self.evidence.clip_pre_s,
                "clip_post_s": self.evidence.clip_post_s,
                "annotated": self.evidence.annotated,
                "bbox": None
                if self.evidence.bbox is None
                else [
                    self.evidence.bbox.x1,
                    self.evidence.bbox.y1,
                    self.evidence.bbox.x2,
                    self.evidence.bbox.y2,
                ],
                "zone_outline": list(self.evidence.zone_outline),
                "frame_ts": self.evidence.frame_ts,
            },
        }


@dataclass
class Suppressed:
    """An observation the system declined to alert on, and why.

    These are deliberately first-class: the ratio of suppressed-to-alerted observations is
    the honest measure of how much of the site the system can actually see.
    """

    ts: float
    camera_id: str
    rule_id: str
    track_id: str
    reason: str
    detail: str = ""
    person_px: float = 0.0
    occlusion: float = 0.0
    zone: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts,
            "camera_id": self.camera_id,
            "rule_id": self.rule_id,
            "track_id": self.track_id,
            "reason": self.reason,
            "detail": self.detail,
            "person_px": round(self.person_px, 1),
            "occlusion": round(self.occlusion, 2),
            "zone": self.zone,
        }


def now() -> float:
    return time.time()
