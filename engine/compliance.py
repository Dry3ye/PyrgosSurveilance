"""Observability gating and three-valued compliance decisions.

This module is the implementation of design principle P2 (never convert uncertainty into an
accusation). It is deliberately boring, deterministic and inspectable: a safety officer must be
able to read the reason an assertion was withheld.

The order of checks matters. Visibility is evaluated before the model's opinion is consulted,
because a confident model on an unobservable crop is still wrong.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .model import AttributeReading, Compliance, Track


# --------------------------------------------------------------------------------------
# Per-attribute observability envelopes
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Envelope:
    """Minimum conditions for asserting anything about one attribute on one person.

    Defaults are set from the resolution arithmetic in docs/01 section 4.2 and the failure
    modes in docs/03 section 9. They are expected to be tuned per site and per camera class.
    """

    min_person_px: float
    min_part_px: float
    max_occlusion: float
    min_blur: float
    min_lux: float
    forbid_truncation: bool = True
    forbid_ir: bool = False


# These numbers make the helmet the resolution bottleneck of the whole system, which is the
# opposite of the intuition. A torso is ~30% of body height and needs 40 px, so a 133 px person
# supports a vest verdict. A head is ~13% of body height and needs 24 px, so a *helmet* verdict
# needs a 180 px person -- about 25 m of standoff on a 1080p camera with a 60 degree lens. The
# head is higher contrast, but silhouette area dominates, so it is budgeted for here rather than
# assumed away. tools/camera_audit.py derives standoff from these same numbers.
ENVELOPES: dict[str, Envelope] = {
    "helmet": Envelope(
        min_person_px=60.0, min_part_px=24.0, max_occlusion=0.35, min_blur=60.0, min_lux=35.0
    ),
    "vest": Envelope(
        min_person_px=70.0, min_part_px=40.0, max_occlusion=0.40, min_blur=55.0, min_lux=45.0
    ),
    "harness": Envelope(
        min_person_px=120.0, min_part_px=60.0, max_occlusion=0.25, min_blur=80.0, min_lux=60.0
    ),
    "glasses": Envelope(
        min_person_px=160.0, min_part_px=18.0, max_occlusion=0.20, min_blur=90.0, min_lux=70.0
    ),
    "gloves": Envelope(
        min_person_px=180.0, min_part_px=22.0, max_occlusion=0.30, min_blur=85.0, min_lux=60.0
    ),
}


# Thresholds above which a *present* reading is accepted and an *absent* reading is credible.
ACCEPT_PRESENT = 0.55
ASSERT_ABSENT = 0.80


@dataclass
class GateResult:
    observable: bool
    reason: str = ""
    detail: str = ""
    metrics: dict[str, float] = field(default_factory=dict)

    def __bool__(self) -> bool:  # convenience
        return self.observable


def check_observability(track: Track, attribute: str, envelope: Envelope | None = None) -> GateResult:
    """Decide whether this (track, attribute) pair is observable enough to assert on."""
    env = envelope or ENVELOPES.get(attribute)
    if env is None:
        return GateResult(False, "no_envelope", f"no observability envelope for '{attribute}'")

    # No reading at all is a different failure from a small region: the classifier did not
    # produce an opinion (model not run, class unsupported, crop invalid). Say so plainly.
    reading: AttributeReading | None = track.attribute(attribute)
    if reading is None:
        return GateResult(False, "no_reading", f"no '{attribute}' reading for this track",
                          {"person_px": round(track.person_px, 1)})

    part_px = reading.part_px
    metrics = {
        "person_px": round(track.person_px, 1),
        "part_px": round(part_px, 1),
        "occlusion": round(track.occlusion, 2),
        "blur": round(track.blur, 1),
        "lux": round(track.lux, 1),
    }

    if track.truncated and env.forbid_truncation:
        return GateResult(False, "truncated", "subject clipped by the frame edge", metrics)
    if track.person_px < env.min_person_px:
        return GateResult(
            False, "too_small_person", f"{track.person_px:.0f}px < {env.min_person_px:.0f}px", metrics
        )
    if part_px < env.min_part_px:
        return GateResult(
            False, "too_small_part", f"{part_px:.0f}px < {env.min_part_px:.0f}px", metrics
        )
    if track.occlusion > env.max_occlusion:
        return GateResult(
            False, "occluded", f"{track.occlusion:.0%} > {env.max_occlusion:.0%}", metrics
        )
    if track.blur < env.min_blur:
        return GateResult(False, "motion_blur", f"{track.blur:.0f} < {env.min_blur:.0f}", metrics)
    if track.lux < env.min_lux:
        return GateResult(False, "too_dark", f"{track.lux:.0f}lx < {env.min_lux:.0f}lx", metrics)
    if not reading.visible:
        return GateResult(False, "region_not_visible", reading.note or "region not visible", metrics)

    return GateResult(True, metrics=metrics)


@dataclass
class Assessment:
    """The outcome of assessing one attribute on one track at one instant."""

    attribute: str
    state: Compliance
    confidence: float
    reason: str
    gate: GateResult

    @property
    def asserts_violation(self) -> bool:
        return self.state is Compliance.NON_COMPLIANT

    def to_dict(self) -> dict[str, object]:
        return {
            "attribute": self.attribute,
            "state": self.state.value,
            "confidence": round(self.confidence, 3),
            "reason": self.reason,
            "metrics": self.gate.metrics,
        }


def assess(track: Track, attribute: str, envelope: Envelope | None = None) -> Assessment:
    """Three-valued assessment of one attribute.

    Order of operations:
      1. Is the region observable at all?  If not -> UNKNOWN (never a violation).
      2. Did the classifier see the item confidently? -> COMPLIANT.
      3. Did the classifier confidently *not* see it, on a visible region? -> NON_COMPLIANT.
      4. Anything in between -> UNKNOWN (we decline to guess).
    """
    gate = check_observability(track, attribute, envelope)
    if not gate.observable:
        return Assessment(attribute, Compliance.UNKNOWN, 0.0, gate.reason, gate)

    reading = track.attribute(attribute)
    if reading is None:  # defensive: check_observability already reported no_reading
        return Assessment(attribute, Compliance.UNKNOWN, 0.0, "no_reading", gate)

    if reading.state is Compliance.COMPLIANT and reading.confidence >= ACCEPT_PRESENT:
        return Assessment(attribute, Compliance.COMPLIANT, reading.confidence, "present", gate)

    if reading.state is Compliance.NON_COMPLIANT and reading.confidence >= ASSERT_ABSENT:
        return Assessment(attribute, Compliance.NON_COMPLIANT, reading.confidence, "confirmed_absent", gate)

    # A confident absence claim that is not confident *enough* is not a violation. It is a
    # thing to look at later, in the training queue.
    if reading.state is Compliance.NON_COMPLIANT and reading.confidence < ASSERT_ABSENT:
        return Assessment(attribute, Compliance.UNKNOWN, reading.confidence, "absent_low_confidence", gate)

    if reading.state is Compliance.COMPLIANT and reading.confidence < ACCEPT_PRESENT:
        return Assessment(attribute, Compliance.UNKNOWN, reading.confidence, "present_low_confidence", gate)

    return Assessment(attribute, Compliance.UNKNOWN, reading.confidence, reading.note or "unspecified", gate)


def coverage(assessments: list[Assessment]) -> dict[str, object]:
    """Summarise how much of a camera's observation time was classifiable.

    The abstention rate is reported as a safety metric, not hidden -- a camera that cannot
    see is a coverage gap, not a compliance success.
    """
    total = len(assessments)
    if total == 0:
        return {"total": 0, "classifiable": 0, "coverage": None, "by_reason": {}}
    reasoned: dict[str, int] = {}
    for a in assessments:
        if a.state is Compliance.UNKNOWN:
            reasoned[a.reason] = reasoned.get(a.reason, 0) + 1
    classifiable = sum(1 for a in assessments if a.state is not Compliance.UNKNOWN)
    return {
        "total": total,
        "classifiable": classifiable,
        "coverage": round(classifiable / total, 3),
        "by_reason": dict(sorted(reasoned.items(), key=lambda kv: -kv[1])),
    }
