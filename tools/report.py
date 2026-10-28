#!/usr/bin/env python3
"""Weekly operating report from the event store.

    python3 tools/report.py out/events.db
    python3 tools/report.py out/events.db --json
    python3 tools/report.py out/events.db --markdown > report.md

This is the artefact the pilot sponsor actually reads, and the one the safety manager argues with.
It is written to be arguable: every number carries its denominator, its sample size and -- for
precision -- its confidence interval, plus an explicit statement of what the number cannot tell you.

The closing section is a list of decisions, not observations. A report that ends in "coverage was
29% on cam-02" has failed; "cam-02 has been below the gate for three weeks: re-aim it or remove it
from the rule set" is a report.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import metrics  # noqa: E402
from engine.store import EventStore  # noqa: E402

# From docs/01: the MVP ships at >= 85% alert precision or the detection does not ship.
PRECISION_FLOOR = 0.85
# From docs/09: below this, a camera is not adequate for the job it was given.
COVERAGE_GATE = 0.60
# From docs/01 section 5.4: a P1 nobody acknowledges within five minutes is escalated.
DEFAULT_SLA_S = 300.0


def _pct(value: float | None, digits: int = 0) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def _num(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def build_report(store: EventStore, sla_s: float = DEFAULT_SLA_S) -> dict:
    events = [e for e in store.events() if not e["rule_id"].startswith("system.")]
    system_events = [e for e in store.events() if e["rule_id"].startswith("system.")]
    audit = store.audit_trail()
    coverage = store.coverage()
    suppression = store.suppression_summary()

    hours = 0.0
    runs = [dict(r) for r in store._conn.execute("SELECT * FROM runs")]
    for run in runs:
        # `is not None`, not truthiness: a run that legitimately starts at t=0 contributed zero
        # hours and silently understated the denominator.
        if run["ended_ts"] is not None and run["started_ts"] is not None:
            hours += max(0.0, run["ended_ts"] - run["started_ts"]) / 3600.0

    overall = metrics.summarise(events)
    # System/coverage events are not safety observations and must not move the precision figure.
    load = metrics.alert_load(events, hours=hours)
    response = metrics.response_stats(events, audit, sla_s=sla_s)
    coverage_rows = metrics.coverage_rows(coverage)

    rules = []
    for rule_id, summary in sorted(metrics.by_rule(events).items()):
        by_sev = [e for e in events if e["rule_id"] == rule_id]
        rules.append(
            {
                "rule_id": rule_id,
                "severity": sorted({e["severity"] for e in by_sev})[0] if by_sev else "—",
                **summary.as_dict(),
            }
        )

    cameras = []
    for row in coverage_rows:
        camera_events = [e for e in events if e["camera_id"] == row.camera_id]
        summary = metrics.summarise(camera_events)
        cameras.append(
            {
                "camera_id": row.camera_id,
                "classifiable": row.classifiable,
                "total": row.total,
                "coverage": None if row.coverage is None else round(row.coverage, 3),
                "adequate": row.is_adequate,
                "alerts": summary.total,
                "precision": summary.precision,
            }
        )

    top_reasons: dict[str, int] = {}
    for row in suppression:
        top_reasons[row["reason"]] = top_reasons.get(row["reason"], 0) + row["count"]

    unresolved_p1 = sum(
        1
        for e in events
        if e["severity"] == "P1" and metrics.classify(e) == metrics.Disposition.UNRESOLVED
    )

    return {
        "period_hours": round(hours, 2),
        "runs": len(runs),
        "ruleset_hashes": sorted({r["ruleset_hash"] for r in runs}),
        "model_versions": sorted({r["model_version"] for r in runs}),
        "overall": overall.as_dict(),
        "load": load.as_dict(),
        "response": response.as_dict(),
        "rules": rules,
        "cameras": cameras,
        "declined_total": sum(top_reasons.values()),
        "declined_by_reason": dict(sorted(top_reasons.items(), key=lambda kv: -kv[1])),
        "system_events": len(system_events),
        "unresolved": overall.total - overall.decided,
        "open_events": sum(1 for e in events if e["status"] == "open"),
        "caveat": metrics.PRECISION_PROXY_CAVEAT,
        "unresolved_p1": unresolved_p1,
        "actions": _ordered(_actions(rules, cameras, response, load, overall, unresolved_p1)),
    }


def _actions(rules, cameras, response, load, overall, unresolved_p1: int) -> list[dict[str, str]]:
    """Turn the numbers into decisions. Ordered by what costs the most if it is ignored."""
    actions: list[dict[str, str]] = []

    if unresolved_p1:
        actions.append(
            {
                "priority": "high",
                "subject": "P1 response",
                "action": (
                    f"{unresolved_p1} P1 alert(s) — immediate-danger events — have no recorded human "
                    "decision. This is the one number in the report that is a safety problem rather "
                    "than a product problem: either the alert did not reach anyone, or it reached "
                    "someone who did not act. Resolve both before the next shift."
                ),
            }
        )

    for camera in cameras:
        if camera["coverage"] is not None and camera["coverage"] < COVERAGE_GATE:
            actions.append(
                {
                    "priority": "high",
                    "subject": camera["camera_id"],
                    "action": (
                        f"Coverage {_pct(camera['coverage'])} is below the {_pct(COVERAGE_GATE)} gate "
                        f"({camera['classifiable']}/{camera['total']} assessments decidable). Re-aim, "
                        "add a near-field camera, or remove the unsupportable rules from this camera. "
                        "A camera that mostly abstains looks deployed and protects nobody."
                    ),
                }
            )

    # Decisions are driven by the confidence interval, not the point estimate. With few alerts a
    # point estimate is noise in both directions, and the interval says which way the evidence
    # has actually settled.
    for rule in rules:
        if rule["decided"] == 0:
            continue
        point = rule["precision"] or 0.0
        low, high = rule["precision_ci"] or (0.0, 1.0)
        if high < PRECISION_FLOOR:
            actions.append(
                {
                    "priority": "high",
                    "subject": rule["rule_id"],
                    "action": (
                        f"Precision {_pct(point)} ({rule['decided']} judged, 95% CI "
                        f"{_pct(low)}–{_pct(high)}) — the interval is entirely below the "
                        f"{_pct(PRECISION_FLOOR)} floor, so this is demonstrated, not suspected. Pull "
                        "the dismissals, find the dominant reason code, and fix the rule or switch it "
                        "off until it is fixed."
                    ),
                }
            )
        elif point < PRECISION_FLOOR:
            actions.append(
                {
                    "priority": "medium",
                    "subject": rule["rule_id"],
                    "action": (
                        f"Precision {_pct(point)} on {rule['decided']} judged alerts is below the "
                        f"{_pct(PRECISION_FLOOR)} floor, but the interval ({_pct(low)}–{_pct(high)}) "
                        "has not settled. Watch it: if the next batch looks like this one, it fails."
                    ),
                }
            )
        elif low < PRECISION_FLOOR:
            actions.append(
                {
                    "priority": "medium",
                    "subject": rule["rule_id"],
                    "action": (
                        f"{rule['decided']} judged alerts, point estimate {_pct(point)}, but the 95% "
                        f"interval ({_pct(low)}–{_pct(high)}) still includes the "
                        f"{_pct(PRECISION_FLOOR)} floor. Keep it running and do not quote a precision "
                        "figure for it yet."
                    ),
                }
            )

    if response.acknowledged + response.never_acknowledged:
        ignored = response.never_acknowledged / (response.acknowledged + response.never_acknowledged)
        if ignored > 0.25:
            actions.append(
                {
                    "priority": "high",
                    "subject": "escalation",
                    "action": (
                        f"{_pct(ignored)} of alerts got no human response at all. Either the "
                        "route is wrong (nobody is watching that channel) or the volume is already "
                        "past what the shift can absorb. Fix this before adding detections."
                    ),
                }
            )
        if response.within_sla_rate is not None and response.within_sla_rate < 0.8:
            actions.append(
                {
                    "priority": "medium",
                    "subject": "sla",
                    "action": (
                        f"Only {_pct(response.within_sla_rate)} of acknowledged alerts were picked up "
                        f"within the {response.sla_s:.0f} s SLA (median "
                        f"{_num(response.median_s)} s, p90 {_num(response.p90_s)} s). Escalation is "
                        "working; staffing or routing is not."
                    ),
                }
            )

    if load.per_hour == load.per_hour and load.per_hour > 6:  # not NaN
        actions.append(
            {
                "priority": "medium",
                "subject": "alert volume",
                "action": (
                    f"{load.per_hour:.1f} alerts per hour across the pilot. Above roughly 6/h a "
                    "supervisor starts triaging by intuition, which is where alert fatigue becomes "
                    "a safety problem rather than a UX one. Raise the persistence windows before "
                    "adding rules."
                ),
            }
        )

    if overall.decided == 0 and overall.total:
        actions.append(
            {
                "priority": "high",
                "subject": "process",
                "action": (
                    "No alert has been dispositioned yet. Until supervisors ack, action or dismiss "
                    "with a reason code, there is no precision measurement and no training signal: "
                    "the pilot is producing video, not data."
                ),
            }
        )

    if not actions:
        actions.append(
            {
                "priority": "none",
                "subject": "pilot",
                "action": "Every rule is above the floor and every camera above the gate. Hold, and "
                "watch the trend rather than the level.",
            }
        )
    return actions


def _ordered(actions: list[dict[str, str]]) -> list[dict[str, str]]:
    rank = {"high": 0, "medium": 1, "none": 2}
    return sorted(actions, key=lambda a: rank.get(a["priority"], 3))


def render_markdown(report: dict) -> str:
    out: list[str] = []
    add = out.append

    add("# Weekly safety monitoring report")
    add("")
    add(
        f"Period: **{report['period_hours']:.1f} hours** across **{report['runs']} run(s)** · "
        f"model: `{', '.join(report['model_versions']) or 'none'}` · "
        f"ruleset: `{', '.join(report['ruleset_hashes']) or 'none'}`"
    )
    add("")
    add(
        "> **Read the caveat before the numbers.** " + report["caveat"]
    )
    add("")

    overall = report["overall"]
    add("## 1. Headline")
    add("")
    add("| Measure | Value | Denominator |")
    add("|---|---|---|")
    add(f"| Alerts raised | {overall['total']} | {report['period_hours']:.1f} h |")
    add(
        f"| Alert rate | {report['load']['per_hour']:.1f} / hour | pilot cameras |"
    )
    add(f"| Judged by a supervisor | {overall['decided']} | {overall['total']} raised |")
    add(
        f"| Precision proxy | {_pct(overall['precision'])} "
        f"({_pct(overall['precision_ci'][0])}–{_pct(overall['precision_ci'][1])} at 95%) | "
        f"{overall['decided']} judged |"
        if overall["precision"] is not None
        else "| Precision proxy | not yet measurable | 0 judged |"
    )
    add(f"| Actionable (someone fixed something) | {_pct(overall['actionable_rate'])} | {overall['decided']} judged |")
    add(f"| Declined observations | {report['declined_total']} | all assessments |")
    add(
        f"| No human decision recorded | {report['unresolved']} "
        f"({report['open_events']} still open) | {overall['total']} raised |"
    )
    add("")

    response = report["response"]
    add("## 2. Response")
    add("")
    add("| Measure | Value |")
    add("|---|---|")
    add(f"| Picked up by a human (any action) | {response['responded']} |")
    add(f"| No human response | {response['no_response']} |")
    add(f"| Within {response['sla_s']:.0f} s SLA | {_pct(response['within_sla_rate'])} |")
    add(f"| Median time to first response | {_num(response['median_ack_s'])} s |")
    add(f"| 90th percentile | {_num(response['p90_ack_s'])} s |")
    add(f"| Escalated to site safety | {response['escalated']} |")
    add("")
    add(
        "Escalation is the system keeping its promise, not the operator failing. A rate above "
        "roughly a quarter means the route or the staffing is wrong; an alert nobody receives is "
        "a log line."
    )
    add("")

    add("## 3. By rule")
    add("")
    add("| Rule | Sev | Alerts | Judged | Precision | 95% CI | Actionable |")
    add("|---|---|---|---|---|---|---|")
    for rule in report["rules"]:
        ci = "—"
        if rule["precision_ci"]:
            ci = f"{_pct(rule['precision_ci'][0])}–{_pct(rule['precision_ci'][1])}"
        add(
            f"| `{rule['rule_id']}` | {rule['severity']} | {rule['total']} | {rule['decided']} | "
            f"{_pct(rule['precision'])} | {ci} | {_pct(rule['actionable_rate'])} |"
        )
    if not report["rules"]:
        add("| _no alerts in this period_ | — | — | — | — | — | — |")
    add("")
    add(
        f"The floor is {_pct(PRECISION_FLOOR)} (docs/01). A rule whose interval still contains the "
        "floor has not been demonstrated either way, whatever its point estimate says."
    )
    add("")

    add("## 4. By camera")
    add("")
    add("| Camera | Coverage | Assessments | Alerts | Precision proxy | Status |")
    add("|---|---|---|---|---|---|")
    for camera in report["cameras"]:
        status = "adequate" if camera["adequate"] else "**below gate**"
        add(
            f"| {camera['camera_id']} | {_pct(camera['coverage'])} | "
            f"{camera['classifiable']}/{camera['total']} | {camera['alerts']} | "
            f"{_pct(camera['precision'])} | {status} |"
        )
    add("")
    add(
        f"Coverage is the fraction of person-assessments that could be decided at all. Below "
        f"{_pct(COVERAGE_GATE)} the camera is not adequate for the rules bound to it, and the "
        "abstentions are visible in the panel below rather than hidden in an average."
    )
    add("")

    add("## 5. Why the system declined to alert")
    add("")
    add("| Reason | Observations | What it means |")
    add("|---|---|---|")
    explanations = {
        "occluded": "Covered by plant, materials or another person",
        "too_small_person": "Person below the resolvable size for this camera",
        "too_small_part": "Person visible, region (head, torso, hand) too small to classify",
        "truncated": "Clipped by the frame edge",
        "no_reading": "No classifier output for this attribute",
        "absent_low_confidence": "Leaned toward 'absent' but not enough to accuse anyone",
        "within_error_band": "Measured distance inside the calibration error band",
        "calibration_too_coarse": "Camera cannot support the rule's accuracy requirement",
        "too_dark": "Below the illumination envelope",
        "motion_blur": "Insufficient local sharpness",
    }
    for reason, count in list(report["declined_by_reason"].items())[:10]:
        add(f"| `{reason}` | {count} | {explanations.get(reason, '')} |")
    if not report["declined_by_reason"]:
        add("| _none_ | 0 | Every assessment was decidable or compliant |")
    add("")

    add("## 6. Decisions for this week")
    add("")
    for action in report["actions"]:
        marker = {"high": "**[HIGH]**", "medium": "[medium]", "none": "[hold]"}.get(
            action["priority"], ""
        )
        add(f"- {marker} `{action['subject']}` — {action['action']}")
    add("")
    add("---")
    add("")
    add(
        "Generated from the event store; every figure above is reproducible with "
        "`python3 tools/report.py <store> --json`. Precision is a proxy from operator "
        "dispositions (see the caveat) and recall is not measured here at all — the recall "
        "protocol is docs/04."
    )
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Weekly operating report from an event store")
    parser.add_argument("store", help="path to the SQLite event store")
    parser.add_argument("--json", action="store_true", help="emit the report payload as JSON")
    parser.add_argument("--markdown", action="store_true", help="emit markdown (default)")
    parser.add_argument("--sla", type=float, default=DEFAULT_SLA_S, help="acknowledge SLA in seconds")
    parser.add_argument("--out", default=None, help="write to a file instead of stdout")
    args = parser.parse_args(argv)

    if not os.path.exists(args.store):
        print(f"no such store: {args.store}", file=sys.stderr)
        return 2

    with EventStore(args.store) as store:
        report = build_report(store, sla_s=args.sla)

    text = json.dumps(report, indent=2) if args.json else render_markdown(report)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
        print(f"wrote {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
