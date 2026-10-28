"""Tests for the measurement layer.

The metrics exist to stop the project from quoting a precision number it cannot defend, so the
tests are mostly about the caveats being structural rather than decorative.
"""

from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import metrics  # noqa: E402
from engine.model import DismissReason  # noqa: E402


def event(**overrides):
    base = {
        "event_id": "EV-1",
        "rule_id": "ppe.helmet.absent_in_zone",
        "camera_id": "cam-01",
        "severity": "P2",
        "status": "open",
        "escalated": False,
        "dismiss_reason": None,
        "ts": 100.0,
    }
    base.update(overrides)
    return base


class TestWilson(unittest.TestCase):
    def test_interval_brackets_the_point_estimate(self):
        lo, hi = metrics.wilson_interval(35, 40)
        self.assertLess(lo, 0.875)
        self.assertGreater(hi, 0.875)

    def test_small_samples_give_wide_intervals(self):
        lo_small, hi_small = metrics.wilson_interval(3, 3)
        lo_big, hi_big = metrics.wilson_interval(300, 300)
        self.assertGreater(hi_small - lo_small, hi_big - lo_big)
        self.assertGreater(lo_big, lo_small)

    def test_never_exceeds_the_unit_interval(self):
        for successes, total in ((1, 1), (0, 1), (10, 10), (0, 10), (5, 7)):
            lo, hi = metrics.wilson_interval(successes, total)
            self.assertGreaterEqual(lo, 0.0)
            self.assertLessEqual(hi, 1.0)

    def test_empty_sample_is_uninformative_not_certain(self):
        self.assertEqual(metrics.wilson_interval(0, 0), (0.0, 1.0))

    def test_all_failures_upper_bound_is_below_one(self):
        lo, hi = metrics.wilson_interval(0, 5)
        self.assertEqual(lo, 0.0)
        self.assertLess(hi, 0.6)


class TestClassification(unittest.TestCase):
    def test_actioned_or_closed_is_a_true_positive(self):
        self.assertEqual(metrics.classify(event(status="actioned")), metrics.Disposition.TRUE_POSITIVE)
        self.assertEqual(metrics.classify(event(status="closed")), metrics.Disposition.TRUE_POSITIVE)

    def test_each_false_positive_reason_counts_as_one(self):
        for reason in metrics.FALSE_POSITIVE_REASONS:
            self.assertEqual(
                metrics.classify(event(status="dismissed", dismiss_reason=reason)),
                metrics.Disposition.FALSE_POSITIVE,
                reason,
            )

    def test_legitimate_exception_is_correct_but_not_actionable(self):
        self.assertEqual(
            metrics.classify(
                event(status="dismissed", dismiss_reason=DismissReason.LEGITIMATE_EXCEPTION.value)
            ),
            metrics.Disposition.EXCEPTION,
        )

    def test_duplicate_is_its_own_category(self):
        self.assertEqual(
            metrics.classify(event(status="dismissed", dismiss_reason=DismissReason.DUPLICATE.value)),
            metrics.Disposition.DUPLICATE,
        )

    def test_dismissed_without_a_usable_reason_is_other(self):
        self.assertEqual(
            metrics.classify(event(status="dismissed", dismiss_reason=None)), metrics.Disposition.OTHER
        )

    def test_unacknowledged_states_are_unresolved(self):
        for status in ("open", "acknowledged", "escalated"):
            self.assertEqual(metrics.classify(event(status=status)), metrics.Disposition.UNRESOLVED)


class TestPrecision(unittest.TestCase):
    def test_precision_ignores_unresolved_alerts(self):
        summary = metrics.summarise(
            [
                event(event_id="a", status="actioned"),
                event(event_id="b", status="closed"),
                event(event_id="c", status="dismissed", dismiss_reason="false_positive_model"),
                event(event_id="d", status="open"),
                event(event_id="e", status="escalated"),
            ]
        )
        self.assertEqual(summary.total, 5)
        self.assertEqual(summary.decided, 3)
        self.assertAlmostEqual(summary.precision, 2 / 3, places=6)
        self.assertEqual(summary.count(metrics.Disposition.UNRESOLVED), 2)

    def test_no_decisions_gives_no_precision_rather_than_zero(self):
        summary = metrics.summarise([event(status="open"), event(status="escalated")])
        self.assertIsNone(summary.precision)
        self.assertIsNone(summary.precision_interval)
        self.assertIsNone(summary.actionable_rate)

    def test_exceptions_raise_precision_but_not_actionability(self):
        summary = metrics.summarise(
            [
                event(event_id="a", status="dismissed", dismiss_reason="legitimate_exception"),
                event(event_id="b", status="dismissed", dismiss_reason="false_positive_model"),
            ]
        )
        self.assertAlmostEqual(summary.precision, 0.5, places=6)
        self.assertEqual(summary.actionable_rate, 0.0)

    def test_duplicates_do_not_count_against_precision(self):
        summary = metrics.summarise(
            [
                event(event_id="a", status="closed"),
                event(event_id="b", status="dismissed", dismiss_reason="duplicate"),
            ]
        )
        self.assertEqual(summary.precision, 1.0)
        self.assertEqual(summary.decided, 2)

    def test_dict_export_carries_the_interval(self):
        events = [event(event_id=f"t{i}", status="closed") for i in range(7)]
        events += [
            event(event_id=f"f{i}", status="dismissed", dismiss_reason="false_positive_model")
            for i in range(3)
        ]
        payload = metrics.summarise(events).as_dict()
        lo, hi = payload["precision_ci"]
        self.assertAlmostEqual(payload["precision"], 0.7)
        self.assertLess(lo, 0.7)
        self.assertGreater(hi, 0.7)
        self.assertLess(hi, 1.0)

    def test_a_perfect_sample_still_has_an_open_upper_bound(self):
        # 3 of 3 is consistent with anything up to certainty; a point estimate without that
        # interval is how pilots end up claiming 100%.
        payload = metrics.summarise([event(event_id=str(i), status="closed") for i in range(3)]).as_dict()
        self.assertLess(payload["precision_ci"][0], 0.8)
        self.assertEqual(payload["precision_ci"][1], 1.0)

    def test_caveat_text_names_the_direction_of_bias(self):
        self.assertIn("biased", metrics.PRECISION_PROXY_CAVEAT)
        self.assertIn("recall", metrics.PRECISION_PROXY_CAVEAT)


class TestGrouping(unittest.TestCase):
    def test_by_rule_and_camera(self):
        events = [
            event(event_id="a", rule_id="r1", camera_id="cam-01", status="closed"),
            event(event_id="b", rule_id="r1", camera_id="cam-02", status="dismissed",
                  dismiss_reason="false_positive_occlusion"),
            event(event_id="c", rule_id="r2", camera_id="cam-02", status="closed"),
        ]
        rules = metrics.by_rule(events)
        self.assertEqual(rules["r1"].total, 2)
        self.assertAlmostEqual(rules["r1"].precision, 0.5)
        self.assertEqual(rules["r2"].precision, 1.0)

        cameras = metrics.by_camera(events)
        self.assertEqual(cameras["cam-02"].total, 2)
        self.assertEqual(cameras["cam-01"].precision, 1.0)


class TestResponseStats(unittest.TestCase):
    def test_time_to_acknowledge_uses_the_first_human_entry(self):
        events = [event(event_id="EV-1", ts=100.0)]
        audit = [
            {"event_id": "EV-1", "action": "created", "actor": "engine", "ts": 100.0},
            {"event_id": "EV-1", "action": "acknowledged", "actor": "j.smit", "ts": 130.0},
            {"event_id": "EV-1", "action": "acknowledged", "actor": "j.smit", "ts": 500.0},
        ]
        stats = metrics.response_stats(events, audit, sla_s=60.0)
        self.assertEqual(stats.acknowledged, 1)
        self.assertAlmostEqual(stats.times_s[0], 30.0)
        self.assertEqual(stats.within_sla, 1)

    def test_engine_acknowledgements_do_not_count(self):
        events = [event(event_id="EV-1")]
        audit = [{"event_id": "EV-1", "action": "acknowledged", "actor": "engine", "ts": 110.0}]
        stats = metrics.response_stats(events, audit)
        self.assertEqual(stats.acknowledged, 0)
        self.assertEqual(stats.never_acknowledged, 1)

    def test_breach_of_sla_is_counted(self):
        events = [event(event_id="EV-1", ts=0.0)]
        audit = [{"event_id": "EV-1", "action": "acknowledged", "actor": "a", "ts": 900.0}]
        stats = metrics.response_stats(events, audit, sla_s=300.0)
        self.assertEqual(stats.within_sla, 0)
        self.assertAlmostEqual(stats.within_sla_rate, 0.0)

    def test_median_and_p90(self):
        events = [event(event_id=f"E{i}", ts=0.0) for i in range(5)]
        audit = [
            {"event_id": f"E{i}", "action": "acknowledged", "actor": "a", "ts": ts}
            for i, ts in enumerate([10.0, 20.0, 30.0, 40.0, 500.0])
        ]
        stats = metrics.response_stats(events, audit)
        self.assertAlmostEqual(stats.median_s, 30.0)
        self.assertGreaterEqual(stats.p90_s, 40.0)

    def test_escalations_counted_even_when_resolved(self):
        events = [event(event_id="EV-1", escalated=True, status="acknowledged")]
        audit = [{"event_id": "EV-1", "action": "acknowledged", "actor": "a", "ts": 400.0}]
        stats = metrics.response_stats(events, audit)
        self.assertEqual(stats.escalated, 1)
        self.assertEqual(stats.acknowledged, 1)

    def test_empty_input_is_reported_as_absent_not_zero(self):
        stats = metrics.response_stats([], [])
        payload = stats.as_dict()
        self.assertIsNone(payload["median_ack_s"])
        self.assertIsNone(payload["within_sla_rate"])


class TestCoverage(unittest.TestCase):
    def test_rows_sorted_worst_first(self):
        rows = metrics.coverage_rows(
            [
                {"camera_id": "cam-01", "classifiable": 950, "total": 1000},
                {"camera_id": "cam-02", "classifiable": 290, "total": 1000},
            ]
        )
        self.assertEqual(rows[0].camera_id, "cam-02")
        self.assertFalse(rows[0].is_adequate)
        self.assertTrue(rows[1].is_adequate)

    def test_missing_totals_do_not_divide_by_zero(self):
        row = metrics.coverage_rows([{"camera_id": "c", "classifiable": 0, "total": 0}])[0]
        self.assertIsNone(row.coverage)
        self.assertFalse(row.is_adequate)


class TestAlertLoad(unittest.TestCase):
    def test_per_hour_and_severity_split(self):
        load = metrics.alert_load(
            [event(severity="P1"), event(severity="P2"), event(severity="P2")], hours=2.0
        )
        self.assertAlmostEqual(load.per_hour, 1.5)
        self.assertEqual(load.by_severity["P2"], 2)
        self.assertEqual(load.as_dict()["per_hour"], 1.5)

    def test_zero_hours_does_not_explode(self):
        load = metrics.alert_load([event()], hours=0.0)
        self.assertNotEqual(load.per_hour, load.per_hour)  # nan


if __name__ == "__main__":
    unittest.main()
