"""Tests for the perception -> reasoning contract.

Half of these are the mistakes real integrators make: normalised boxes, percentage confidences,
millimetre distances, zone ids that do not exist, timestamps that go backwards. Each one silently
corrupts the product if it gets through, so each one is rejected with a message that names the
field and the record.
"""

from __future__ import annotations

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine.engine import Engine  # noqa: E402
from engine.observations import (  # noqa: E402
    SCHEMA_ID,
    ObservationError,
    StreamHeader,
    StreamReader,
    frame_from_record,
    header_record,
    parse_header,
    record_from_frame,
    validate_record,
    write_stream,
)
from engine.rules import load_rules  # noqa: E402
from engine.runner import run_frames  # noqa: E402
from engine.scenarios import quiet_site, riverside_morning  # noqa: E402
from engine.site import load_site  # noqa: E402

RULES_PATH = os.path.join(ROOT, "config", "rules", "mvp.yaml")
SITE_PATH = os.path.join(ROOT, "config", "site", "example-site.yaml")
ZONES = {"z-l3-north-edge", "z-l2-laydown", "z-crane-swing", "z-gate2-interface"}


def header(**overrides) -> dict:
    base = {
        "type": "header",
        "schema": SCHEMA_ID,
        "site_id": "site-riverside-phase2",
        "model_version": "yolo11m+ppe-v3",
        "cameras": {"cam-01": {"sigma_m": 0.21}},
    }
    base.update(overrides)
    return base


def frame(**overrides) -> dict:
    base = {
        "type": "frame",
        "camera_id": "cam-01",
        "ts": 100.0,
        "calibration_sigma_m": 0.21,
        "tracks": [
            {
                "track_id": "w1",
                "bbox": [400.0, 500.0, 470.0, 700.0],
                "occur": 0.05,
                "zones": ["z-l3-north-edge"],
                "attributes": {
                    "helmet": {"state": "non_compliant", "confidence": 0.91, "part_px": 26.0}
                },
            }
        ],
    }
    base.update(overrides)
    return base


def issues_of(record: dict, **kwargs) -> list[str]:
    """Errors as "path: message", the same shape the exception uses."""
    return [
        f"{i.path}: {i.message}"
        for i in validate_record(record, 7, **kwargs)
        if i.severity == "error"
    ]


class TestHeader(unittest.TestCase):
    def test_valid_header_parses(self):
        parsed = parse_header(header())
        self.assertEqual(parsed.major, 1)
        self.assertEqual(parsed.model_version, "yolo11m+ppe-v3")
        self.assertAlmostEqual(parsed.calibration_sigma("cam-01"), 0.21)

    def test_missing_schema_rejected(self):
        bad = header()
        del bad["schema"]
        with self.assertRaises(ObservationError):
            parse_header(bad)

    def test_wrong_major_version_rejected_with_the_supported_one(self):
        with self.assertRaises(ObservationError) as ctx:
            parse_header(header(schema="obsidian.observations/2"))
        self.assertIn("major version 1", str(ctx.exception))

    def test_header_without_a_model_version_is_rejected(self):
        # An event that cannot name the model that produced it cannot be defended later.
        with self.assertRaises(ObservationError) as ctx:
            parse_header(header(model_version=""))
        self.assertIn("model version", str(ctx.exception))

    def test_calibration_lookup_is_per_camera(self):
        parsed = parse_header(header(cameras={"cam-01": {"sigma_m": 0.21}, "cam-03": {}}))
        self.assertAlmostEqual(parsed.calibration_sigma("cam-01"), 0.21)
        self.assertIsNone(parsed.calibration_sigma("cam-03"))
        self.assertIsNone(parsed.calibration_sigma("cam-99"))


class TestUnitGuards(unittest.TestCase):
    def test_normalised_bbox_is_rejected_with_the_fix(self):
        record = frame(tracks=[{"track_id": "w1", "bbox": [0.4, 0.5, 0.47, 0.7]}])
        messages = issues_of(record)
        self.assertTrue(any("normalised" in m for m in messages))

    def test_percentage_confidence_is_rejected(self):
        record = frame(
            tracks=[
                {
                    "track_id": "w1",
                    "bbox": [400, 500, 470, 700],
                    "attributes": {"helmet": {"state": "compliant", "confidence": 93}},
                }
            ]
        )
        self.assertTrue(any("percentages" in m for m in issues_of(record)))

    def test_millimetre_distance_is_rejected(self):
        record = frame(tracks=[{"track_id": "w1", "bbox": [400, 500, 470, 700], "edge_distance_m": 1200}])
        self.assertTrue(any("millimetres" in m for m in issues_of(record)))

    def test_implausible_person_height_is_rejected(self):
        record = frame(tracks=[{"track_id": "w1", "bbox": [0, 0, 900, 40000]}])
        self.assertTrue(any("coordinate space" in m for m in issues_of(record)))

    def test_degenerate_box_is_rejected(self):
        record = frame(tracks=[{"track_id": "w1", "bbox": [400, 500, 400, 700]}])
        self.assertTrue(any("degenerate" in m for m in issues_of(record)))

    def test_wrong_bbox_arity_is_rejected(self):
        record = frame(tracks=[{"track_id": "w1", "bbox": [400, 500, 470]}])
        self.assertTrue(any("x1, y1, x2, y2" in m for m in issues_of(record)))

    def test_occlusion_outside_zero_to_one_is_rejected(self):
        record = frame(tracks=[{"track_id": "w1", "bbox": [400, 500, 470, 700], "occlusion": 55}])
        self.assertTrue(any("0..1" in m for m in issues_of(record)))


class TestAttributeContract(unittest.TestCase):
    def test_unknown_attribute_is_rejected_with_the_known_list(self):
        record = frame(
            tracks=[
                {
                    "track_id": "w1",
                    "bbox": [400, 500, 470, 700],
                    "attributes": {"respirator": {"state": "compliant", "confidence": 0.9}},
                }
            ]
        )
        messages = issues_of(record)
        self.assertTrue(any("respirator" in m for m in messages))
        self.assertTrue(any("observability envelope" in m for m in messages))

    def test_four_valued_state_is_rejected(self):
        record = frame(
            tracks=[
                {
                    "track_id": "w1",
                    "bbox": [400, 500, 470, 700],
                    "attributes": {"helmet": {"state": "maybe", "confidence": 0.9}},
                }
            ]
        )
        self.assertTrue(any("compliant / non_compliant / unknown" in m for m in issues_of(record)))

    def test_unknown_is_a_valid_state_to_send(self):
        record = frame(
            tracks=[
                {
                    "track_id": "w1",
                    "bbox": [400, 500, 470, 700],
                    "attributes": {"helmet": {"state": "unknown", "confidence": 0.4}},
                }
            ]
        )
        self.assertEqual(issues_of(record), [])

    def test_negative_part_size_is_rejected(self):
        record = frame(
            tracks=[
                {
                    "track_id": "w1",
                    "bbox": [400, 500, 470, 700],
                    "attributes": {"helmet": {"state": "compliant", "confidence": 0.9, "part_px": -3}},
                }
            ]
        )
        self.assertTrue(any("part_px" in m for m in issues_of(record)))


class TestZonesAndIdentity(unittest.TestCase):
    def test_unknown_zone_id_is_rejected_and_names_the_consequence(self):
        record = frame(tracks=[{"track_id": "w1", "bbox": [400, 500, 470, 700], "zones": ["z-l2-laydown-typo"]}])
        messages = issues_of(record, known_zones=ZONES)
        self.assertTrue(any("never fire" in m for m in messages))

    def test_zone_validation_is_skipped_without_a_site(self):
        record = frame(tracks=[{"track_id": "w1", "bbox": [400, 500, 470, 700], "zones": ["z-whatever"]}])
        self.assertEqual(issues_of(record), [])

    def test_duplicate_track_id_in_one_frame_is_rejected(self):
        record = frame(
            tracks=[
                {"track_id": "w1", "bbox": [400, 500, 470, 700]},
                {"track_id": "w1", "bbox": [600, 500, 670, 700]},
            ]
        )
        self.assertTrue(any("duplicate track id" in m for m in issues_of(record)))

    def test_missing_camera_or_ts_is_rejected(self):
        self.assertTrue(issues_of({"type": "frame", "ts": 1.0}))
        self.assertTrue(issues_of({"type": "frame", "camera_id": "cam-01"}))

    def test_box_outside_a_declared_frame_is_a_warning_not_an_error(self):
        record = frame(tracks=[{"track_id": "w1", "bbox": [400, 500, 2000, 1900]}])
        found = validate_record(record, 1, frame_size=(1920, 1080))
        self.assertTrue(any(i.severity == "warning" and "outside" in i.message for i in found))


class TestStreamReader(unittest.TestCase):
    def _lines(self, *records) -> list[str]:
        return [json.dumps(r) for r in records]

    def test_header_then_frames_decodes(self):
        reader = StreamReader(known_zones=ZONES)
        frames = list(reader.read(self._lines(header(), frame())))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].camera_id, "cam-01")
        self.assertEqual(frames[0].tracks[0].track_id, "w1")
        self.assertAlmostEqual(frames[0].calibration_sigma_m, 0.21)

    def test_header_calibration_wins_over_the_frame(self):
        record = frame(calibration_sigma_m=0.9)
        reader = StreamReader(known_zones=ZONES)
        frames = list(reader.read(self._lines(header(), record)))
        self.assertAlmostEqual(frames[0].calibration_sigma_m, 0.21)
        self.assertTrue(any("Calibration belongs in one place" in w.message for w in reader.warnings))

    def test_frame_calibration_used_when_no_header(self):
        reader = StreamReader(known_zones=ZONES)
        frames = list(reader.read(self._lines(frame(calibration_sigma_m=0.4))))
        self.assertAlmostEqual(frames[0].calibration_sigma_m, 0.4)

    def test_timestamps_must_not_go_backwards_per_camera(self):
        reader = StreamReader()
        with self.assertRaises(ObservationError) as ctx:
            list(reader.read(self._lines(frame(ts=200.0), frame(ts=100.0))))
        self.assertIn("backwards", str(ctx.exception))

    def test_interleaved_cameras_may_have_independent_clocks(self):
        reader = StreamReader()
        frames = list(
            reader.read(
                self._lines(
                    frame(camera_id="cam-01", ts=200.0),
                    frame(camera_id="cam-02", ts=100.0),
                    frame(camera_id="cam-01", ts=200.2),
                )
            )
        )
        self.assertEqual([f.camera_id for f in frames], ["cam-01", "cam-02", "cam-01"])

    def test_blank_lines_and_comments_are_skipped(self):
        lines = ["", "# a comment", json.dumps(frame())]
        self.assertEqual(len(list(StreamReader().read(lines))), 1)

    def test_bad_json_reports_the_line_number(self):
        with self.assertRaises(ObservationError) as ctx:
            list(StreamReader().read([json.dumps(frame()), "{not json"]))
        self.assertIn("record 2", str(ctx.exception))

    def test_duplicate_header_rejected(self):
        with self.assertRaises(ObservationError):
            list(StreamReader().read(self._lines(header(), header(), frame())))

    def test_error_names_the_path_not_just_the_record(self):
        bad = frame(tracks=[{"track_id": "w1", "bbox": [0.4, 0.5, 0.47, 0.7]}])
        with self.assertRaises(ObservationError) as ctx:
            list(StreamReader().read(self._lines(bad)))
        self.assertIn("bbox", str(ctx.exception))

    def test_distance_without_calibration_is_a_warning(self):
        record = frame(tracks=[{"track_id": "w1", "bbox": [400, 500, 470, 700], "edge_distance_m": 1.2}])
        record.pop("calibration_sigma_m")
        reader = StreamReader()
        list(reader.read(self._lines(record)))
        self.assertTrue(any("abstain on every frame" in w.message for w in reader.warnings))

    def test_strict_mode_rejects_warnings(self):
        record = frame(tracks=[{"track_id": "w1", "bbox": [400, 500, 470, 700], "edge_distance_m": 1.2}])
        record.pop("calibration_sigma_m")
        with self.assertRaises(ObservationError):
            list(StreamReader(allow_warnings=False).read(self._lines(record)))


class TestRoundTrip(unittest.TestCase):
    """The contract is only worth having if a stream reproduces the engine's behaviour exactly."""

    def test_scenario_survives_serialisation_unchanged(self):
        scenario = riverside_morning()
        rules = load_rules(RULES_PATH)
        site = load_site(SITE_PATH)

        original_engine = Engine(rules, site.registry)
        original = run_frames(original_engine, scenario.frames)

        header_obj = StreamHeader(
            site_id=site.id, model_version="synthetic-observations-v1",
            cameras={"cam-01": {"sigma_m": 0.21}},
        )
        lines = list(write_stream(scenario.frames, header_obj))
        reader = StreamReader(known_zones={z.zone_id for z in site.zones})
        replayed = list(reader.read(lines))

        self.assertEqual(len(replayed), len(scenario.frames))
        replayed_engine = Engine(rules, site.registry)
        result = run_frames(replayed_engine, replayed)

        def signature(events):
            return sorted((e.rule_id, e.camera_id, round(e.ts, 3), e.severity.value) for e in events)

        self.assertEqual(signature(result.events), signature(original.events))
        self.assertEqual(
            {k: v for k, v in result.suppressed_by_reason.items()},
            {k: v for k, v in original.suppressed_by_reason.items()},
        )

    def test_quiet_scenario_stays_quiet_through_the_wire(self):
        scenario = quiet_site()
        rules = load_rules(RULES_PATH)
        site = load_site(SITE_PATH)
        lines = list(write_stream(scenario.frames, StreamHeader(model_version="m")))
        frames = list(StreamReader().read(lines))
        result = run_frames(Engine(rules, site.registry), frames)
        self.assertEqual(result.events, [])

    def test_record_round_trip_preserves_track_fields(self):
        frame_obj = riverside_morning().frames[0]
        record = record_from_frame(frame_obj)
        decoded = frame_from_record(record)
        self.assertEqual(decoded.camera_id, frame_obj.camera_id)
        self.assertAlmostEqual(decoded.ts, frame_obj.ts)
        self.assertEqual(len(decoded.tracks), len(frame_obj.tracks))
        for original, copy in zip(frame_obj.tracks, decoded.tracks):
            self.assertEqual(copy.track_id, original.track_id)
            self.assertEqual(copy.zones, original.zones)
            self.assertAlmostEqual(copy.bbox.height, original.bbox.height, places=1)
            self.assertEqual(set(copy.attributes), set(original.attributes))


class TestSampleFixture(unittest.TestCase):
    def test_shipped_sample_validates(self):
        path = os.path.join(ROOT, "examples", "observations-sample.jsonl")
        if not os.path.exists(path):
            self.skipTest("sample not generated; run tools/ingest.py sample")
        with open(path, encoding="utf-8") as handle:
            reader = StreamReader()
            frames = list(reader.read(handle))
        self.assertGreater(len(frames), 0)
        self.assertEqual(reader.header.schema, SCHEMA_ID)
        self.assertFalse([w for w in reader.warnings], reader.warnings)


if __name__ == "__main__":
    unittest.main()
