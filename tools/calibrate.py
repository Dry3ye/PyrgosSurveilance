#!/usr/bin/env python3
"""Calibrate a camera: image points to ground metres, with an honest error estimate.

    python3 tools/calibrate.py survey.csv
    python3 tools/calibrate.py survey.csv --json
    python3 tools/calibrate.py survey.csv --yaml --camera cam-02
    python3 tools/calibrate.py --template > survey.csv

Input: one row per control point (comma separated):

    label,image_x,image_y,ground_x,ground_y
    p1,102.1,137.5,0.0,0.0

`ground_x`/`ground_y` are metres in a site coordinate frame of your choosing -- keep the same
frame for every camera on the site, or the zones will not line up. Six to eight points spread
across the area the camera must cover is the practical target; four is the mathematical minimum
and the tool will tell you what that costs you.

Exit codes: 0 = metric rules may be enabled, 3 = usable but observation-only, 4 = not calibrated,
2 = bad input.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine.geometry import DegenerateCalibration, calibrate, format_homography  # noqa: E402

TEMPLATE = """label,image_x,image_y,ground_x,ground_y
p1,102.1,137.5,0.0,0.0
p2,2532.4,90.7,30.0,0.0
p3,2685.6,1152.1,30.0,20.0
p4,25.3,1204.8,0.0,20.0
p5,1336.3,622.2,15.0,10.0
p6,738.7,961.7,8.0,16.0
"""

# The requirement comes from the shipped edge-proximity rule; see config/rules/mvp.yaml.
EDGE_RULE_MAX_SIGMA_M = 0.5


def load_survey(path: str) -> tuple[list[str], list[tuple[float, float]], list[tuple[float, float]]]:
    labels: list[str] = []
    image: list[tuple[float, float]] = []
    ground: list[tuple[float, float]] = []
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {"image_x", "image_y", "ground_x", "ground_y"}
        if not reader.fieldnames or not required.issubset({f.strip() for f in reader.fieldnames}):
            raise ValueError(f"survey needs columns {sorted(required)}; got {reader.fieldnames}")
        for index, row in enumerate(reader, start=2):
            if not any((row.get(k) or "").strip() for k in required):
                continue
            try:
                image.append((float(row["image_x"]), float(row["image_y"])))
                ground.append((float(row["ground_x"]), float(row["ground_y"])))
            except (TypeError, ValueError):
                raise ValueError(f"line {index}: non-numeric coordinate")
            labels.append((row.get("label") or f"row{index}").strip())
    if not image:
        raise ValueError("survey contains no control points")
    return labels, image, ground


def render_text(report, labels) -> str:
    out = ["CALIBRATION REPORT", "=" * 78, ""]
    out.append(f"{'point':10s} {'image (px)':>20s} {'ground (m)':>18s} {'fit':>8s} {'held out':>9s}")
    for row in report.points:
        loo = "-" if row["loo_error_m"] is None else f"{row['loo_error_m']:.3f}"
        out.append(
            f"{row['label']:10s} {row['image'][0]:9.1f},{row['image'][1]:9.1f} "
            f"{row['ground'][0]:8.1f},{row['ground'][1]:8.1f} "
            f"{row['fit_error_m']:8.3f} {loo:>9s}"
        )
    out.append("")
    out.append(f"fit residual (in-sample)  : {report.fit_rms_m:.3f} m   <- always optimistic")
    qualifier = "lower bound" if report.error_is_lower_bound else "held out"
    out.append(f"calibration error         : {report.loo_rms_m:.3f} m   ({qualifier})")
    out.append(f"worst point               : {report.loo_max_m:.3f} m")
    out.append(f"verdict                   : {report.verdict()}")
    out.append("")
    if report.outlier_index is not None:
        out.append(f"suspect control point     : {labels[report.outlier_index]}")
    for warning in report.warnings:
        out.append(f"  ! {warning}")
    if report.warnings:
        out.append("")
    if report.loo_max_m > EDGE_RULE_MAX_SIGMA_M:
        out.append(
            f"NOTE: the worst control point is out by {report.loo_max_m:.2f} m, above the "
            f"+/-{EDGE_RULE_MAX_SIGMA_M} m requirement. The error is not uniform across the frame: "
            "add a control point near that corner if the rule matters there."
        )
        out.append("")
    if report.rules_enabled(EDGE_RULE_MAX_SIGMA_M):
        out.append(
            f"METRIC RULES: enabled. Error is within the +/-{EDGE_RULE_MAX_SIGMA_M} m requirement of "
            "the edge-proximity rule."
        )
    elif report.loo_rms_m <= 1.0:
        out.append(
            f"METRIC RULES: observation-only. Error exceeds +/-{EDGE_RULE_MAX_SIGMA_M} m; the rule "
            "will report calibration_too_coarse rather than fire. Add spread control points, or "
            "raise the mount and re-survey."
        )
    else:
        out.append("METRIC RULES: unavailable. This is not a calibration, it is a sketch.")
    out.append("")
    out.append(format_homography(report.homography))
    return "\n".join(out)


def render_yaml(report, camera_id: str) -> str:
    sigma = report.loo_rms_m
    note = "held-out LOO RMS" if not report.error_is_lower_bound else "in-sample; add points for a real estimate"
    block = ["      homography:"]
    for row in report.homography:
        block.append("        - [" + ", ".join(f"{v:.6f}" for v in row) + "]")
    return "\n".join(
        [
            "cameras:",
            f"  - id: {camera_id}",
            "    name: " + camera_id,
            "    calibration:",
            "      has_homography: true",
            f"      sigma_m: {sigma:.2f}          # {note}",
            "      # image pixels -> site metres (x right, y down in image)",
            *block,
            f"    # metric rules {'enabled' if report.rules_enabled(EDGE_RULE_MAX_SIGMA_M) else 'REFUSED: error too large'}",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Solve and validate a camera's ground-plane calibration",
        epilog="Exit 0 = metric rules enabled, 3 = observation-only, 4 = not calibrated.",
    )
    parser.add_argument("survey", nargs="?", help="CSV of control points (see --template)")
    parser.add_argument("--template", action="store_true", help="print a CSV template and exit")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    parser.add_argument("--yaml", action="store_true", help="emit a site-config fragment")
    parser.add_argument("--camera", default="cam-01", help="camera id for the YAML fragment")
    parser.add_argument("--max-sigma", type=float, default=EDGE_RULE_MAX_SIGMA_M,
                        help="calibration error the metric rules require (metres)")
    args = parser.parse_args(argv)

    if args.template:
        print(TEMPLATE, end="")
        return 0
    if not args.survey:
        parser.error("a survey CSV is required (or use --template)")

    try:
        labels, image, ground = load_survey(args.survey)
        report = calibrate(image, ground, labels)
    except (ValueError, OSError, DegenerateCalibration) as exc:
        print(f"calibration failed: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(
            json.dumps(
                {
                    "camera": args.camera,
                    "sigma_m": round(report.loo_rms_m, 3),
                    "fit_rms_m": round(report.fit_rms_m, 3),
                    "held_out": report.held_out,
                    "verdict": report.verdict(),
                    "metric_rules_enabled": report.rules_enabled(args.max_sigma),
                    "outlier": labels[report.outlier_index] if report.outlier_index is not None else None,
                    "warnings": report.warnings,
                    "points": report.points,
                    "homography": report.homography,
                },
                indent=2,
            )
        )
    elif args.yaml:
        print(render_yaml(report, args.camera))
    else:
        print(render_text(report, labels))

    if report.loo_rms_m <= args.max_sigma:
        return 0
    return 3 if report.loo_rms_m <= 1.0 else 4


if __name__ == "__main__":
    raise SystemExit(main())
