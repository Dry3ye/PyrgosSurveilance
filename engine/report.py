"""Build the payload for the operator-board demo.

The point of the demo is not to show detections. It is to show three things a vendor deck
usually hides:

  1. what the system declined to alert on, and why;
  2. how much of each camera's observation time was actually classifiable;
  3. what happens to an alert that nobody acknowledges.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from .engine import Engine
from .model import Event, Severity
from .rules import RuleSet
from .runner import RunResult
from .scenarios import START_TS, Scenario
from .site import Site

REASON_EXPLANATIONS = {
    "occluded": "The person or the PPE region was covered — a rebar bundle, a stack, a passing vehicle. "
                "The system cannot see enough to make a claim in either direction.",
    "too_small_person": "The person was below the resolvable size for this camera and this attribute. "
                        "Nobody can see a 20-pixel helmet; the right answer is 'unknown'.",
    "too_small_part": "The person was visible, but the specific region (head, torso, hand) was too small "
                      "to classify reliably.",
    "truncated": "The subject was clipped by the frame edge, so part of the body is out of view.",
    "too_dark": "Local illumination below the operating envelope for that attribute.",
    "motion_blur": "Insufficient local sharpness — fast movement or a smeared lens.",
    "absent_low_confidence": "The classifier leaned toward 'absent' but not strongly enough to accuse anyone.",
    "present_low_confidence": "A positive reading that was not confident enough to record as compliance.",
    "within_error_band": "The measured distance sits inside the calibration error band. Asserting either "
                         "way would be a coin flip, so the system abstains.",
    "calibration_too_coarse": "The camera's calibration error exceeds what this rule requires. The rule "
                              "refuses to assert on this camera rather than fire unreliably.",
    "no_geometry": "No usable homography for this camera, so metric distance is unavailable.",
    "region_not_visible": "The model reported that the region of interest was not visible in the crop.",
    "no_reading": "No reading was produced for this attribute on this track.",
}


def _fmt_clock(ts: float, t0: float) -> str:
    delta = max(0.0, ts - t0)
    minutes, seconds = divmod(int(delta), 60)
    return f"{minutes:02d}:{seconds:02d}"


def _event_payload(event: Event, t0: float) -> dict[str, Any]:
    latency = (event.confirmed_ts or event.ts) - event.ts
    bbox = event.evidence.bbox
    return {
        "event_id": event.event_id,
        "rule_id": event.rule_id,
        "severity": event.severity.value,
        "status": event.status.value,
        "description": event.description,
        "camera": event.camera_id,
        "zone": event.zone,
        "basis": event.basis,
        "confidence": round(event.confidence, 2),
        "ts_label": _fmt_clock(event.ts, t0),
        "confirmed_in_s": round(latency, 1),
        "duration_s": round(event.age_s, 1),
        "escalate_after_s": event.escalate_after_s,
        "escalated": event.escalated,
        "observability": event.observability,
        "bbox": None if bbox is None else [round(bbox.x1), round(bbox.y1), round(bbox.x2), round(bbox.y2)],
        "audit": [
            {"at": _fmt_clock(a.ts, t0), "actor": a.actor, "action": a.action, "detail": a.detail}
            for a in event.audit
        ],
        "dismiss_reason": event.dismiss_reason,
    }


def build_payload(scenario: Scenario, result: RunResult, rules: RuleSet, site: Site) -> dict[str, Any]:
    t0 = scenario.frames[0].ts if scenario.frames else START_TS
    events = sorted(result.events, key=lambda e: (e.severity.value, e.ts))

    # Group declined observations by (rule, reason) with a representative example.
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for item in result.engine.suppressed:
        key = (item.rule_id, item.reason)
        entry = groups.setdefault(
            key,
            {
                "rule_id": item.rule_id,
                "reason": item.reason,
                "count": 0,
                "cameras": Counter(),
                "example": item.detail,
                "person_px": item.person_px,
                "occlusion": item.occlusion,
            },
        )
        entry["count"] += 1
        entry["cameras"][item.camera_id] += 1

    declined = []
    for entry in sorted(groups.values(), key=lambda g: -g["count"]):
        declined.append(
            {
                "rule_id": entry["rule_id"],
                "reason": entry["reason"],
                "count": entry["count"],
                "cameras": ", ".join(sorted(entry["cameras"])),
                "example": entry["example"],
                "person_px": entry["person_px"],
                "explanation": REASON_EXPLANATIONS.get(entry["reason"], ""),
            }
        )

    coverage = []
    for camera in site.cameras:
        report = result.coverage.get(camera.id)
        if report is None:
            continue
        coverage.append(
            {
                "camera": camera.id,
                "name": camera.name,
                "grade": camera.grade,
                "resolution": camera.resolution,
                "calibrated": camera.calibration.metric_rules_allowed,
                "coverage": report["coverage"],
                "classifiable": report["classifiable"],
                "total": report["total"],
                "by_reason": report["by_reason"],
            }
        )

    rule_payload = [
        {
            "id": rule.id,
            "version": rule.version,
            "severity": rule.severity.value,
            "kind": rule.kind,
            "basis": rule.basis,
            "zone_class": rule.zone_class,
            "attribute": rule.attribute,
            "persistence_s": rule.persistence_s,
            "cooldown_s": rule.cooldown_s,
            "escalate_after_s": rule.escalate_after_s,
            "max_distance_m": rule.max_distance_m,
            "max_sigma_m": rule.max_sigma_m,
            "enabled": rule.enabled,
            "description": rule.description,
            "notes": rule.notes,
        }
        for rule in rules
    ]

    severity_counts = Counter(e.severity.value for e in events if e.rule_id != "system.coverage")
    latencies = [(e.confirmed_ts or e.ts) - e.ts for e in events if e.rule_id != "system.coverage"]

    return {
        "site": {"id": site.id, "name": site.name, "timezone": site.timezone},
        "scenario": {
            "name": scenario.name,
            "description": scenario.description,
            "frames": result.frames,
            "duration_label": _fmt_clock(scenario.frames[-1].ts, t0) if scenario.frames else "00:00",
            "camera_count": len(site.cameras),
        },
        "kpis": {
            "alerts": len([e for e in events if e.rule_id != "system.coverage"]),
            "p1": severity_counts.get("P1", 0),
            "p2": severity_counts.get("P2", 0),
            "escalated": len([e for e in events if e.escalated]),
            "declined": len(result.engine.suppressed),
            "mean_confirm_s": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
            "coverage_min": min((c["coverage"] for c in coverage if c["coverage"] is not None), default=None),
        },
        "events": [_event_payload(e, t0) for e in events],
        "declined": declined,
        "coverage": coverage,
        "rules": rule_payload,
        "findings": _site_findings(site, rules),
    }


def _site_findings(site: Site, rules: RuleSet) -> list[dict[str, str]]:
    from .site import audit_site

    return audit_site(site, rules)


def severity_summary(events: list[Event]) -> dict[str, int]:
    counter = Counter(e.severity for e in events)
    return {s.value: counter.get(s, 0) for s in Severity}


def group_declines_by_rule(suppressed) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for item in suppressed:
        out[item.rule_id][item.reason] += 1
    return {k: dict(v) for k, v in out.items()}
