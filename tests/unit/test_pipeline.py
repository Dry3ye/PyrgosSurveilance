"""Unit tests for the safety-monitoring Pipeline."""

from __future__ import annotations

import pytest
from app.models.detector import Detection, OpenCVPersonDetector, PPERuleEngine
from app.services.pipeline import Pipeline


@pytest.fixture
def pipeline() -> Pipeline:
    """Return a Pipeline with demo_mode=False (no synthesised PPE)."""
    engine = PPERuleEngine(
        detector=OpenCVPersonDetector(),
        demo_mode=False,
        seed=42,
    )
    return Pipeline(engine=engine)


class TestPipelinePointInBbox:
    """Tests for Pipeline.point_in_bbox()."""

    def test_point_inside_bbox(self, pipeline: Pipeline) -> None:
        assert pipeline.point_in_bbox((50, 50), (0, 0, 100, 100)) is True

    def test_point_outside_bbox(self, pipeline: Pipeline) -> None:
        assert pipeline.point_in_bbox((150, 50), (0, 0, 100, 100)) is False
        assert pipeline.point_in_bbox((50, 150), (0, 0, 100, 100)) is False
        assert pipeline.point_in_bbox((-1, 50), (0, 0, 100, 100)) is False
        assert pipeline.point_in_bbox((50, -1), (0, 0, 100, 100)) is False

    def test_point_on_bbox_edge(self, pipeline: Pipeline) -> None:
        assert pipeline.point_in_bbox((0, 50), (0, 0, 100, 100)) is True
        assert pipeline.point_in_bbox((100, 50), (0, 0, 100, 100)) is True
        assert pipeline.point_in_bbox((50, 0), (0, 0, 100, 100)) is True
        assert pipeline.point_in_bbox((50, 100), (0, 0, 100, 100)) is True


class TestPipelineEvaluatePpe:
    """Tests for Pipeline.evaluate_ppe()."""

    def test_person_with_all_ppe_no_violation(self, pipeline: Pipeline) -> None:
        person = Detection("person", 0.9, 100, 100, 200, 300)  # center (150, 200)
        hat = Detection("hard_hat", 0.9, 130, 110, 170, 180)  # center (150, 145) — inside person
        vest = Detection(
            "safety_vest", 0.9, 120, 200, 180, 280
        )  # center (150, 240) — inside person

        violations = pipeline.evaluate_ppe([person, hat, vest])
        assert violations == []

    def test_person_missing_hard_hat_violation(self, pipeline: Pipeline) -> None:
        person = Detection("person", 0.9, 100, 100, 200, 300)
        vest = Detection("safety_vest", 0.9, 120, 200, 180, 280)  # inside person box

        violations = pipeline.evaluate_ppe([person, vest])

        assert len(violations) == 1
        assert violations[0]["type"] == "ppe_violation"
        assert violations[0]["missing_ppe"] == ["hard_hat"]
        assert violations[0]["severity"] == "high"

    def test_person_missing_safety_vest_violation(self, pipeline: Pipeline) -> None:
        person = Detection("person", 0.9, 100, 100, 200, 300)
        hat = Detection("hard_hat", 0.9, 130, 110, 170, 180)  # inside person box

        violations = pipeline.evaluate_ppe([person, hat])

        assert len(violations) == 1
        assert violations[0]["type"] == "ppe_violation"
        assert violations[0]["missing_ppe"] == ["safety_vest"]
        assert violations[0]["severity"] == "medium"

    def test_person_missing_both_ppe_violation(self, pipeline: Pipeline) -> None:
        person = Detection("person", 0.9, 100, 100, 200, 300)

        violations = pipeline.evaluate_ppe([person])

        assert len(violations) == 1
        assert violations[0]["missing_ppe"] == ["hard_hat", "safety_vest"]
        assert violations[0]["severity"] == "high"

    def test_ppe_outside_person_box_not_attributed(self, pipeline: Pipeline) -> None:
        # Person at (100-200, 100-300), hat far away at (500-600, 500-600).
        person = Detection("person", 0.9, 100, 100, 200, 300)
        hat = Detection("hard_hat", 0.9, 500, 500, 600, 600)

        violations = pipeline.evaluate_ppe([person, hat])

        assert len(violations) == 1
        assert violations[0]["missing_ppe"] == ["hard_hat", "safety_vest"]

    def test_no_persons_no_violations(self, pipeline: Pipeline) -> None:
        hat = Detection("hard_hat", 0.9, 100, 100, 200, 300)
        vest = Detection("safety_vest", 0.9, 100, 100, 200, 300)

        violations = pipeline.evaluate_ppe([hat, vest])
        assert violations == []

    def test_violation_record_structure(self, pipeline: Pipeline) -> None:
        person = Detection("person", 0.85, 100, 100, 200, 300)

        violations = pipeline.evaluate_ppe([person])

        assert len(violations) == 1
        v = violations[0]
        assert v["type"] == "ppe_violation"
        assert v["person_bbox"] == (100, 100, 200, 300)
        assert v["person_center"] == (150, 200)
        assert v["person_confidence"] == 0.85
        assert "hard_hat" in v["missing_ppe"]
        assert "safety_vest" in v["missing_ppe"]
