"""Tests for the calibration CLI and its hand-off to the site configuration.

The contract being tested is: whatever the tool prints is what the runtime loads, and the error
that reaches the rule engine is the one an installer was shown.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import calibrate as cli  # noqa: E402
from engine.geometry import DegenerateCalibration  # noqa: E402
from engine.site import SiteConfigError, load_site  # noqa: E402

SURVEY = os.path.join(ROOT, "config", "cameras", "calibration-example.csv")
SITE = os.path.join(ROOT, "config", "site", "example-site.yaml")


def run(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(list(args))
    return code, out.getvalue(), err.getvalue()


def write_temp(text: str) -> str:
    handle = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8")
    handle.write(text)
    handle.close()
    return handle.name


class TestSurveyLoading(unittest.TestCase):
    def test_shipped_template_parses(self):
        labels, image, ground = cli.load_survey(SURVEY)
        self.assertEqual(len(labels), len(image))
        self.assertGreaterEqual(len(labels), 6)

    def test_missing_column_is_rejected(self):
        path = write_temp("label,image_x,image_y\np1,1,2\n")
        with self.assertRaises(ValueError) as ctx:
            cli.load_survey(path)
        self.assertIn("ground_x", str(ctx.exception))

    def test_non_numeric_coordinate_is_rejected(self):
        path = write_temp("label,image_x,image_y,ground_x,ground_y\np1,1,2,three,4\n")
        with self.assertRaises(ValueError) as ctx:
            cli.load_survey(path)
        self.assertIn("non-numeric", str(ctx.exception))

    def test_empty_survey_is_rejected(self):
        path = write_temp("label,image_x,image_y,ground_x,ground_y\n")
        with self.assertRaises(ValueError):
            cli.load_survey(path)


class TestCommandLine(unittest.TestCase):
    def test_template_is_valid_input(self):
        code, out, _ = run("--template")
        self.assertEqual(code, 0)
        path = write_temp(out)
        labels, image, _ = cli.load_survey(path)
        self.assertEqual(len(labels), len(image))

    def test_shipped_survey_enables_metric_rules(self):
        code, out, _ = run(SURVEY)
        self.assertEqual(code, 0)
        self.assertIn("METRIC RULES: enabled", out)
        self.assertIn("held out", out)
        # The in-sample number must be visibly lower than the reported error.
        self.assertIn("always optimistic", out)

    def test_worst_corner_above_requirement_is_called_out(self):
        code, out, _ = run(SURVEY)
        self.assertEqual(code, 0)
        self.assertIn("worst control point", out)
        self.assertIn("not uniform across the frame", out)

    def test_degenerate_survey_exits_with_input_error(self):
        path = write_temp(
            "label,image_x,image_y,ground_x,ground_y\n"
            "p1,0,0,0,0\np2,100,0,10,0\np3,200,0,20,0\np4,300,0,30,0\n"
        )
        code, _, err = run(path)
        self.assertEqual(code, 2)
        self.assertIn("collinear", err)

    def test_four_point_survey_reports_a_lower_bound(self):
        path = write_temp(
            "label,image_x,image_y,ground_x,ground_y\n"
            "p1,104.0,139.2,0.0,0.0\n"
            "p2,2528.0,90.4,30.0,0.0\n"
            "p3,2686.9,1153.1,30.0,20.0\n"
            "p4,23.0,1203.1,0.0,20.0\n"
        )
        code, out, _ = run(path)
        self.assertEqual(code, 0)
        self.assertIn("lower bound", out)
        self.assertIn("leaves nothing to hold out", out)

    def test_json_contract(self):
        code, out, _ = run(SURVEY, "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        for key in ("sigma_m", "fit_rms_m", "held_out", "verdict", "metric_rules_enabled", "homography"):
            self.assertIn(key, payload)
        self.assertTrue(payload["held_out"])
        self.assertTrue(payload["metric_rules_enabled"])
        self.assertGreater(payload["sigma_m"], payload["fit_rms_m"])
        self.assertEqual(len(payload["homography"]), 3)

    def test_yaml_fragment_round_trips_through_the_site_loader(self):
        code, out, _ = run(SURVEY, "--yaml", "--camera", "cam-99")
        self.assertEqual(code, 0)
        document = (
            "site:\n  id: site-test\ncameras:\n"
            + "\n".join(out.splitlines()[1:])          # drop the leading 'cameras:' line
            + "\nzones:\n  - id: z1\n    classes: [head_protection_required]\n    cameras: [cam-99]\n"
        )
        path = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8")
        path.write(document)
        path.close()

        site = load_site(path.name)
        cam = site.camera("cam-99")
        self.assertIsNotNone(cam)
        self.assertTrue(cam.calibration.has_homography)
        self.assertAlmostEqual(cam.calibration.sigma_m, 0.21, delta=0.05)
        # The matrix must actually map the survey's image points onto its ground points.
        X, Y = cam.calibration.image_to_ground(1336.9, 619.5)
        self.assertAlmostEqual(X, 15.0, delta=0.1)
        self.assertAlmostEqual(Y, 10.0, delta=0.1)


class TestSiteIntegration(unittest.TestCase):
    def test_shipped_site_carries_the_calibrated_matrix(self):
        site = load_site(SITE)
        cam = site.camera("cam-01")
        self.assertIsNotNone(cam.calibration.homography)
        self.assertLessEqual(cam.calibration.sigma_m, cli.EDGE_RULE_MAX_SIGMA_M)
        X, Y = cam.calibration.image_to_ground(104.0, 139.2)
        self.assertAlmostEqual(X, 0.0, delta=0.1)
        self.assertAlmostEqual(Y, 0.0, delta=0.1)

    def test_uncalibrated_camera_refuses_to_map_points(self):
        site = load_site(SITE)
        cam = site.camera("cam-03")
        with self.assertRaises(ValueError):
            cam.calibration.image_to_ground(640.0, 360.0)

    def test_malformed_homography_is_rejected_at_load(self):
        document = (
            "site:\n  id: s\ncameras:\n  - id: c1\n    calibration:\n"
            "      has_homography: true\n      sigma_m: 0.3\n"
            "      homography:\n        - [1, 2]\n        - [3, 4]\n"
            "zones:\n  - id: z\n    classes: [head_protection_required]\n    cameras: [c1]\n"
        )
        path = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8")
        path.write(document)
        path.close()
        with self.assertRaises(SiteConfigError) as ctx:
            load_site(path.name)
        self.assertIn("3 rows of 3 numbers", str(ctx.exception))

    def test_homography_without_sigma_is_still_rejected(self):
        document = (
            "site:\n  id: s\ncameras:\n  - id: c1\n    calibration:\n"
            "      has_homography: true\n"
            "zones:\n  - id: z\n    classes: [head_protection_required]\n    cameras: [c1]\n"
        )
        path = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8")
        path.write(document)
        path.close()
        with self.assertRaises(SiteConfigError):
            load_site(path.name)


if __name__ == "__main__":
    unittest.main()
