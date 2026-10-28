#!/usr/bin/env python3
"""Seed a synthetic pilot week into an event store, so the report has something to argue with.

    python3 tools/seed_pilot.py out/pilot.db
    python3 tools/report.py out/pilot.db

**This is synthetic data.** It exists to exercise the reporting path and to show a sponsor what a
week of real numbers will look like; it is not evidence of anything, and the report says so.
The numbers are chosen to tell the three stories a pilot actually produces:

  * one rule that is genuinely working (edge proximity, mostly actioned);
  * one rule that is being drowned by a bad camera (helmets on cam-02, dismissed for occlusion);
  * one camera whose coverage collapsed and which therefore looks quiet and safe.
"""

from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine.model import BBox, Evidence, Event, Severity, Suppressed  # noqa: E402
from engine.rules import load_rules  # noqa: E402
from engine.store import EventStore  # noqa: E402

RULES_PATH = os.path.join(ROOT, "config", "rules", "mvp.yaml")
SITE_ID = "site-riverside-phase2"
HOUR = 3600.0
DAY = 24 * HOUR

# (run_id, rule, severity, camera, zone, description, hours_into_shift, disposition, reply_delay_s, reason)
#
# Three shifts across a week. The run id is explicit: an earlier version inferred it from the hour
# offset and silently put all 22 events in the first run, which made the weekly report's denominator
# wrong and hid the drift the report is supposed to show.
WEEK = [
    # ---- Monday shift ---------------------------------------------------------------
    ("pilot-day1", "fall.edge.proximity", Severity.P2, "cam-01", "z-l3-north-edge",
     "Worker within 1.5 m of an unprotected leading edge", 0.4, "actioned", 95, None),
    ("pilot-day1", "fall.edge.proximity", Severity.P2, "cam-01", "z-l3-north-edge",
     "Worker within 1.5 m of an unprotected leading edge", 2.1, "closed", 240, None),
    ("pilot-day1", "ppe.helmet.absent_in_zone", Severity.P2, "cam-02", "z-l2-laydown",
     "Head protection not observed in a zone that requires it", 0.9,
     "dismissed", 60, "false_positive_occlusion"),
    ("pilot-day1", "ppe.helmet.absent_in_zone", Severity.P2, "cam-02", "z-l2-laydown",
     "Head protection not observed in a zone that requires it", 1.1,
     "dismissed", 45, "false_positive_occlusion"),
    ("pilot-day1", "ppe.helmet.absent_in_zone", Severity.P2, "cam-02", "z-l2-laydown",
     "Head protection not observed in a zone that requires it", 3.4,
     "dismissed", 80, "false_positive_occlusion"),
    ("pilot-day1", "ppe.vest.absent_in_zone", Severity.P2, "cam-02", "z-l2-laydown",
     "Hi-visibility garment not observed in a high-vis zone", 4.0, "actioned", 150, None),
    ("pilot-day1", "zone.exclusion.intrusion", Severity.P1, "cam-01", "z-crane-swing",
     "Person inside the crane swing exclusion zone without a banksman", 5.2, "actioned", 35, None),
    # ---- Wednesday shift ------------------------------------------------------------
    ("pilot-day3", "fall.edge.proximity", Severity.P2, "cam-01", "z-l3-north-edge",
     "Worker within 1.5 m of an unprotected leading edge", 0.6,
     "dismissed", 120, "legitimate_exception"),
    ("pilot-day3", "fall.edge.proximity", Severity.P2, "cam-01", "z-l3-north-edge",
     "Worker within 1.5 m of an unprotected leading edge", 3.8, "actioned", 70, None),
    ("pilot-day3", "ppe.helmet.absent_in_zone", Severity.P2, "cam-02", "z-l2-laydown",
     "Head protection not observed in a zone that requires it", 1.5,
     "dismissed", 40, "false_positive_occlusion"),
    ("pilot-day3", "ppe.helmet.absent_in_zone", Severity.P2, "cam-02", "z-l2-laydown",
     "Head protection not observed in a zone that requires it", 2.2,
     "dismissed", 55, "false_positive_model"),
    ("pilot-day3", "ppe.vest.absent_in_zone", Severity.P2, "cam-02", "z-l2-laydown",
     "Hi-visibility garment not observed in a high-vis zone", 2.9, "closed", 300, None),
    ("pilot-day3", "ppe.vest.absent_in_zone", Severity.P2, "cam-02", "z-l2-laydown",
     "Hi-visibility garment not observed in a high-vis zone", 3.2,
     "dismissed", 90, "duplicate"),
    ("pilot-day3", "person.down.no_motion", Severity.P1, "cam-01", "z-l3-north-edge",
     "Person immobile in a work-at-height zone for 30 s", 5.9, "actioned", 25, None),
    ("pilot-day3", "zone.exclusion.intrusion", Severity.P1, "cam-01", "z-crane-swing",
     "Person inside the crane swing exclusion zone without a banksman", 6.4, "escalated", None, None),
    # ---- Friday shift ---------------------------------------------------------------
    ("pilot-day5", "fall.edge.proximity", Severity.P2, "cam-01", "z-l3-north-edge",
     "Worker within 1.5 m of an unprotected leading edge", 0.3, "actioned", 60, None),
    ("pilot-day5", "fall.edge.proximity", Severity.P2, "cam-01", "z-l3-north-edge",
     "Worker within 1.5 m of an unprotected leading edge", 4.4, "open", None, None),
    ("pilot-day5", "ppe.helmet.absent_in_zone", Severity.P2, "cam-02", "z-l2-laydown",
     "Head protection not observed in a zone that requires it", 1.0,
     "dismissed", 50, "false_positive_occlusion"),
    ("pilot-day5", "ppe.helmet.absent_in_zone", Severity.P2, "cam-02", "z-l2-laydown",
     "Head protection not observed in a zone that requires it", 1.8,
     "dismissed", 65, "false_positive_lighting"),
    ("pilot-day5", "ppe.vest.absent_in_zone", Severity.P2, "cam-02", "z-l2-laydown",
     "Hi-visibility garment not observed in a high-vis zone", 2.4, "actioned", 210, None),
    ("pilot-day5", "ppe.vest.absent_in_zone", Severity.P2, "cam-02", "z-l2-laydown",
     "Hi-visibility garment not observed in a high-vis zone", 3.1, "open", None, None),
    ("pilot-day5", "zone.exclusion.intrusion", Severity.P1, "cam-03", "z-gate2-interface",
     "Person inside the vehicle exclusion zone at Gate 2", 5.0, "acknowledged", 480, None),
]

RUNS = [
    ("pilot-day1", 0.0, 8 * HOUR),
    ("pilot-day3", 2 * DAY, 2 * DAY + 8 * HOUR),
    ("pilot-day5", 4 * DAY, 4 * DAY + 8 * HOUR),
]

# Per-camera measurement profiles, so the seeded observability looks like a real site rather than
# a constant. cam-02 is the high, wide mount: smaller people, more occlusion.
OBSERVABILITY = {
    "cam-01": {"person_px": 168.0, "occlusion": 0.06, "blur": 142.0, "lux": 420.0},
    "cam-02": {"person_px": 88.0, "occlusion": 0.12, "blur": 96.0, "lux": 210.0},
    "cam-03": {"person_px": 64.0, "occlusion": 0.18, "blur": 88.0, "lux": 380.0},
}

# Most dismissals are consistent with what the camera measured. A few are not, and the triage
# export is supposed to catch exactly those: this is the most common real-world defect in a pilot,
# where a supervisor clicks the nearest button and the label quietly becomes a lie.
MISCLICKED = {
    ("pilot-day1", 3),   # dismissed as occlusion at occlusion=0.12
    ("pilot-day3", 3),   # dismissed as occlusion at occlusion=0.12
    ("pilot-day5", 4),   # dismissed as lighting at lux=210
}

CAMERAS = [
    # cam-02 is the story: high alert count, low coverage, and therefore noise.
    {"camera_id": "cam-01", "classifiable": 2910, "total": 3100},
    {"camera_id": "cam-02", "classifiable": 1640, "total": 5600},
    {"camera_id": "cam-03", "classifiable": 300, "total": 300},
]

SUPPRESSED = [
    ("cam-02", "ppe.helmet.absent_in_zone", "occluded", 1420),
    ("cam-02", "ppe.vest.absent_in_zone", "no_reading", 1105),
    ("cam-02", "ppe.helmet.absent_in_zone", "too_small_person", 780),
    ("cam-02", "ppe.helmet.absent_in_zone", "truncated", 340),
    ("cam-01", "ppe.helmet.absent_in_zone", "occluded", 190),
    ("cam-01", "fall.edge.proximity", "within_error_band", 120),
]


def seed(path: str) -> str:
    rules = load_rules(RULES_PATH)
    if os.path.exists(path):
        os.remove(path)
    with EventStore(path) as store:
        for run_id, start, end in RUNS:
            store.start_run(run_id, SITE_ID, rules, "synthetic-demo", start,
                            scenario="synthetic pilot week", camera_count=3)
            store.record_coverage(
                run_id, {row["camera_id"]: {"classifiable": row["classifiable"] // 3,
                                            "total": row["total"] // 3} for row in CAMERAS}
            )
            store.record_suppressed(
                run_id,
                [
                    Suppressed(ts=start, camera_id=cam, rule_id=rule, track_id="t", reason=reason)
                    for cam, rule, reason, count in SUPPRESSED
                    for _ in range(count // 3)
                ],
            )
            store.finish_run(run_id, end)

        # Events, with dispositions where a supervisor made one.
        index_by_run: dict[str, int] = {run_id: 0 for run_id, _, _ in RUNS}
        for (run_id, rule, sev, cam, zone, desc, offset, disposition, delay, reason) in WEEK:
            index_by_run[run_id] += 1
            ts = _run_start(run_id) + offset * HOUR
            event = Event(
                rule_id=rule,
                rule_version=1,
                camera_id=cam,
                severity=sev,
                description=desc,
                ts=ts,
                confidence=0.88,
                zone=zone,
                track_id=f"w{index_by_run[run_id]}",
                basis="standard" if rule != "ppe.vest.absent_in_zone" else "site_policy",
                observability=_observability(run_id, index_by_run[run_id], cam, reason),
                evidence=Evidence(bbox=BBox(600, 300, 660, 470), frame_ts=ts),
                event_id=f"{run_id}-EV-{index_by_run[run_id]:03d}",
            )
            store.append_event(event, run_id=run_id)

            if disposition == "escalated":
                store.record_escalation(event.event_id, run_id=run_id, ts=ts + 300.0)
                continue
            if disposition is None or disposition == "open":
                continue

            actor = "j.smit" if cam != "cam-03" else "m.dlamini"
            if disposition in ("actioned", "closed"):
                store.record_disposition(
                    event.event_id, run_id=run_id, actor=actor,
                    ts=ts + (delay or 60), action="action_taken", detail="corrected on site",
                )
                if disposition == "closed":
                    store.record_disposition(
                        event.event_id, run_id=run_id, actor=actor,
                        ts=ts + (delay or 60) + 900, action="closed",
                    )
            elif disposition == "acknowledged":
                store.record_disposition(
                    event.event_id, run_id=run_id, actor=actor,
                    ts=ts + (delay or 60), action="acknowledged",
                )
            elif disposition == "dismissed":
                store.record_disposition(
                    event.event_id, run_id=run_id, actor=actor,
                    ts=ts + (delay or 60), action="dismissed", detail=reason or "other",
                )
    return path


def _observability(run_id: str, index: int, camera_id: str, reason: str | None) -> dict[str, float]:
    """Make the recorded measurements consistent with a truthful reason code.

    A supervisor who dismisses as `false_positive_occlusion` and is telling the truth will have
    been looking at a genuinely occluded subject. Seeding a uniform occlusion value would make
    every dismissal look contradictory, which is a property of the generator, not the site.
    """
    values = dict(OBSERVABILITY.get(camera_id, OBSERVABILITY["cam-01"]))
    if (run_id, index) in MISCLICKED:
        return values
    if reason == "false_positive_occlusion":
        values["occlusion"] = 0.55
    elif reason == "false_positive_lighting":
        values["lux"] = 18.0
    return values


def _run_start(run_id: str) -> float:
    for candidate, start, _ in RUNS:
        if candidate == run_id:
            return start
    raise KeyError(run_id)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed a synthetic pilot week (demo data only)")
    parser.add_argument("path", nargs="?", default=os.path.join(ROOT, "out", "pilot.db"))
    args = parser.parse_args(argv)
    os.makedirs(os.path.dirname(os.path.abspath(args.path)), exist_ok=True)
    seed(args.path)
    print(f"seeded synthetic pilot week into {args.path}")
    print("  SYNTHETIC DATA -- for report-format demonstration, not evidence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
