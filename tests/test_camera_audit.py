"""Tests for the camera capability audit.

The audit's job is to say uncomfortable things before a contract is signed: that most existing
cameras cannot resolve a helmet at the distance they are installed at. These tests pin the
arithmetic so the tool cannot quietly become optimistic.
"""

from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import camera_audit as audit  # noqa: E402
from engine.compliance import ENVELOPES  # noqa: E402


def row(**overrides) -> dict[str, str]:
    base = {
        "camera_id": "cam-x",
        "name": "test",
        "resolution": "1920x1080",
        "fps": "15",
        "mounting_height_m": "4.0",
        "hfov_deg": "60",
        "distance_to_zone_m": "20",
        "sigma_m": "",
        "homography": "no",
        "notes": "",
    }
    base.update(overrides)
    return base


class TestProjection(unittest.TestCase):
    def test_pixels_per_metre_matches_pinhole_geometry(self):
        # 1920 px spanning 2*20*tan(30 deg) = 23.09 m
        px_per_m = audit.pixels_per_metre_at(20.0, 60.0, 1920)
        self.assertAlmostEqual(px_per_m, 1920 / (2 * 20 * 0.5773502691896257), places=4)

    def test_scale_is_inverse_in_distance(self):
        near = audit.pixels_per_metre_at(10.0, 60.0, 1920)
        far = audit.pixels_per_metre_at(20.0, 60.0, 1920)
        self.assertAlmostEqual(near / far, 2.0, places=6)

    def test_person_height_at_twenty_metres_1080p(self):
        geometry = audit.project(1920, 1080, 60.0, 20.0)
        self.assertAlmostEqual(geometry["person_px"], 145.6, delta=1.0)
        self.assertAlmostEqual(geometry["head_px"], 19.4, delta=0.5)

    def test_4k_does_not_double_range_as_much_as_people_assume(self):
        # Doubling linear resolution doubles px/m; range only doubles for the same px budget,
        # which is why a 4K camera at 40 m still cannot clear the helmet region gate.
        hd = audit.project(1920, 1080, 55.0, 40.0)["person_px"]
        uhd = audit.project(3840, 2160, 55.0, 40.0)["person_px"]
        self.assertAlmostEqual(uhd / hd, 2.0, delta=0.01)
        self.assertLess(uhd / 7.5, ENVELOPES["helmet"].min_part_px)

    def test_standoff_table_in_the_workbook_matches_the_tool(self):
        # docs/09 section 3 quotes these figures; if the envelopes move, the doc is wrong.
        need = audit._required_person_px("helmet")
        self.assertAlmostEqual(audit._required_distance(1920, 60, need), 16.2, delta=0.3)
        self.assertAlmostEqual(audit._required_distance(1920, 48, need), 21.0, delta=0.3)
        self.assertAlmostEqual(audit._required_distance(3840, 48, need), 41.9, delta=0.5)
        self.assertAlmostEqual(audit._required_distance(1280, 70, need), 8.9, delta=0.2)

    def test_zero_distance_rejected(self):
        with self.assertRaises(ValueError):
            audit.pixels_per_metre_at(0.0, 60.0, 1920)


class TestAttributeVerdicts(unittest.TestCase):
    def test_helmet_not_vest_is_the_resolution_bottleneck(self):
        # Counter-intuitive but consequential: a torso is ~30% of body height and needs 40 px,
        # so a 133 px person supports a vest verdict; the head is ~13% of body height and needs
        # 24 px, so a helmet verdict needs a 180 px person. The helmet rule therefore sets the
        # standoff for the whole system, and an 1080p camera at >25 m usually fails it.
        self.assertGreater(audit._required_person_px("helmet"), audit._required_person_px("vest"))
        self.assertAlmostEqual(audit._required_person_px("vest"), 40 / 0.30, delta=0.5)

    def test_helmet_required_person_px_is_region_bound(self):
        # 24 px head at 1/7.5 of body height implies a 180 px person, not the 60 px person gate.
        self.assertAlmostEqual(audit._required_person_px("helmet"), 180.0, delta=0.5)

    def test_region_gate_can_fail_while_person_gate_passes(self):
        # 26 m, 720p, 70 deg: person passes the 60 px gate, head does not pass 24 px.
        geometry = audit.project(1280, 720, 70.0, 26.0)
        verdict = audit.attribute_verdict("helmet", geometry)
        self.assertGreaterEqual(geometry["person_px"], ENVELOPES["helmet"].min_person_px)
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["reason"], "region too small")


class TestGrades(unittest.TestCase):
    def test_close_calibrated_camera_is_grade_a(self):
        report = audit.audit_row(
            row(camera_id="a", resolution="2560x1440", distance_to_zone_m="12",
                hfov_deg="48", sigma_m="0.3", homography="yes")
        )
        self.assertEqual(report["grade"], "A")
        self.assertTrue(report["metric_rules"])

    def test_good_optics_without_homography_is_grade_b(self):
        report = audit.audit_row(
            row(camera_id="b", resolution="2560x1440", distance_to_zone_m="12", hfov_deg="48")
        )
        self.assertEqual(report["grade"], "B")
        self.assertFalse(report["metric_rules"])
        self.assertIn("no homography", report["metric_reason"])

    def test_calibration_error_above_rule_requirement_blocks_metric_rules(self):
        report = audit.audit_row(
            row(camera_id="c", resolution="2560x1440", distance_to_zone_m="12",
                hfov_deg="48", sigma_m="0.6", homography="yes")
        )
        self.assertFalse(report["metric_rules"])
        self.assertIn("0.6", report["metric_reason"])
        self.assertTrue(any("calibration_too_coarse" in a for a in report["actions"]))

    def test_homography_without_error_is_refused(self):
        report = audit.audit_row(
            row(camera_id="d", resolution="2560x1440", distance_to_zone_m="12",
                hfov_deg="48", homography="yes")
        )
        self.assertFalse(report["metric_rules"])
        self.assertIn("without a measured error", report["metric_reason"])

    def test_distant_low_res_camera_is_dropped_not_tuned(self):
        report = audit.audit_row(
            row(camera_id="e", resolution="1280x720", distance_to_zone_m="40", hfov_deg="70")
        )
        self.assertEqual(report["grade"], "D")
        self.assertTrue(any("standoff" in a for a in report["actions"]))

    def test_missing_resolution_raises(self):
        with self.assertRaises(ValueError):
            audit.audit_row(row(resolution="1080p"))

    def test_missing_camera_id_raises(self):
        with self.assertRaises(ValueError):
            audit.audit_row(row(camera_id=""))


class TestSiteSummary(unittest.TestCase):
    def test_summary_counts_and_recommendation(self):
        report = audit.audit_rows(
            [
                row(camera_id="a", resolution="2560x1440", distance_to_zone_m="12",
                    hfov_deg="48", sigma_m="0.3", homography="yes"),
                row(camera_id="b", resolution="1280x720", distance_to_zone_m="40", hfov_deg="70"),
            ]
        )
        summary = report["site_summary"]
        self.assertEqual(summary["cameras"], 2)
        self.assertEqual(summary["by_grade"]["A"], 1)
        self.assertEqual(summary["by_grade"]["D"], 1)
        self.assertEqual(summary["metric_capable"], 1)
        self.assertIn("dropped", summary["recommendation"])

    def test_all_bad_cameras_produces_greenfield_recommendation(self):
        report = audit.audit_rows(
            [row(camera_id="a", resolution="1280x720", distance_to_zone_m="45", hfov_deg="70")]
        )
        self.assertEqual(report["site_summary"]["ppe_capable"], 0)
        self.assertIn("greenfield", report["site_summary"]["recommendation"])

    def test_shipped_template_parses_and_is_mixed(self):
        path = os.path.join(ROOT, "config", "cameras", "survey-template.csv")
        report = audit.audit_rows(audit.load_csv(path))
        grades = {c["camera_id"]: c["grade"] for c in report["cameras"]}
        self.assertGreaterEqual(len(grades), 4)
        self.assertIn("A", grades.values())
        self.assertIn("D", grades.values())


if __name__ == "__main__":
    unittest.main()
