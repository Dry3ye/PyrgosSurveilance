"""Tests for the weekly report.

A report is where a product usually stops being honest: point estimates with no denominators,
"accuracy" with no definition, a coverage number averaged across cameras that hides the one that
failed. These tests pin the honesty properties.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import report as report_tool  # noqa: E402
import seed_pilot  # noqa: E402
from engine.model import DismissReason, Event, Severity  # noqa: E402
from engine.rules import load_rules  # noqa: E402
from engine.store import EventStore  # noqa: E402

RULES_PATH = os.path.join(ROOT, "config", "rules", "mvp.yaml")


def make_store(with_dispositions: bool = True) -> EventStore:
    store = EventStore(":memory:")
    rules = load_rules(RULES_PATH)
    store.start_run("r1", "site-x", rules, "test-model", 0.0)
    store.finish_run("r1", 8 * 3600.0)
    store.record_coverage(
        "r1",
        {
            "cam-01": {"classifiable": 900, "total": 1000},
            "cam-02": {"classifiable": 250, "total": 1000},
        },
    )
    store.record_suppressed(
        "r1",
        [],
    )
    events = [
        ("EV-1", "fall.edge.proximity", "cam-01", Severity.P2, "actioned"),
        ("EV-2", "fall.edge.proximity", "cam-01", Severity.P2, "closed"),
        ("EV-3", "ppe.helmet.absent_in_zone", "cam-02", Severity.P2, "false_positive"),
        ("EV-4", "ppe.helmet.absent_in_zone", "cam-02", Severity.P2, "false_positive"),
        ("EV-5", "zone.exclusion.intrusion", "cam-01", Severity.P1, "escalated"),
        ("EV-6", "person.down.no_motion", "cam-01", Severity.P1, "open"),
    ]
    for event_id, rule, camera, severity, outcome in events:
        event = Event(
            rule_id=rule,
            rule_version=1,
            camera_id=camera,
            severity=severity,
            description="test event",
            ts=100.0 + int(event_id[-1]),
            confidence=0.9,
            event_id=event_id,
        )
        store.append_event(event, run_id="r1")
        if not with_dispositions or outcome in ("open", "escalated"):
            continue
        if outcome == "actioned":
            store.record_disposition(event_id, run_id="r1", actor="a", ts=160.0, action="action_taken")
        elif outcome == "closed":
            store.record_disposition(event_id, run_id="r1", actor="a", ts=220.0, action="closed")
        elif outcome == "false_positive":
            store.record_disposition(
                event_id,
                run_id="r1",
                actor="a",
                ts=130.0,
                action="dismissed",
                detail=DismissReason.FALSE_POSITIVE_OCCLUSION.value,
            )
    return store


class TestReportMaths(unittest.TestCase):
    def setUp(self):
        self.store = make_store()
        self.report = report_tool.build_report(self.store)
        self.markdown = report_tool.render_markdown(self.report)

    def tearDown(self):
        self.store.close()

    def test_period_comes_from_the_runs_not_the_event_timestamps(self):
        self.assertAlmostEqual(self.report["period_hours"], 8.0)

    def test_precision_excludes_unresolved_and_carries_the_interval(self):
        overall = self.report["overall"]
        self.assertEqual(overall["total"], 6)
        self.assertEqual(overall["decided"], 4)
        self.assertAlmostEqual(overall["precision"], 0.5)
        lo, hi = overall["precision_ci"]
        self.assertLess(lo, 0.5)
        self.assertGreater(hi, 0.5)

    def test_coverage_is_per_camera_and_never_averaged(self):
        cameras = {c["camera_id"]: c for c in self.report["cameras"]}
        self.assertFalse(cameras["cam-02"]["adequate"])
        self.assertTrue(cameras["cam-01"]["adequate"])
        self.assertIn("**below gate**", self.markdown)

    def test_every_headline_number_carries_a_denominator_column(self):
        self.assertIn("| Measure | Value | Denominator |", self.markdown)
        # The precision row must name the sample it was computed from, not just the percentage.
        self.assertIn("| 4 judged |", self.markdown)
        self.assertIn("| 6 raised |", self.markdown)

    def test_caveat_is_present_and_not_a_footnote(self):
        self.assertIn("Read the caveat before the numbers", self.markdown)
        self.assertIn("recall cannot be estimated", self.markdown)

    def test_system_events_are_excluded_from_precision(self):
        event = Event(
            rule_id="system.coverage",
            rule_version=1,
            camera_id="cam-02",
            severity=Severity.P2,
            description="Camera not delivering analysable frames",
            ts=500.0,
            confidence=1.0,
            event_id="EV-SYS",
        )
        self.store.append_event(event, run_id="r1")
        rebuilt = report_tool.build_report(self.store)
        self.assertEqual(rebuilt["overall"]["total"], 6)
        self.assertEqual(rebuilt["system_events"], 1)


class TestActions(unittest.TestCase):
    def setUp(self):
        self.store = make_store()
        self.report = report_tool.build_report(self.store)

    def tearDown(self):
        self.store.close()

    def test_unresolved_p1_outranks_everything_else(self):
        actions = self.report["actions"]
        self.assertEqual(actions[0]["priority"], "high")
        self.assertEqual(actions[0]["subject"], "P1 response")

    def test_below_gate_camera_produces_a_re_aim_or_replace_decision(self):
        subjects = {a["subject"] for a in self.report["actions"]}
        self.assertIn("cam-02", subjects)

    def test_below_floor_rule_is_called_out_with_its_interval(self):
        helmet = [a for a in self.report["actions"] if a["subject"] == "ppe.helmet.absent_in_zone"]
        self.assertTrue(helmet)
        self.assertIn("95% CI", helmet[0]["action"])

    def test_actions_are_ordered_high_first(self):
        priorities = [a["priority"] for a in self.report["actions"]]
        self.assertEqual(priorities, sorted(priorities, key=lambda p: {"high": 0, "medium": 1, "none": 2}[p]))

    def test_no_data_is_reported_as_no_data_not_as_success(self):
        store = make_store(with_dispositions=False)
        blank = report_tool.build_report(store)
        subjects = [a["subject"] for a in blank["actions"]]
        self.assertIn("process", subjects)
        self.assertIsNone(blank["overall"]["precision"])
        store.close()

    def test_quiet_week_says_hold(self):
        store = EventStore(":memory:")
        store.start_run("r", "s", load_rules(RULES_PATH), "m", 0.0)
        store.finish_run("r", 3600.0)
        quiet = report_tool.build_report(store)
        self.assertEqual(quiet["actions"][0]["priority"], "none")
        store.close()


class TestReportOutput(unittest.TestCase):
    def test_json_is_the_same_payload_as_the_markdown(self):
        store = make_store()
        payload = report_tool.build_report(store)
        rendered = report_tool.render_markdown(payload)
        self.assertIn(str(payload["overall"]["total"]), rendered)
        json.dumps(payload)  # must be serialisable for the dashboard
        store.close()

    def test_cli_writes_markdown_to_a_file(self):
        store = make_store()
        path = os.path.join(tempfile.mkdtemp(), "pilot.db")
        store.close()
        other = EventStore(path)
        other.start_run("r1", "s", load_rules(RULES_PATH), "m", 0.0)
        other.finish_run("r1", 3600.0)
        other.close()

        out = os.path.join(os.path.dirname(path), "report.md")
        code = report_tool.main([path, "--out", out])
        self.assertEqual(code, 0)
        with open(out, encoding="utf-8") as handle:
            self.assertIn("# Weekly safety monitoring report", handle.read())

    def test_missing_store_is_an_error_not_an_empty_report(self):
        self.assertEqual(report_tool.main(["/nonexistent/store.db"]), 2)


class TestSeedPilot(unittest.TestCase):
    """The demo data must keep telling the story the report is designed to surface."""

    @classmethod
    def setUpClass(cls):
        cls.path = os.path.join(tempfile.mkdtemp(), "pilot.db")
        seed_pilot.seed(cls.path)
        with EventStore(cls.path) as store:
            cls.report = report_tool.build_report(store)

    def test_seeded_report_has_every_section(self):
        markdown = report_tool.render_markdown(self.report)
        for heading in (
            "## 1. Headline",
            "## 2. Response",
            "## 3. By rule",
            "## 4. By camera",
            "## 5. Why the system declined to alert",
            "## 6. Decisions for this week",
        ):
            self.assertIn(heading, markdown)

    def test_bad_camera_shows_up_as_below_gate(self):
        cameras = {c["camera_id"]: c for c in self.report["cameras"]}
        self.assertFalse(cameras["cam-02"]["adequate"])
        self.assertTrue(cameras["cam-01"]["adequate"])

    def test_the_drowning_rule_is_visible(self):
        rules = {r["rule_id"]: r for r in self.report["rules"]}
        helmet = rules["ppe.helmet.absent_in_zone"]
        self.assertGreater(helmet["total"], 5)
        self.assertLess(helmet["precision"], report_tool.PRECISION_FLOOR)

    def test_the_working_rule_is_visible(self):
        rules = {r["rule_id"]: r for r in self.report["rules"]}
        edge = rules["fall.edge.proximity"]
        self.assertGreaterEqual(edge["precision"], 0.8)

    def test_abstentions_dominate_the_camera_totals(self):
        self.assertGreater(self.report["declined_total"], 1000)

    def test_provenance_is_recorded(self):
        self.assertEqual(self.report["model_versions"], ["synthetic-demo"])
        self.assertEqual(len(self.report["ruleset_hashes"]), 1)


if __name__ == "__main__":
    unittest.main()
