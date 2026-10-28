"""Run a scenario through the engine and report what happened -- including what did not.

Used by the tests, by ``make demo`` and by anyone reviewing whether the reasoning layer behaves
as the design documents claim.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Iterable

from .engine import Engine
from .model import Event, Frame, Severity
from .rules import RuleSet
from .site import Site


@dataclass
class RunResult:
    engine: Engine
    events: list[Event]
    alerts_by_rule: dict[str, int]
    suppressed_by_reason: dict[str, int]
    coverage: dict[str, dict]
    frames: int

    def summary(self) -> str:
        lines = [f"frames processed: {self.frames}"]
        lines.append("alerts by rule:")
        if not self.alerts_by_rule:
            lines.append("  (none)")
        for rule, count in sorted(self.alerts_by_rule.items()):
            lines.append(f"  {rule:34s} {count}")
        lines.append("declined observations by reason:")
        if not self.suppressed_by_reason:
            lines.append("  (none)")
        for reason, count in sorted(self.suppressed_by_reason.items(), key=lambda kv: -kv[1]):
            lines.append(f"  {reason:34s} {count}")
        lines.append("coverage (classifiable fraction of assessments):")
        for camera, report in sorted(self.coverage.items()):
            cov = report.get("coverage")
            shown = "n/a" if cov is None else f"{cov:.0%}"
            lines.append(
                f"  {camera:12s} {shown:>5s}  ({report['classifiable']}/{report['total']} assessments)"
            )
            for reason, count in list(report.get("by_reason", {}).items())[:4]:
                lines.append(f"      unknown: {reason} x{count}")
        return "\n".join(lines)


def run_frames(engine: Engine, frames: Iterable[Frame], escalate: bool = True) -> RunResult:
    last_ts = 0.0
    count = 0
    for frame in frames:
        engine.tick(frame)
        last_ts = max(last_ts, frame.ts)
        count += 1
        if escalate:
            engine.escalate_due(frame.ts)

    events = list(engine.events.values())
    return RunResult(
        engine=engine,
        events=events,
        alerts_by_rule=dict(Counter(e.rule_id for e in events)),
        suppressed_by_reason=dict(Counter(s.reason for s in engine.suppressed)),
        coverage=engine.coverage_report(),
        frames=count,
    )


def describe_events(events: list[Event], t0: float = 9 * 3600.0) -> str:
    lines = []
    for event in sorted(events, key=lambda e: e.ts):
        tag = event.severity.value
        status = event.status.value
        when = f"t+{event.ts - t0:6.1f}s"
        latency = (event.confirmed_ts or event.ts) - event.ts
        lines.append(
            f"[{tag}] {when} {event.camera_id:7s} {event.rule_id:28s} "
            f"({status:10s} conf={event.confidence:.2f} confirm={latency:5.1f}s "
            f"dur={event.age_s:6.1f}s) :: {event.description}"
        )
    return "\n".join(lines)


def severity_breakdown(events: list[Event]) -> dict[str, int]:
    counter = Counter(e.severity for e in events)
    return {s.value: counter.get(s, 0) for s in Severity}
