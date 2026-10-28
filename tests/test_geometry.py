"""Tests for the calibration geometry.

The interesting tests are the dishonest ones: a solve that fits its own points perfectly and is
still wrong. Most calibration tooling reports exactly that number and calls it accuracy.
"""

from __future__ import annotations

import math
import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import geometry as geo  # noqa: E402


def synthetic(H, ground_points):
    """Project ground points into image space with a known homography."""
    inv = geo._invert_3x3(H)
    return [geo.apply_homography(inv, X, Y) for X, Y in ground_points]


# A plausible camera: ~8 px per metre, looking across a yard with mild perspective.
TRUE_H = [
    [0.0125, 0.0009, -1.4],
    [0.0004, 0.0208, -2.9],
    [0.0000012, 0.00009, 1.0],
]

GROUND = [(0.0, 0.0), (30.0, 0.0), (30.0, 20.0), (0.0, 20.0), (15.0, 10.0), (8.0, 16.0)]


class TestHomographySolve(unittest.TestCase):
    def test_recovers_a_known_homography_from_exact_points(self):
        image = synthetic(TRUE_H, GROUND[:4])
        H = geo.solve_homography(image, GROUND[:4])
        for (x, y), (X, Y) in zip(image, GROUND[:4]):
            px, py = geo.apply_homography(H, x, y)
            self.assertAlmostEqual(px, X, places=6)
            self.assertAlmostEqual(py, Y, places=6)

    def test_recovers_from_an_overdetermined_set(self):
        image = synthetic(TRUE_H, GROUND)
        H = geo.solve_homography(image, GROUND)
        for (x, y), (X, Y) in zip(image, GROUND):
            px, py = geo.apply_homography(H, x, y)
            self.assertAlmostEqual(px, X, delta=1e-5)
            self.assertAlmostEqual(py, Y, delta=1e-5)

    def test_round_trip_through_inverse(self):
        image = synthetic(TRUE_H, GROUND[:4])
        H = geo.solve_homography(image, GROUND[:4])
        inv = geo._invert_3x3(H)
        x, y = 640.0, 400.0
        X, Y = geo.apply_homography(H, x, y)
        bx, by = geo.apply_homography(inv, X, Y)
        self.assertAlmostEqual(bx, x, places=3)
        self.assertAlmostEqual(by, y, places=3)

    def test_too_few_points_rejected(self):
        with self.assertRaises(geo.DegenerateCalibration):
            geo.solve_homography([(0, 0), (1, 0), (0, 1)], [(0, 0), (1, 0), (0, 1)])

    def test_collinear_ground_points_rejected(self):
        pts = [(0.0, 0.0), (10.0, 0.0), (20.0, 0.0), (30.0, 0.0)]
        image = [(100 * i, 200) for i in range(4)]
        with self.assertRaises(geo.DegenerateCalibration):
            geo.solve_homography(image, pts)

    def test_coincident_points_rejected(self):
        pts = [(5.0, 5.0)] * 4
        with self.assertRaises(geo.DegenerateCalibration):
            geo.solve_homography([(1, 1), (2, 2), (3, 3), (4, 4)], pts)

    def test_unequal_list_lengths_rejected(self):
        with self.assertRaises(geo.DegenerateCalibration):
            geo.solve_homography([(0, 0), (1, 0), (0, 1), (1, 1)], [(0, 0), (1, 0)])

    def test_point_mapping_to_infinity_rejected(self):
        with self.assertRaises(geo.DegenerateCalibration):
            geo.apply_homography([[1, 0, 0], [0, 1, 0], [1, 0, 0]], 0.0, 0.0)


class TestErrorReporting(unittest.TestCase):
    def test_clean_survey_reports_near_zero_error(self):
        image = synthetic(TRUE_H, GROUND)
        report = geo.calibrate(image, GROUND)
        self.assertLess(report.loo_rms_m, 1e-4)
        self.assertEqual(report.verdict(), "excellent")
        self.assertTrue(report.rules_enabled())

    def test_noise_produces_error_of_the_right_magnitude(self):
        rng = random.Random(7)
        noisy = [(x + rng.gauss(0, 2.0), y + rng.gauss(0, 2.0)) for x, y in synthetic(TRUE_H, GROUND)]
        report = geo.calibrate(noisy, GROUND)
        # ~85 px/m at the near edge, so 2 px of survey noise is ~2.5 cm locally -- but the
        # held-out points are the far corners, where the estimate is extrapolated. That
        # amplification is why the literature reports 0.3-0.9 m of monocular ground error
        # rather than centimetres, and why the edge rule abstains inside its error band.
        self.assertGreater(report.loo_rms_m, 0.02)
        self.assertLess(report.loo_rms_m, 0.6)

    def test_held_out_error_exceeds_fit_error(self):
        # This is the whole point: a solve always fits its own points better than new ones.
        rng = random.Random(11)
        noisy = [(x + rng.gauss(0, 3.0), y + rng.gauss(0, 3.0)) for x, y in synthetic(TRUE_H, GROUND)]
        report = geo.calibrate(noisy, GROUND)
        self.assertLess(report.fit_rms_m, report.loo_rms_m)

    def test_one_bad_point_is_flagged_as_an_outlier(self):
        image = list(synthetic(TRUE_H, GROUND))
        image[2] = (image[2][0] + 40.0, image[2][1] - 30.0)  # installer fat-fingers a point
        report = geo.calibrate(image, GROUND)
        self.assertEqual(report.outlier_index, 2)
        self.assertTrue(any("mis-measured" in w for w in report.warnings))

    def test_four_point_survey_reports_a_flagged_lower_bound(self):
        image = synthetic(TRUE_H, GROUND[:4])
        report = geo.calibrate(image, GROUND[:4])
        self.assertFalse(report.held_out)
        self.assertTrue(report.error_is_lower_bound)
        self.assertLess(report.loo_rms_m, 1e-6)

    def test_five_points_gives_a_real_held_out_estimate(self):
        image = synthetic(TRUE_H, GROUND[:5])
        report = geo.calibrate(image, GROUND[:5])
        self.assertTrue(report.held_out)

    def test_sigma_is_the_held_out_number_not_the_fit(self):
        rng = random.Random(3)
        noisy = [(x + rng.gauss(0, 2.5), y + rng.gauss(0, 2.5)) for x, y in synthetic(TRUE_H, GROUND)]
        report = geo.calibrate(noisy, GROUND)
        self.assertAlmostEqual(report.sigma_m, report.loo_rms_m)

    def test_small_baseline_is_warned_about(self):
        tight = [(0.0, 0.0), (3.0, 0.0), (3.0, 3.0), (0.0, 3.0)]
        image = synthetic(TRUE_H, tight)
        report = geo.calibrate(image, tight)
        self.assertTrue(any("span" in w for w in report.warnings))

    def test_four_point_survey_warns_about_no_redundancy(self):
        image = synthetic(TRUE_H, GROUND[:4])
        report = geo.calibrate(image, GROUND[:4])
        self.assertTrue(any("minimum" in w for w in report.warnings))

    def test_verdict_bands_match_the_rule_requirement(self):
        report = geo.CalibrationReport(
            homography=TRUE_H, points=[], fit_rms_m=0.0, loo_rms_m=0.8, loo_max_m=0.9,
            worst_index=None,
        )
        self.assertEqual(report.verdict(), "observation-only")
        self.assertFalse(report.rules_enabled(0.5))
        self.assertEqual(report.verdict(0.9), "usable")

    def test_exactly_at_the_threshold_is_still_enabled(self):
        report = geo.CalibrationReport(
            homography=TRUE_H, points=[], fit_rms_m=0.0, loo_rms_m=0.5, loo_max_m=0.5,
            worst_index=None,
        )
        self.assertTrue(report.rules_enabled(0.5))

    def test_uncalibrated_verdict(self):
        report = geo.CalibrationReport(
            homography=TRUE_H, points=[], fit_rms_m=0.0, loo_rms_m=4.0, loo_max_m=9.0,
            worst_index=None,
        )
        self.assertEqual(report.verdict(), "not calibrated")


class TestGroundDistances(unittest.TestCase):
    def test_point_segment_distance_perpendicular(self):
        self.assertAlmostEqual(geo.point_segment_distance((5, 3), (0, 0), (10, 0)), 3.0)

    def test_point_segment_distance_past_the_end(self):
        self.assertAlmostEqual(geo.point_segment_distance((13, 4), (0, 0), (10, 0)), 5.0)

    def test_point_segment_distance_degenerate_segment(self):
        self.assertAlmostEqual(geo.point_segment_distance((3, 4), (0, 0), (0, 0)), 5.0)

    def test_polyline_distance_uses_the_nearest_segment(self):
        line = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)]
        self.assertAlmostEqual(geo.polyline_distance((11.0, 5.0), line), 1.0)

    def test_closed_polyline_includes_the_closing_edge(self):
        square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
        # The closing edge is what makes this 1.0 m rather than 5.1 m to the nearest corner.
        self.assertAlmostEqual(geo.polyline_distance((-1.0, 5.0), square, closed=True), 1.0)
        self.assertAlmostEqual(
            geo.polyline_distance((-1.0, 5.0), square), math.hypot(1.0, 5.0), places=6
        )

    def test_empty_polyline_is_infinite(self):
        self.assertEqual(geo.polyline_distance((0.0, 0.0), []), float("inf"))

    def test_point_in_polygon_interior_and_exterior(self):
        square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
        self.assertTrue(geo.point_in_polygon((5.0, 5.0), square))
        self.assertFalse(geo.point_in_polygon((15.0, 5.0), square))

    def test_point_on_the_edge_counts_as_inside(self):
        square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
        self.assertTrue(geo.point_in_polygon((0.0, 5.0), square))

    def test_point_in_polygon_handles_concave_shapes(self):
        # An L-shaped excavation: the notch must read as outside.
        l_shape = [(0, 0), (10, 0), (10, 4), (4, 4), (4, 10), (0, 10)]
        self.assertTrue(geo.point_in_polygon((2, 8), l_shape))
        self.assertFalse(geo.point_in_polygon((8, 8), l_shape))

    def test_point_in_polygon_rejects_degenerate_polygons(self):
        self.assertFalse(geo.point_in_polygon((0, 0), [(0, 0), (1, 1)]))


class TestFormatting(unittest.TestCase):
    def test_format_homography_emits_yaml_rows(self):
        text = geo.format_homography(TRUE_H)
        self.assertIn("homography:", text)
        self.assertEqual(text.count("- ["), 3)


if __name__ == "__main__":
    unittest.main()
