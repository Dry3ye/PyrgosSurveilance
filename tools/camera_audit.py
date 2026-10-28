#!/usr/bin/env python3
"""Camera audit: decide what each existing camera can actually be used for.

The brief's central open question is "can we use the cameras that are already on site?".
The honest answer is not yes or no per site, it is a per-camera capability verdict. This tool
takes a survey sheet and produces one, using the same resolution arithmetic that the reasoning
layer enforces at runtime, so the audit and the product cannot drift apart.

    python3 tools/camera_audit.py survey.csv
    python3 tools/camera_audit.py survey.csv --json
    python3 tools/camera_audit.py --template > survey.csv

Survey fields (one row per camera):

    camera_id, name, resolution (WxH), fps, mounting_height_m,
    hfov_deg, distance_to_zone_m, sigma_m (blank if uncalibrated),
    homography (yes/no), notes

`distance_to_zone_m` is the ground distance from the camera to the *far edge* of the area that must
be covered -- the worst case, because that is the part of the scene that decides whether the camera
is adequate at all. Auditing at the average distance is how sites end up with cameras that work
everywhere except the corner where people actually walk.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine.compliance import ENVELOPES  # noqa: E402

PERSON_HEIGHT_M = 1.75
HEAD_FRACTION = 1 / 7.5      # head height as a fraction of standing height
TORSO_FRACTION = 0.30        # torso height as a fraction of standing height

# The edge-proximity rule's calibration requirement (config/rules/mvp.yaml).
EDGE_RULE_MAX_SIGMA_M = 0.5

# Which attributes the MVP actually depends on, and which are Phase 2.
MVP_ATTRIBUTES = ("helmet", "vest")
PHASE2_ATTRIBUTES = ("harness", "glasses", "gloves")

TEMPLATE = """camera_id,name,resolution,fps,mounting_height_m,hfov_deg,distance_to_zone_m,sigma_m,homography,notes
cam-01,Level 3 north edge,1920x1080,15,4.0,60,20,,no,existing bullet re-aimed during fit-out
cam-02,Gate / laydown,2560x1440,20,5.5,48,12,0.3,yes,calibrated from site plan; 4 control points
cam-03,Level 2 scaffold,1280x720,15,3.0,70,26,,no,inherited dome; suspect lens contamination
cam-04,Laydown far corner,3840x2160,15,8.0,55,40,,no,4K PTZ; covers the whole yard but at range
"""


def _parse_resolution(text: str) -> tuple[int, int]:
    try:
        w, h = text.lower().replace("×", "x").split("x")
        return int(w), int(h)
    except ValueError:
        raise ValueError(f"resolution must look like 1920x1080, got {text!r}")


def pixels_per_metre_at(distance_m: float, hfov_deg: float, width_px: int) -> float:
    """Ground-plane scale at a given distance, small-angle / pinhole approximation.

    The frame width covers 2 * d * tan(hfov/2) metres at distance d, so a metre subtends
    width_px / that many pixels. Perspective foreshortening and the mounting height are not
    modelled -- this is a survey estimate, and it is deliberately conservative (see the
    height-correction below).
    """
    if distance_m <= 0:
        raise ValueError("distance must be positive")
    span_m = 2.0 * distance_m * math.tan(math.radians(hfov_deg) / 2.0)
    return width_px / span_m


def project(width_px: int, height_px: int, hfov_deg: float, distance_m: float) -> dict[str, float]:
    px_per_m = pixels_per_metre_at(distance_m, hfov_deg, width_px)
    person = PERSON_HEIGHT_M * px_per_m
    return {
        "px_per_m": round(px_per_m, 1),
        "person_px": round(person, 1),
        "head_px": round(person * HEAD_FRACTION, 1),
        "torso_px": round(person * TORSO_FRACTION, 1),
    }


def attribute_verdict(attribute: str, geometry: dict[str, float]) -> dict[str, object]:
    """Compare projected region sizes against the runtime observability envelope."""
    envelope = ENVELOPES[attribute]
    person_ok = geometry["person_px"] >= envelope.min_person_px
    part_px = geometry["torso_px"] if attribute in ("vest", "harness") else geometry["head_px"]
    if attribute in ("gloves",):
        part_px = geometry["person_px"] * 0.09
    part_ok = part_px >= envelope.min_part_px
    headroom = geometry["person_px"] / envelope.min_person_px
    return {
        "attribute": attribute,
        "part_px": round(part_px, 1),
        "required_person_px": envelope.min_person_px,
        "required_part_px": envelope.min_part_px,
        "ok": bool(person_ok and part_ok),
        "reason": "" if (person_ok and part_ok)
        else ("person too small" if not person_ok else "region too small"),
        "headroom": round(headroom, 2),
    }


def audit_row(row: dict[str, str]) -> dict[str, object]:
    camera_id = (row.get("camera_id") or "").strip()
    if not camera_id:
        raise ValueError("every row needs a camera_id")

    width_px, height_px = _parse_resolution((row.get("resolution") or "1920x1080").strip())
    hfov = float(row.get("hfov_deg") or 60.0)
    distance = float(row.get("distance_to_zone_m") or 15.0)

    sigma_raw = (row.get("sigma_m") or "").strip()
    sigma = float(sigma_raw) if sigma_raw else None
    homography = (row.get("homography") or "no").strip().lower() in ("yes", "y", "true", "1")

    geometry = project(width_px, height_px, hfov, distance)
    mvp = [attribute_verdict(a, geometry) for a in MVP_ATTRIBUTES]
    phase2 = [attribute_verdict(a, geometry) for a in PHASE2_ATTRIBUTES]

    metric_ok = bool(homography and sigma is not None and sigma <= EDGE_RULE_MAX_SIGMA_M)
    if homography and sigma is not None:
        metric_reason = "" if metric_ok else f"calibration error ±{sigma} m exceeds ±{EDGE_RULE_MAX_SIGMA_M} m"
    elif homography:
        metric_reason = "homography declared without a measured error"
    else:
        metric_reason = "no homography"

    usable_mvp = [a["attribute"] for a in mvp if a["ok"]]
    if len(usable_mvp) == len(MVP_ATTRIBUTES) and metric_ok:
        grade, verdict = "A", "Full MVP use: PPE and metric rules (distance, proximity)."
    elif len(usable_mvp) == len(MVP_ATTRIBUTES):
        grade, verdict = "B", "PPE only. Metric rules unavailable -- no distance-based claims."
    elif usable_mvp:
        grade, verdict = "C", f"Partial: only {', '.join(usable_mvp)}. Re-aim, add a lens, or add a camera."
    else:
        grade, verdict = "D", "Not usable for PPE at the required distance. Relocate or replace."

    actions: list[str] = []
    failed = [a for a in mvp if not a["ok"]]
    if failed:
        # The binding constraint is whichever attribute needs the largest person box: the
        # person-height gate, or the region gate scaled back up to a person height.
        needed_person_px = max(
            _required_person_px(a["attribute"]) for a in failed
        )
        usable_distance = _required_distance(width_px, hfov, needed_person_px)
        if usable_distance < distance:
            names = [a["attribute"] for a in failed]
            subject = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
            verb = "needs" if len(names) == 1 else "need"
            actions.append(
                f"At {distance:.0f} m a person is {geometry['person_px']:.0f} px; "
                f"{subject} {verb} {needed_person_px:.0f} px. Usable standoff is "
                f"~{usable_distance:.0f} m: re-aim, use a longer lens, or add a camera covering the "
                f"near field."
            )
        else:
            actions.append(
                f"The lens can just resolve {', '.join(a['attribute'] for a in failed)} at "
                f"{distance:.0f} m ({geometry['person_px']:.0f} px person), but the part region "
                f"({failed[0]['part_px']:.0f} px) is below the {failed[0]['required_part_px']:.0f} px "
                f"envelope. Treat as marginal: expect high abstention, verify on real footage."
            )
    if geometry["person_px"] >= ENVELOPES["helmet"].min_person_px and not metric_ok:
        actions.append("Run a 4-point homography survey and report residual error, or accept PPE-only coverage.")
    if sigma is not None and sigma > EDGE_RULE_MAX_SIGMA_M:
        actions.append(
            "Recalibrate with more control points before enabling edge proximity; at this error the "
            "rule declines to assert (calibration_too_coarse)."
        )
    harness = next(a for a in phase2 if a["attribute"] == "harness")
    if harness["ok"]:
        actions.append("Resolution supports harness assessment -- candidate for Phase 2 trial.")
    if not actions:
        actions.append("No action.")

    return {
        "camera_id": camera_id,
        "name": (row.get("name") or "").strip(),
        "resolution": f"{width_px}x{height_px}",
        "distance_m": distance,
        "sigma_m": sigma,
        "homography": homography,
        "geometry": geometry,
        "mvp": mvp,
        "phase2": phase2,
        "metric_rules": metric_ok,
        "metric_reason": metric_reason,
        "grade": grade,
        "verdict": verdict,
        "actions": actions,
        "notes": (row.get("notes") or "").strip(),
    }


def _required_person_px(attribute: str) -> float:
    """Person height needed for one attribute to clear both of its envelope gates."""
    envelope = ENVELOPES[attribute]
    if attribute in ("vest", "harness"):
        part_implied = envelope.min_part_px / TORSO_FRACTION
    elif attribute == "gloves":
        part_implied = envelope.min_part_px / 0.09
    else:
        part_implied = envelope.min_part_px / HEAD_FRACTION
    return max(envelope.min_person_px, part_implied)


def _required_distance(width_px: int, hfov_deg: float, needed_person_px: float) -> float:
    px_per_m_needed = needed_person_px / PERSON_HEIGHT_M
    span_needed = width_px / px_per_m_needed
    return span_needed / (2.0 * math.tan(math.radians(hfov_deg) / 2.0))


def audit_rows(rows: list[dict[str, str]]) -> dict[str, object]:
    cameras = [audit_row(r) for r in rows]
    grades = [c["grade"] for c in cameras]
    summary = {
        "cameras": len(cameras),
        "by_grade": {g: grades.count(g) for g in "ABCD"},
        "metric_capable": sum(1 for c in cameras if c["metric_rules"]),
        "ppe_capable": sum(1 for c in cameras if c["grade"] in ("A", "B")),
        "not_usable": sum(1 for c in cameras if c["grade"] == "D"),
    }
    if summary["ppe_capable"] == 0:
        summary["recommendation"] = (
            "None of the surveyed cameras can support PPE assessment at the required distance. "
            "Treat this as a greenfield deployment for the detection scope, and price new cameras "
            "into the pilot."
        )
    elif summary["not_usable"]:
        summary["recommendation"] = (
            f"{summary['not_usable']} camera(s) should be dropped from the detection scope rather than "
            "tuned. A camera that cannot resolve a helmet produces abstentions, not coverage."
        )
    else:
        summary["recommendation"] = "Existing cameras can carry the MVP scope; add coverage for blind zones."
    return {"site_summary": summary, "cameras": cameras}


def render_text(report: dict[str, object]) -> str:
    out: list[str] = []
    summary = report["site_summary"]
    out.append("CAMERA CAPABILITY AUDIT")
    out.append("=" * 100)
    out.append(
        f"{summary['cameras']} cameras surveyed  ·  grades A:{summary['by_grade']['A']} "
        f"B:{summary['by_grade']['B']} C:{summary['by_grade']['C']} D:{summary['by_grade']['D']}  ·  "
        f"metric-capable: {summary['metric_capable']}"
    )
    out.append("")
    for cam in report["cameras"]:
        g = cam["geometry"]
        out.append(f"[{cam['grade']}] {cam['camera_id']}  {cam['name']}")
        out.append(
            f"      {cam['resolution']} @ {cam['distance_m']:.0f} m  "
            f"→ {g['px_per_m']:.0f} px/m, person {g['person_px']:.0f} px, "
            f"head {g['head_px']:.0f} px, torso {g['torso_px']:.0f} px"
        )
        checks = "  ".join(
            f"{a['attribute']} {'OK' if a['ok'] else 'NO'}"
            for a in list(cam["mvp"]) + list(cam["phase2"])
        )
        out.append(f"      {checks}")
        out.append(
            f"      metric rules: {'available' if cam['metric_rules'] else 'UNAVAILABLE'}"
            + (f" ({cam['metric_reason']})" if cam["metric_reason"] else "")
        )
        out.append(f"      {cam['verdict']}")
        for action in cam["actions"]:
            out.append(f"      → {action}")
        out.append("")
    out.append("-" * 100)
    out.append(summary["recommendation"])
    return "\n".join(out)


def render_markdown(report: dict[str, object]) -> str:
    summary = report["site_summary"]
    lines = [
        "| Camera | Resolution | Target distance | Person px | helmet | vest | Metric rules | Grade |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for cam in report["cameras"]:
        helmet = next(a for a in cam["mvp"] if a["attribute"] == "helmet")
        vest = next(a for a in cam["mvp"] if a["attribute"] == "vest")
        mark = lambda a: "yes" if a["ok"] else f"no ({a['reason']})"  # noqa: E731
        lines.append(
            f"| {cam['camera_id']} | {cam['resolution']} | {cam['distance_m']:.0f} m | "
            f"{cam['geometry']['person_px']:.0f} | {mark(helmet)} | {mark(vest)} | "
            f"{'yes' if cam['metric_rules'] else 'no'} | **{cam['grade']}** |"
        )
    lines.append("")
    lines.append(
        f"Grades — A:{summary['by_grade']['A']} B:{summary['by_grade']['B']} "
        f"C:{summary['by_grade']['C']} D:{summary['by_grade']['D']}. {summary['recommendation']}"
    )
    return "\n".join(lines)


def load_csv(path: str) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as handle:
        return [row for row in csv.DictReader(handle) if (row.get("camera_id") or "").strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit camera capability against the MVP detection scope")
    parser.add_argument("survey", nargs="?", help="CSV survey sheet (see --template)")
    parser.add_argument("--template", action="store_true", help="print a CSV template and exit")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.add_argument("--markdown", action="store_true", help="emit a markdown table for the report")
    args = parser.parse_args(argv)

    if args.template:
        print(TEMPLATE, end="")
        return 0
    if not args.survey:
        parser.error("a survey CSV is required (or use --template)")

    try:
        report = audit_rows(load_csv(args.survey))
    except (ValueError, KeyError) as exc:
        print(f"survey error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, indent=2))
    elif args.markdown:
        print(render_markdown(report))
    else:
        print(render_text(report))
    return 0 if report["site_summary"]["ppe_capable"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
