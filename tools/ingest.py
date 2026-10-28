#!/usr/bin/env python3
"""Run the reasoning engine on an observation stream from any detector.

    python3 tools/ingest.py validate obs.jsonl --site config/site/example-site.yaml
    python3 tools/ingest.py run obs.jsonl --store out/ingest.db
    python3 tools/ingest.py sample --out examples/observations-sample.jsonl

`validate` is the commissioning command: it reports every schema violation in the stream with the
line number and field, so an integrator can fix their exporter without reading the engine.

`run` takes the same stream through the rule engine and writes events, the audit chain and coverage
to the store. The engine has no idea whether the observations came from a model, a replay or a
human annotating frames by hand -- which is the point: the reasoning layer is testable before any
neural network exists, and replaceable independently of one.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine.engine import Engine  # noqa: E402
from engine.observations import (  # noqa: E402
    ObservationError,
    StreamReader,
    StreamHeader,
    write_stream,
)
from engine.rules import RuleConfigError, load_rules  # noqa: E402
from engine.runner import describe_events, run_frames, severity_breakdown  # noqa: E402
from engine.site import SiteConfigError, load_site  # noqa: E402
from engine.store import EventStore  # noqa: E402

DEFAULT_RULES = os.path.join(ROOT, "config", "rules", "mvp.yaml")
DEFAULT_SITE = os.path.join(ROOT, "config", "site", "example-site.yaml")
SAMPLE_PATH = os.path.join(ROOT, "examples", "observations-sample.jsonl")


def _known_zones(site) -> set[str]:
    return {zone.zone_id for zone in site.zones}


def cmd_validate(args) -> int:
    try:
        site = load_site(args.site)
    except SiteConfigError as exc:
        print(f"site configuration error: {exc}", file=sys.stderr)
        return 2

    reader = StreamReader(known_zones=_known_zones(site), allow_warnings=True)
    try:
        with open(args.stream, encoding="utf-8") as handle:
            count = 0
            for _ in reader.read(handle):
                count += 1
    except ObservationError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        for warning in reader.warnings[:10]:
            print(f"  warning: {warning}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"cannot read stream: {exc}", file=sys.stderr)
        return 2

    header = reader.header
    print(f"stream:  {args.stream}")
    print(f"records: {count} frame(s)")
    if header is None:
        print("header:  MISSING -- no model version or calibration provenance in this stream")
        print("         events produced from it cannot name the model that produced them")
    else:
        print(f"header:  schema {header.schema} · model {header.model_version}")
        if header.site_id and header.site_id != site.id:
            print(f"         !! header site {header.site_id!r} does not match {site.id!r}")
        for camera_id, camera in sorted(header.cameras.items()):
            sigma = camera.get("sigma_m")
            print(f"         {camera_id}: sigma_m={sigma}")

    warnings = reader.warnings
    if warnings:
        print(f"\n{len(warnings)} warning(s):")
        for warning in warnings[:20]:
            print(f"  {warning}")
        if len(warnings) > 20:
            print(f"  ... and {len(warnings) - 20} more")
    else:
        print("\nno warnings")
    print("\nstream OK")
    return 0


def cmd_run(args) -> int:
    try:
        rules = load_rules(args.rules)
        site = load_site(args.site)
    except (RuleConfigError, SiteConfigError) as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2

    reader = StreamReader(known_zones=_known_zones(site), allow_warnings=True)
    try:
        with open(args.stream, encoding="utf-8") as handle:
            frames = list(reader.read(handle))
    except ObservationError as exc:
        print(f"INVALID stream: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"cannot read stream: {exc}", file=sys.stderr)
        return 2

    if not frames:
        print("stream contains no frame records", file=sys.stderr)
        return 1

    header = reader.header
    model_version = (header.model_version if header else "") or args.model_version
    if not model_version:
        print(
            "no model version: add a header record to the stream or pass --model-version. An event "
            "that cannot name the model that produced it cannot be defended.",
            file=sys.stderr,
        )
        return 2

    engine = Engine(rules, site.registry)
    result = run_frames(engine, frames)

    print(f"stream:  {args.stream} ({len(frames)} frames, model {model_version})")
    print(f"devices: {', '.join(sorted({f.camera_id for f in frames}))}")
    print()
    print(describe_events(result.events) or "  no events")
    print()
    print("severity", severity_breakdown(result.events))
    print()
    print(result.summary())

    if args.store:
        run_id = args.run_id or os.path.basename(args.stream)
        with EventStore(args.store) as store:
            store.start_run(
                run_id,
                site.id,
                rules,
                model_version,
                frames[0].ts,
                scenario=os.path.basename(args.stream),
                camera_count=len({f.camera_id for f in frames}),
            )
            added = sum(1 for event in result.events if store.append_event(event, run_id=run_id))
            store.record_suppressed(run_id, engine.suppressed)
            store.record_coverage(run_id, result.coverage)
            store.finish_run(run_id, frames[-1].ts)
            chain = store.verify_chain()
        print()
        print(f"stored run {run_id}: {added} events · audit chain {chain.entries} entries "
              f"({'verified' if chain.ok else 'BROKEN'})")

    return 0


def cmd_sample(args) -> int:
    """Emit the synthetic scenario as a wire-format stream, for integrators to test against."""
    from engine.scenarios import riverside_morning

    scenario = riverside_morning()
    frames = scenario.frames[: args.frames] if args.frames else scenario.frames

    # Derive the header calibration from the frames rather than hard-coding it: a fixture whose
    # header and records disagree teaches integrators the wrong thing.
    sigmas: dict[str, float | None] = {}
    for frame in frames:
        if frame.calibration_sigma_m is not None:
            sigmas.setdefault(frame.camera_id, float(frame.calibration_sigma_m))
    resolutions = {"cam-01": "2688x1520", "cam-02": "1920x1080", "cam-03": "1280x720"}
    header = StreamHeader(
        site_id="site-riverside-phase2",
        model_version="synthetic-observations-v1",
        ruleset="config/rules/mvp.yaml",
        produced_by="tools/ingest.py sample",
        cameras={
            camera_id: {"sigma_m": sigma, "resolution": resolutions.get(camera_id, "")}
            for camera_id, sigma in sorted(sigmas.items())
        },
    )

    out = args.out or SAMPLE_PATH
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as handle:
        for line in write_stream(frames, header):
            handle.write(line + "\n")
    print(f"wrote {out}: {len(frames)} frame records (synthetic observations)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest an observation stream and run the engine")
    parser.add_argument("--rules", default=DEFAULT_RULES)
    parser.add_argument("--site", default=DEFAULT_SITE)
    sub = parser.add_subparsers(dest="command", required=True)

    validate = sub.add_parser("validate", help="check a stream against the perception contract")
    validate.add_argument("stream")
    validate.set_defaults(func=cmd_validate)

    run = sub.add_parser("run", help="run a stream through the rule engine")
    run.add_argument("stream")
    run.add_argument("--store", default=None, help="persist events and coverage to a SQLite store")
    run.add_argument("--run-id", default=None)
    run.add_argument("--model-version", default="", help="required if the stream has no header")
    run.set_defaults(func=cmd_run)

    sample = sub.add_parser("sample", help="write the synthetic scenario in wire format")
    sample.add_argument("--out", default=None)
    sample.add_argument("--frames", type=int, default=320,
                        help="limit the number of frames (0 = all 9,304). The shipped 320-frame "
                             "sample covers the format; use --frames 0 to see events")
    sample.set_defaults(func=cmd_sample)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
