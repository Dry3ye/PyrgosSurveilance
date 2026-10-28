#!/usr/bin/env python3
"""Export dismissals into an annotation queue, routed to the people who can act on them.

    python3 tools/triage.py summary out/pilot.db
    python3 tools/triage.py export out/pilot.db --out out/triage
    python3 tools/triage.py export out/pilot.db --json

Writes `triage.jsonl` (one item per line), `triage.csv` (for the spreadsheet-bound) and
`manifest.json` (counts, routes, dataset hash, privacy note).

The point is not the export. It is the routing: `false_positive_occlusion` on a camera that recorded
occlusion=0.05 is not a training label, it is a contradiction, and it goes to a human instead of a
dataset.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine.store import EventStore  # noqa: E402
from engine.triage import ROUTES, build_queue  # noqa: E402

DEFAULT_OUT = os.path.join(ROOT, "out", "triage")


def render_summary(queue, manifest) -> str:
    lines: list[str] = []
    lines.append("TRIAGE QUEUE")
    lines.append("=" * 88)
    lines.append(
        f"{manifest['dismissed_total']} dismissed alert(s) · {manifest['exported']} exported · "
        f"{manifest['collapsed_as_duplicate_bucket']} collapsed into existing buckets"
    )
    if manifest["excluded"]:
        excluded = ", ".join(f"{k} x{v}" for k, v in sorted(manifest["excluded"].items()))
        lines.append(f"excluded from the queue: {excluded}")
    lines.append(
        f"{manifest['conflicting_reason_codes']} item(s) carry a reason code that contradicts the "
        "recorded measurements"
    )
    lines.append(f"dataset hash: {manifest['dataset_hash']}")
    lines.append("")
    if not manifest["by_route"]:
        lines.append("nothing to route: no human has dismissed an alert yet.")
        lines.append("")
        lines.append(
            "Until supervisors dismiss with a reason code there is no labelled data and no "
            "precision measurement -- the pilot is producing video, not data."
        )
        return "\n".join(lines)

    width = max(len(r) for r in manifest["by_route"])
    for route, info in manifest["by_route"].items():
        lines.append(f"{route:<{width}}  {info['count']:>4}  {info['owner']}")
        lines.append(f"{'':<{width}}        {ROUTES[route].description}")
        lines.append(f"{'':<{width}}        task: {info['task']}")
        lines.append("")
    conflicts = [item for item in queue.items if item.conflicts]
    if conflicts:
        lines.append("CONFLICTING REASON CODES (resolve before exporting to a training set)")
        lines.append("-" * 88)
        for item in conflicts[:12]:
            lines.append(f"  {item.event_id}  {item.rule_id}  ({item.reason})")
            for conflict in item.conflicts:
                lines.append(f"      - {conflict}")
        if len(conflicts) > 12:
            lines.append(f"  ... and {len(conflicts) - 12} more")
    return "\n".join(lines)


def export(queue, out_dir: str) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    manifest = queue.manifest()

    with open(os.path.join(out_dir, "triage.jsonl"), "w", encoding="utf-8") as handle:
        handle.write(queue.to_jsonl())
        handle.write("\n")

    rows = queue.csv_rows()
    fieldnames = list(rows[0].keys()) if rows else [
        "event_id", "run_id", "rule_id", "camera_id", "zone", "severity", "dismiss_reason",
        "route", "owner", "task", "priority", "person_px", "occlusion", "blur", "lux", "conflicts",
    ]
    with open(os.path.join(out_dir, "triage.csv"), "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
        handle.write("\n")

    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export dismissals into a routed annotation queue")
    parser.add_argument("store", help="path to the SQLite event store")
    parser.add_argument("command", nargs="?", default="summary", choices=["summary", "export"])
    parser.add_argument("--out", default=DEFAULT_OUT, help="output directory for export")
    parser.add_argument("--max-per-bucket", type=int, default=3,
                        help="near-identical frames kept per (rule, camera, reason, band) bucket")
    parser.add_argument("--json", action="store_true", help="emit the manifest as JSON")
    args = parser.parse_args(argv)

    if not os.path.exists(args.store):
        print(f"no such store: {args.store}", file=sys.stderr)
        return 2

    with EventStore(args.store) as store:
        events = list(store.events())

    queue = build_queue(events, max_per_bucket=args.max_per_bucket)
    manifest = queue.manifest()

    if args.command == "export":
        manifest = export(queue, args.out)
        print(
            f"exported {manifest['exported']} of {manifest['dismissed_total']} dismissed alerts to "
            f"{args.out}/ (dataset {manifest['dataset_hash']})"
        )
        if manifest["conflicting_reason_codes"]:
            print(
                f"  {manifest['conflicting_reason_codes']} item(s) flagged as conflicting and routed "
                "to a human -- do not train on them until resolved"
            )
        return 0

    if args.json:
        print(json.dumps(manifest, indent=2))
    else:
        print(render_summary(queue, manifest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
