#!/usr/bin/env python3
"""Obsidian Surveillance -- developer CLI for the Phase 0 reference implementation.

    python3 tools/obsidian.py validate              # check rules + site configuration
    python3 tools/obsidian.py rules                 # list rules, basis and status
    python3 tools/obsidian.py replay                # run a scenario, print events + declines
    python3 tools/obsidian.py replay --json         # machine-readable output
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


def cmd_replay(args) -> int:
    rules, site = _load(args)
    scenario = SCENARIOS[args.scenario]()
    engine = Engine(rules, site.registry)
    result = run_frames(engine, scenario.frames)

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
    replay.set_defaults(func=cmd_replay)

    demo = sub.add_parser("demo", help="regenerate the operator board")
    demo.add_argument("--scenario", default="riverside-morning", choices=sorted(SCENARIOS))
    demo.add_argument("--out", default=None)
    demo.set_defaults(func=cmd_demo)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
