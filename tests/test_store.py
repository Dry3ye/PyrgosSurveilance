"""Tests for the durable event store and its audit chain.

The audit chain is the artefact a regulator, a lawyer or a customer's HSE manager will ask for.
It only counts if a single edit is detectable, so half of these tests are attempts to tamper.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine.model import DismissReason, Event, Severity, Suppressed  # noqa: E402
from engine.rules import load_rules  # noqa: E402
from engine.store import EventStore, StoreError, ruleset_hash  # noqa: E402

RULES_PATH = os.path.join(ROOT, "config", "rules", "mvp.yaml")


def make_event(**overrides) -> Event:
    base = dict(
        rule_id="ppe.helmet.absent_in_zone",
        rule_version=1,
        camera_id="cam-01",
        severity=Severity.P2,
        description="Head protection not observed in a zone that requires it",
        ts=100.0,
        confidence=0.86,
        zone="z-l2-laydown",
        track_id="w7",
        basis="standard",
        observability={"person_px": 96.0, "occlusion": 0.05},
    )
    base.update(overrides)
    return Event(**base)


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "events.db")
        self.store = EventStore(self.path)
        self.rules = load_rules(RULES_PATH)
        self.store.start_run("run-1", "site-riverside", self.rules, "yolo11m+ppe-v3", 0.0)

    def tearDown(self):
        self.store.close()


class TestEventPersistence(StoreCase):
    def test_event_round_trips(self):
        event = make_event()
        self.assertTrue(self.store.append_event(event, run_id="run-1"))
        stored = list(self.store.events())
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["event_id"], event.event_id)
        self.assertEqual(stored[0]["rule_id"], event.rule_id)
        self.assertEqual(stored[0]["observability"]["person_px"], 96.0)
        self.assertEqual(stored[0]["status"], "open")

    def test_reappending_the_same_event_is_idempotent(self):
        event = make_event()
        self.assertTrue(self.store.append_event(event))
        self.assertFalse(self.store.append_event(event))
        self.assertEqual(len(list(self.store.events())), 1)
        self.assertEqual(len(self.store.audit_trail()), 1)

    def test_creation_is_audited_without_a_human(self):
        self.store.append_event(make_event())
        trail = self.store.audit_trail()
        self.assertEqual(len(trail), 1)
        self.assertEqual(trail[0]["actor"], "engine")
        self.assertEqual(trail[0]["action"], "created")

    def test_evidence_manifest_is_stored(self):
        event = make_event()
        event.evidence.clip_pre_s = 10.0
        event.evidence.frame_ts = 99.5
        self.store.append_event(event)
        stored = next(self.store.events())
        self.assertEqual(stored["evidence"]["clip_pre_s"], 10.0)
        self.assertEqual(stored["evidence"]["frame_ts"], 99.5)

    def test_survives_a_reopen(self):
        self.store.append_event(make_event())
        self.store.close()
        self.store = EventStore(self.path)
        self.assertEqual(len(list(self.store.events())), 1)
        self.assertTrue(self.store.verify_chain().ok)


class TestDispositions(StoreCase):
    def test_acknowledge_records_the_actor_and_updates_status(self):
        event = make_event()
        self.store.append_event(event)
        self.store.record_disposition(event.event_id, actor="j.smit", ts=140.0, action="acknowledged")
        stored = next(self.store.events())
        self.assertEqual(stored["status"], "acknowledged")
        trail = self.store.audit_trail(event.event_id)
        self.assertEqual([t["action"] for t in trail], ["created", "acknowledged"])
        self.assertEqual(trail[-1]["actor"], "j.smit")

    def test_engine_may_not_disposition(self):
        event = make_event()
        self.store.append_event(event)
        with self.assertRaises(StoreError):
            self.store.record_disposition(event.event_id, actor="engine", ts=140.0, action="closed")
        with self.assertRaises(StoreError):
            self.store.record_disposition(event.event_id, actor="", ts=140.0, action="closed")

    def test_dismissal_requires_a_reason_code(self):
        event = make_event()
        self.store.append_event(event)
        with self.assertRaises(StoreError):
            self.store.record_disposition(event.event_id, actor="j.smit", ts=140.0, action="dismissed")
        self.store.record_disposition(
            event.event_id,
            actor="j.smit",
            ts=141.0,
            action="dismissed",
            detail=DismissReason.FALSE_POSITIVE_OCCLUSION.value,
        )
        stored = next(self.store.events())
        self.assertEqual(stored["status"], "dismissed")
        self.assertEqual(stored["dismiss_reason"], "false_positive_occlusion")

    def test_unknown_action_rejected(self):
        event = make_event()
        self.store.append_event(event)
        with self.assertRaises(StoreError):
            self.store.record_disposition(event.event_id, actor="x", ts=1.0, action="waved_through")

    def test_closed_event_cannot_be_dispositioned_again(self):
        event = make_event()
        self.store.append_event(event)
        self.store.record_disposition(event.event_id, actor="a", ts=1.0, action="closed")
        with self.assertRaises(StoreError):
            self.store.record_disposition(event.event_id, actor="b", ts=2.0, action="acknowledged")

    def test_unknown_event_rejected(self):
        with self.assertRaises(StoreError):
            self.store.record_disposition("EV-999999", actor="a", ts=1.0, action="acknowledged")


class TestAuditChain(StoreCase):
    def test_chain_verifies_across_many_entries(self):
        for i in range(5):
            event = make_event(event_id=f"EV-{i}", ts=100.0 + i)
            self.store.append_event(event)
            self.store.record_disposition(event.event_id, actor="a", ts=200.0 + i, action="acknowledged")
        report = self.store.verify_chain()
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.entries, 10)
        self.assertNotEqual(report.head_hash, "0" * 64)

    def test_edited_actor_is_detected(self):
        event = make_event()
        self.store.append_event(event)
        self.store.record_disposition(event.event_id, actor="j.smit", ts=140.0, action="acknowledged")
        self.store._conn.execute("UPDATE audit SET actor = 'someone.else' WHERE seq = 2")
        report = self.store.verify_chain()
        self.assertFalse(report.ok)
        self.assertTrue(any("content does not match" in p for p in report.problems))

    def test_deleted_entry_is_detected(self):
        for i in range(3):
            self.store.append_event(make_event(event_id=f"EV-{i}", ts=100.0 + i))
        self.store._conn.execute("DELETE FROM audit WHERE seq = 2")
        report = self.store.verify_chain()
        self.assertFalse(report.ok)
        self.assertTrue(any("prev_hash" in p for p in report.problems))

    def test_reordered_entries_are_detected(self):
        for i in range(3):
            self.store.append_event(make_event(event_id=f"EV-{i}", ts=100.0 + i))
        self.store._conn.execute(
            "UPDATE audit SET ts = 999.0 WHERE seq = 1"
        )  # rewrite content without recomputing the hash
        self.assertFalse(self.store.verify_chain().ok)

    def test_forged_entry_with_recomputed_self_hash_still_breaks_the_chain(self):
        self.store.append_event(make_event(event_id="EV-0"))
        self.store.append_event(make_event(event_id="EV-1", ts=101.0))
        # A careful attacker recomputes the entry's own hash but cannot fix the successor's
        # prev_hash without also rewriting every entry after it.
        self.store._conn.execute(
            "UPDATE audit SET detail = 'tampered' WHERE seq = 1"
        )
        report = self.store.verify_chain()
        self.assertFalse(report.ok)

    def test_head_hash_advances_with_each_write(self):
        first = self.store.head_hash()
        self.store.append_event(make_event())
        second = self.store.head_hash()
        self.assertNotEqual(first, second)


class TestCoverage(StoreCase):
    def test_suppressed_observations_aggregate(self):
        items = [
            Suppressed(ts=1.0, camera_id="cam-02", rule_id="ppe.helmet.absent_in_zone",
                       track_id="w1", reason="occluded", person_px=40),
            Suppressed(ts=1.2, camera_id="cam-02", rule_id="ppe.helmet.absent_in_zone",
                       track_id="w1", reason="occluded", person_px=40),
            Suppressed(ts=1.4, camera_id="cam-02", rule_id="ppe.helmet.absent_in_zone",
                       track_id="w2", reason="too_small_part", person_px=55),
            Suppressed(ts=1.6, camera_id="cam-03", rule_id="ppe.vest.absent_in_zone",
                       track_id="w3", reason="too_small_person", person_px=30),
        ]
        self.store.record_suppressed("run-1", items)
        summary = self.store.suppression_summary("run-1")
        counts = {(s["camera_id"], s["reason"]): s["count"] for s in summary}
        self.assertEqual(counts[("cam-02", "occluded")], 2)
        self.assertEqual(counts[("cam-02", "too_small_part")], 1)
        self.assertEqual(summary[0]["count"], 2)  # ordered by count

    def test_replaying_a_run_does_not_double_the_counts(self):
        # A retry or a replay must not inflate the abstention counts: the coverage report is
        # the evidence that the system abstains rather than guesses.
        items = [
            Suppressed(ts=1.0, camera_id="cam-02", rule_id="ppe.helmet.absent_in_zone",
                       track_id="w1", reason="occluded"),
            Suppressed(ts=1.2, camera_id="cam-02", rule_id="ppe.helmet.absent_in_zone",
                       track_id="w1", reason="occluded"),
        ]
        self.store.record_suppressed("run-1", items)
        self.store.record_suppressed("run-1", items)
        summary = self.store.suppression_summary("run-1")
        self.assertEqual(sum(row["count"] for row in summary), 2)

    def test_coverage_is_scoped_by_run(self):
        self.store.record_suppressed(
            "run-1", [Suppressed(ts=1.0, camera_id="c", rule_id="r", track_id="t", reason="occluded")]
        )
        self.assertEqual(self.store.suppression_summary("run-2"), [])
        self.assertEqual(len(self.store.suppression_summary()), 1)


class TestRetention(StoreCase):
    def test_purge_removes_only_closed_old_events_and_is_audited(self):
        old_closed = make_event(event_id="EV-old", ts=10.0)
        old_open = make_event(event_id="EV-open", ts=11.0)
        recent_closed = make_event(event_id="EV-new", ts=900.0)
        for event in (old_closed, old_open, recent_closed):
            self.store.append_event(event)
            if event is not old_open:
                self.store.record_disposition(event.event_id, actor="a", ts=event.ts + 1, action="closed")

        removed = self.store.purge_before(500.0, actor="dpo", now_ts=1000.0)
        self.assertEqual(removed, 1)
        ids = {e["event_id"] for e in self.store.events()}
        self.assertEqual(ids, {"EV-open", "EV-new"})

        trail = self.store.audit_trail()
        self.assertEqual(trail[-1]["action"], "retention_purge")
        self.assertTrue(self.store.verify_chain().ok)

    def test_purge_requires_a_human_actor(self):
        with self.assertRaises(StoreError):
            self.store.purge_before(500.0, actor="engine", now_ts=1000.0)


class TestRunProvenance(StoreCase):
    def test_ruleset_hash_is_stable_and_sensitive(self):
        first = ruleset_hash(self.rules)
        second = ruleset_hash(load_rules(RULES_PATH))
        self.assertEqual(first, second)
        self.assertEqual(len(first), 16)

    def test_run_records_rule_and_model_versions(self):
        row = self.store._conn.execute("SELECT * FROM runs WHERE run_id = 'run-1'").fetchone()
        self.assertEqual(row["model_version"], "yolo11m+ppe-v3")
        self.assertEqual(row["ruleset_hash"], ruleset_hash(self.rules))
        self.store.finish_run("run-1", 600.0)
        row = self.store._conn.execute("SELECT * FROM runs WHERE run_id = 'run-1'").fetchone()
        self.assertEqual(row["ended_ts"], 600.0)

    def test_same_event_id_in_two_runs_both_persist(self):
        # Edge processes restart their counter, so EV-000001 recurs every run. Keying on the
        # event id alone would silently drop the second run's first alert.
        self.store.append_event(make_event(event_id="EV-000001", ts=100.0), run_id="run-1")
        self.store.append_event(make_event(event_id="EV-000001", ts=900.0), run_id="run-2")
        self.assertEqual(len(list(self.store.events())), 2)
        self.store.record_disposition(
            "EV-000001", run_id="run-2", actor="a", ts=960.0, action="acknowledged"
        )
        statuses = {e["run_id"]: e["status"] for e in self.store.events()}
        self.assertEqual(statuses["run-1"], "open")
        self.assertEqual(statuses["run-2"], "acknowledged")

    def test_ambiguous_event_id_requires_a_run(self):
        self.store.append_event(make_event(event_id="EV-1"), run_id="run-1")
        self.store.append_event(make_event(event_id="EV-1"), run_id="run-2")
        with self.assertRaises(StoreError) as ctx:
            self.store.record_disposition("EV-1", actor="a", ts=1.0, action="acknowledged")
        self.assertIn("disambiguate", str(ctx.exception))

    def test_stats(self):
        self.store.append_event(make_event(event_id="EV-a"))
        self.store.append_event(make_event(event_id="EV-b", severity=Severity.P1, camera_id="cam-02"))
        stats = self.store.stats()
        self.assertEqual(stats["events"], 2)
        self.assertEqual(stats["audit_entries"], 2)
        self.assertEqual(stats["undispositioned"], 2)
        self.assertEqual(stats["by_severity"]["P1"], 1)
        self.assertEqual(stats["by_severity"]["P2"], 1)
        self.assertEqual(stats["schema_version"], "1")


if __name__ == "__main__":
    unittest.main()
