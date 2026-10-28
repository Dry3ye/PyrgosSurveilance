#!/usr/bin/env python3
"""Obsidian Surveillance -- developer CLI for the Phase 0 reference implementation.

    python3 tools/obsidian.py validate              # check rules + site configuration
    python3 tools/obsidian.py rules                 # list rules, basis and status
    python3 tools/obsidian.py replay                # run a scenario, print events + declines
    python3 tools/obsidian.py replay --json         # machine-readable output
    python3 tools/obsidian.py replay --store out.db # persist events, audit chain and coverage
    python3 tools/obsidian.py store out.db          # verify the chain and report on the store
    python3 tools/obsidian.py report out.db         # weekly operating report (markdown)
    python3 tools/obsidian.py triage out.db --out DIR   # export dismissals to an annotation queue
    python3 tools/obsidian.py demo                  # regenerate demo/index.html

Everything runs on the Python standard library. No network, no models, no footage: this is the
reasoning layer only -- which is where the product's precision actually comes from (see
docs/01-system-design.md section 2 and docs/03-ml-and-data-strategy.md section 2).
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine.engine import Engine  # noqa: E402
from engine.report import build_payload  # noqa: E402
from engine.rules import RuleConfigError, load_rules  # noqa: E402
from engine.runner import describe_events, run_frames, severity_breakdown  # noqa: E402
from engine.scenarios import SCENARIOS  # noqa: E402
from engine.site import SiteConfigError, audit_site, load_site  # noqa: E402
from engine.store import EventStore  # noqa: E402

DEFAULT_RULES = os.path.join(ROOT, "config", "rules", "mvp.yaml")
DEFAULT_SITE = os.path.join(ROOT, "config", "site", "example-site.yaml")


def _load(args):
    try:
        rules = load_rules(args.rules)
        site = load_site(args.site)
    except (RuleConfigError, SiteConfigError) as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2)
    return rules, site


def cmd_validate(args) -> int:
    rules, site = _load(args)
    findings = audit_site(site, rules)
    errors = [f for f in findings if f["level"] == "error"]

    print(f"rules:   {len(rules)} ({len(rules.enabled())} enabled)  <- {args.rules}")
    print(f"site:    {site.name} ({len(site.cameras)} cameras, {len(site.zones)} zones)  <- {args.site}")
    print()
    if not findings:
        print("no findings")
    for finding in findings:
        marker = {"error": "ERROR", "warning": "WARN ", "info": "info "}[finding["level"]]
        print(f"  [{marker}] {finding['subject']:24s} {finding['message']}")
    print()
    print("configuration OK" if not errors else f"{len(errors)} configuration error(s)")
    return 1 if errors else 0


def cmd_rules(args) -> int:
    rules, _ = _load(args)
    print(f"{'rule':34s} {'sev':4s} {'basis':11s} {'zone class':26s} {'confirm':>8s}  state")
    print("-" * 100)
    for rule in rules:
        state = "enabled" if rule.enabled else "DISABLED"
        print(
            f"{rule.id:34s} {rule.severity.value:4s} {rule.basis:11s} "
            f"{(rule.zone_class or '-'):26s} {rule.persistence_s:7.1f}s  {state}"
        )
        if rule.notes:
            for line in _wrap(rule.notes, 96):
                print(f"{'':8s}{line}")
    return 0


def _wrap(text: str, width: int) -> list[str]:
    words, lines, current = text.split(), [], ""
    for word in words:
        if len(current) + len(word) + 1 > width:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        lines.append(current)
    return lines


def _persist(args, rules, site, scenario, result) -> None:
    """Write the run, its events, its audit trail and its abstentions to the store."""
    run_id = args.run_id or f"{args.scenario}@{int(scenario.frames[0].ts)}"
    with EventStore(args.store) as store:
        store.start_run(
            run_id,
            site.id,
            rules,
            args.model_version,
            scenario.frames[0].ts if scenario.frames else 0.0,
            scenario=scenario.name,
            camera_count=len(site.cameras),
        )
        added = sum(1 for event in result.events if store.append_event(event, run_id=run_id))
        store.record_suppressed(run_id, result.engine.suppressed)
        store.record_coverage(run_id, result.coverage)
        store.finish_run(run_id, scenario.frames[-1].ts if scenario.frames else 0.0)
        stats = store.stats()
        chain = store.verify_chain()

    print()
    print(f"stored run {run_id}: {added} events ({len(result.events) - added} already present)")
    print(f"  audit chain: {chain.entries} entries, head {chain.head_hash[:16]}...")
    print(f"  chain verification: {'OK' if chain.ok else 'FAILED -- ' + '; '.join(chain.problems)}")
    print(f"  overdue (never dispositioned): {stats['undispositioned']}")


def cmd_replay(args) -> int:
    rules, site = _load(args)
    scenario = SCENARIOS[args.scenario]()
    engine = Engine(rules, site.registry)
    result = run_frames(engine, scenario.frames)

    if args.store:
        _persist(args, rules, site, scenario, result)

    if args.json:
        payload = build_payload(scenario, result, rules, site)
        print(json.dumps(payload, indent=2, default=str))
        return 0

    print(f"scenario: {scenario.name} -- {scenario.description}")
    print(f"site:     {site.name}")
    print(f"frames:   {len(scenario.frames)} over {scenario.duration_s:.0f}s of simulated time")
    print()
    print("events")
    print("-" * 100)
    print(describe_events(result.events) or "  (none)")
    print()
    print("severity", severity_breakdown(result.events))
    print()
    print(result.summary())
    return 0


def cmd_report(args) -> int:
    from report import build_report, render_markdown  # type: ignore

    if not os.path.exists(args.path):
        print(f"no such store: {args.path}", file=sys.stderr)
        return 2
    with EventStore(args.path) as store:
        report = build_report(store, sla_s=args.sla)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(render_markdown(report))
    return 0


def cmd_triage(args) -> int:
    from triage import build_queue, export, render_summary  # type: ignore

    if not os.path.exists(args.path):
        print(f"no such store: {args.path}", file=sys.stderr)
        return 2
    with EventStore(args.path) as store:
        queue = build_queue(list(store.events()), max_per_bucket=args.max_per_bucket)
    if args.out:
        manifest = export(queue, args.out)
        print(
            f"exported {manifest['exported']} of {manifest['dismissed_total']} dismissed alerts to "
            f"{args.out}/ (dataset {manifest['dataset_hash']})"
        )
    else:
        print(json.dumps(queue.manifest(), indent=2) if args.json
              else render_summary(queue, queue.manifest()))
    return 0


def cmd_store(args) -> int:
    with EventStore(args.path) as store:
        stats = store.stats()
        chain = store.verify_chain()
        summary = store.suppression_summary()
        events = list(store.events())

    print(f"store: {args.path}")
    print(f"  schema {stats['schema_version']} · {stats['runs']} run(s) · {stats['events']} event(s) · "
          f"{stats['audit_entries']} audit entries")
    print(f"  by severity: {stats['by_severity'] or 'none'}")
    print(f"  by status:   {stats['by_status'] or 'none'}")
    print(f"  never dispositioned: {stats['undispositioned']}")
    print()
    print("audit chain")
    print(f"  entries {chain.entries} · head {chain.head_hash[:24]}...")
    if chain.ok:
        print("  VERIFIED -- every entry commits to its predecessor")
    else:
        print("  TAMPERING DETECTED:")
        for problem in chain.problems:
            print(f"    - {problem}")
    print()
    if summary:
        print("declined observations (why the alert queue is short)")
        for row in summary[:12]:
            print(f"  {row['camera_id']:8s} {row['rule_id']:32s} {row['reason']:22s} {row['count']:6d}")
    else:
        print("declined observations: none recorded")
    print()
    open_events = [e for e in events if e["status"] == "open"]
    if open_events:
        print("open events")
        for event in open_events:
            print(f"  {event['event_id']:12s} {event['severity']:3s} {event['camera_id']:8s} "
                  f"{event['rule_id']:32s} {event['description'][:40]}")
    return 0 if chain.ok else 1


def cmd_demo(args) -> int:
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    from build_demo import build  # type: ignore

    html, payload = build(args.scenario)
    out = args.out or os.path.join(ROOT, "demo", "index.html")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as handle:
        handle.write(html)
    print(f"wrote {out}")
    print(
        f"  {payload['kpis']['alerts']} alerts "
        f"({payload['kpis']['p1']} P1), "
        f"{payload['kpis']['declined']} declined observations"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="obsidian", description="Phase 0 reference implementation for Obsidian Surveillance"
    )
    parser.add_argument("--rules", default=DEFAULT_RULES, help="rule document (YAML or JSON)")
    parser.add_argument("--site", default=DEFAULT_SITE, help="site document (YAML or JSON)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("validate", help="check rules and site configuration").set_defaults(func=cmd_validate)
    sub.add_parser("rules", help="list rules").set_defaults(func=cmd_rules)

    replay = sub.add_parser("replay", help="run a scenario through the engine")
    replay.add_argument("--scenario", default="riverside-morning", choices=sorted(SCENARIOS))
    replay.add_argument("--json", action="store_true", help="emit the board payload as JSON")
    replay.add_argument("--store", default=None, help="persist the run to a SQLite event store")
    replay.add_argument("--run-id", default=None, help="run identifier (default: scenario@start)")
    replay.add_argument("--model-version", default="synthetic-observations",
                        help="model build that produced the observations, for provenance")
    replay.set_defaults(func=cmd_replay)

    store_cmd = sub.add_parser("store", help="verify and report on an event store")
    store_cmd.add_argument("path")
    store_cmd.set_defaults(func=cmd_store)

    triage_cmd = sub.add_parser("triage", help="export dismissals into a routed annotation queue")
    triage_cmd.add_argument("path")
    triage_cmd.add_argument("--out", default=None, help="write jsonl/csv/manifest here")
    triage_cmd.add_argument("--json", action="store_true", help="emit the manifest as JSON")
    triage_cmd.add_argument("--max-per-bucket", type=int, default=3)
    triage_cmd.set_defaults(func=cmd_triage)

    report_cmd = sub.add_parser("report", help="weekly operating report from an event store")
    report_cmd.add_argument("path")
    report_cmd.add_argument("--json", action="store_true", help="emit the payload as JSON")
    report_cmd.add_argument("--sla", type=float, default=300.0, help="response SLA in seconds")
    report_cmd.set_defaults(func=cmd_report)

    demo = sub.add_parser("demo", help="regenerate the operator board")
    demo.add_argument("--scenario", default="riverside-morning", choices=sorted(SCENARIOS))
    demo.add_argument("--out", default=None)
    demo.set_defaults(func=cmd_demo)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
