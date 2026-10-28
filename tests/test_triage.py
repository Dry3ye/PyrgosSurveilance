"""Tests for the triage export.

The queue is the bridge from operator behaviour back into the model, so it is also the place where
a bad label does the most damage. Most of these tests are about refusing to export a contradiction.
"""

from __future__ import annotations

import csv
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import triage as triage_cli  # noqa: E402
from engine.triage import ROUTES, build_queue  # noqa: E402


def dismissed(**overrides):
    base = {
        "event_id": "EV-1",
        "run_id": "r1",
        "rule_id": "ppe.helmet.absent_in_zone",
        "camera_id": "cam-02",
        "zone": "z-l2-laydown",
        "severity": "P2",
        "status": "dismissed",
        "dismiss_reason": "false_positive_model",
        "ts": 100.0,
        "observability": {"person_px": 88.0, "occlusion": 0.12, "blur": 96.0, "lux": 210.0},
        "evidence": {"bbox": [600, 300, 660, 470], "frame_ts": 100.0},
    }
    base.update(overrides)
    return base


class TestRouting(unittest.TestCase):
    def test_each_reason_code_has_an_owner(self):
        for reason, route in {
            "false_positive_model": "model",
            "false_positive_occlusion": "envelope",
            "false_positive_lighting": "envelope",
            "false_positive_zone_polygon": "configuration",
            "legitimate_exception": "rule_logic",
            "duplicate": "dedupe",
            "other": "manual",
        }.items():
            queue = build_queue([dismissed(dismiss_reason=reason)])
            self.assertEqual(queue.items[0].route, route, reason)
            self.assertIn(queue.items[0].route, ROUTES)

    def test_every_route_names_an_owner_and_a_task(self):
        for route in ROUTES.values():
            self.assertTrue(route.owner)
            self.assertTrue(route.task)
            self.assertTrue(route.description)

    def test_already_corrected_is_counted_and_not_exported(self):
        queue = build_queue(
            [
                dismissed(event_id="a", dismiss_reason="already_corrected"),
                dismissed(event_id="b", dismiss_reason="false_positive_model"),
            ]
        )
        self.assertEqual(len(queue.items), 1)
        self.assertEqual(queue.excluded["already_corrected"], 1)
        self.assertEqual(queue.total_dismissed, 2)

    def test_undismissed_events_never_enter_the_queue(self):
        queue = build_queue(
            [
                dismissed(event_id="a", status="open"),
                dismissed(event_id="b", status="closed"),
                dismissed(event_id="c"),
            ]
        )
        self.assertEqual([i.event_id for i in queue.items], ["c"])


class TestConflicts(unittest.TestCase):
    def test_truthful_occlusion_dismissal_is_not_flagged(self):
        queue = build_queue(
            [dismissed(dismiss_reason="false_positive_occlusion",
                       observability={"person_px": 88.0, "occlusion": 0.55})]
        )
        self.assertEqual(queue.items[0].conflicts, [])

    def test_occlusion_dismissal_with_low_measured_occlusion_is_flagged(self):
        queue = build_queue(
            [dismissed(dismiss_reason="false_positive_occlusion",
                       observability={"person_px": 88.0, "occlusion": 0.08})]
        )
        self.assertTrue(queue.items[0].conflicts)
        self.assertIn("occlusion=0.08", queue.items[0].conflicts[0])

    def test_lighting_dismissal_in_good_light_is_flagged(self):
        queue = build_queue(
            [dismissed(dismiss_reason="false_positive_lighting",
                       observability={"person_px": 88.0, "lux": 210.0})]
        )
        self.assertTrue(any("illumination" in c for c in queue.items[0].conflicts))

    def test_lighting_dismissal_in_darkness_is_not_flagged(self):
        queue = build_queue(
            [dismissed(dismiss_reason="false_positive_lighting",
                       observability={"person_px": 88.0, "lux": 14.0})]
        )
        self.assertEqual(queue.items[0].conflicts, [])

    def test_model_dismissal_below_the_envelope_blames_the_gate_not_the_model(self):
        queue = build_queue(
            [dismissed(dismiss_reason="false_positive_model",
                       observability={"person_px": 41.0, "occlusion": 0.05})]
        )
        conflicts = queue.items[0].conflicts
        self.assertTrue(conflicts)
        self.assertIn("observability gate", conflicts[0])

    def test_zone_polygon_dismissal_without_a_zone_is_flagged(self):
        queue = build_queue([dismissed(dismiss_reason="false_positive_zone_polygon", zone=None)])
        self.assertTrue(any("no zone" in c for c in queue.items[0].conflicts))

    def test_missing_reason_is_flagged_for_manual_classification(self):
        queue = build_queue([dismissed(dismiss_reason=None)])
        self.assertEqual(queue.items[0].route, "manual")
        self.assertTrue(any("no usable reason" in c for c in queue.items[0].conflicts))

    def test_conflicts_raise_priority_above_clean_items(self):
        queue = build_queue(
            [
                dismissed(event_id="clean", dismiss_reason="false_positive_occlusion",
                          observability={"person_px": 88.0, "occlusion": 0.6}),
                dismissed(event_id="conflict", dismiss_reason="false_positive_occlusion",
                          observability={"person_px": 88.0, "occlusion": 0.05}),
            ]
        )
        self.assertEqual(queue.items[0].event_id, "conflict")
        self.assertGreater(queue.items[0].priority, queue.items[1].priority)


class TestSampling(unittest.TestCase):
    def _flood(self, count: int, **overrides):
        return [
            dismissed(event_id=f"EV-{i:03d}", ts=float(i), **overrides) for i in range(count)
        ]

    def test_near_identical_frames_collapse(self):
        queue = build_queue(self._flood(20), max_per_bucket=3)
        self.assertEqual(len(queue.items), 3)
        self.assertEqual(queue.collapsed, 17)

    def test_conflicting_items_bypass_the_bucket_limit(self):
        events = [
            dismissed(event_id=f"EV-{i}", dismiss_reason="false_positive_occlusion",
                      observability={"person_px": 88.0, "occlusion": 0.05})
            for i in range(6)
        ]
        queue = build_queue(events, max_per_bucket=1)
        self.assertEqual(len(queue.items), 6)

    def test_selection_is_deterministic(self):
        events = self._flood(12)
        first = build_queue(events, max_per_bucket=3)
        second = build_queue(list(reversed(events)), max_per_bucket=3)
        self.assertEqual([i.event_id for i in first.items], [i.event_id for i in second.items])
        self.assertEqual(first.dataset_hash(), second.dataset_hash())

    def test_dataset_hash_changes_when_the_selection_changes(self):
        events = self._flood(6)
        wide = build_queue(events, max_per_bucket=3)
        narrow = build_queue(events, max_per_bucket=2)
        self.assertNotEqual(wide.dataset_hash(), narrow.dataset_hash())
        self.assertEqual(len(wide.items), 3)
        self.assertEqual(len(narrow.items), 2)


class TestManifest(unittest.TestCase):
    def setUp(self):
        self.queue = build_queue(
            [
                dismissed(event_id="a", dismiss_reason="false_positive_model"),
                dismissed(event_id="b", dismiss_reason="legitimate_exception", severity="P1"),
                dismissed(event_id="c", dismiss_reason="duplicate"),
                dismissed(event_id="d", dismiss_reason="already_corrected"),
            ]
        )
        self.manifest = self.queue.manifest()

    def test_counts_are_internally_consistent(self):
        self.assertEqual(self.manifest["dismissed_total"], 4)
        self.assertEqual(self.manifest["exported"], 3)
        self.assertEqual(sum(v["count"] for v in self.manifest["by_route"].values()), 3)
        self.assertEqual(self.manifest["excluded"], {"already_corrected": 1})

    def test_routes_carry_owner_and_task(self):
        for route, info in self.manifest["by_route"].items():
            self.assertEqual(info["owner"], ROUTES[route].owner)
            self.assertTrue(info["task"])

    def test_privacy_and_warning_are_in_the_manifest_not_the_readme(self):
        self.assertIn("bbox", self.manifest["privacy"])
        self.assertIn("not ground truth", self.manifest["note"])

    def test_conflict_count_matches_the_items(self):
        self.assertEqual(
            self.manifest["conflicting_reason_codes"],
            sum(1 for item in self.queue.items if item.conflicts),
        )


class TestSerialisation(unittest.TestCase):
    def test_jsonl_round_trips(self):
        queue = build_queue([dismissed()])
        payload = json.loads(queue.to_jsonl())
        self.assertEqual(payload["event_id"], "EV-1")
        self.assertEqual(payload["route"], "model")
        self.assertEqual(payload["owner"], "ML team")

    def test_csv_has_a_stable_header(self):
        queue = build_queue([dismissed()])
        handle = io.StringIO()
        rows = queue.csv_rows()
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
        header = handle.getvalue().splitlines()[0]
        for column in ("event_id", "route", "person_px", "occlusion", "conflicts"):
            self.assertIn(column, header)

    def test_empty_queue_serialises_to_empty_string(self):
        self.assertEqual(build_queue([]).to_jsonl(), "")


class TestCommandLine(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = os.path.join(self.dir, "pilot.db")
        import seed_pilot

        seed_pilot.seed(self.store)

    def test_summary_prints_routes_and_conflicts(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = triage_cli.main([self.store, "summary"])
        text = out.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("TRIAGE QUEUE", text)
        self.assertIn("CONFLICTING REASON CODES", text)
        self.assertIn("dataset hash:", text)

    def test_export_writes_three_files(self):
        out_dir = os.path.join(self.dir, "triage")
        with redirect_stdout(io.StringIO()):
            code = triage_cli.main([self.store, "export", "--out", out_dir])
        self.assertEqual(code, 0)
        for name in ("triage.jsonl", "triage.csv", "manifest.json"):
            self.assertTrue(os.path.exists(os.path.join(out_dir, name)), name)
        with open(os.path.join(out_dir, "manifest.json"), encoding="utf-8") as handle:
            manifest = json.load(handle)
        self.assertGreater(manifest["exported"], 0)
        self.assertGreaterEqual(manifest["conflicting_reason_codes"], 1)

    def test_missing_store_is_an_error(self):
        self.assertEqual(triage_cli.main([os.path.join(self.dir, "nope.db")]), 2)

    def test_seeded_week_routes_to_every_owner_that_matters(self):
        with redirect_stdout(io.StringIO()):
            triage_cli.main([self.store, "summary"])
        from engine.store import EventStore

        with EventStore(self.store) as store:
            queue = build_queue(list(store.events()))
        routes = {item.route for item in queue.items}
        self.assertIn("envelope", routes)
        self.assertIn("rule_logic", routes)
        self.assertIn("model", routes)


if __name__ == "__main__":
    unittest.main()
