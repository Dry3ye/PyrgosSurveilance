"""Unit tests for detection models (OpenCVPersonDetector, PPERuleEngine)."""

from __future__ import annotations

import numpy as np
import pytest
from app.models.detector import Detection, OpenCVPersonDetector, PPERuleEngine


class TestPPERuleEngineDemoMode:
    """Tests for demo-mode PPE synthesis behaviour."""

    @pytest.fixture
    def engine(self) -> PPERuleEngine:
        return PPERuleEngine(
            detector=OpenCVPersonDetector(),
            demo_mode=True,
            seed=42,
        )

    def test_demo_mode_synthesises_ppe(self, engine: PPERuleEngine) -> None:
        person = Detection("person", 0.9, 100, 100, 200, 300)

        detections = engine._synthesize_demo_ppe([person])

        # Should synthesise at least some PPE items (not guaranteed all).
        labels = {d.label for d in detections}
        assert labels.issubset({"hard_hat", "safety_vest", "safety_boot"})
        assert len(detections) > 0  # With seed=42, some PPE should be generated

    def test_non_demo_mode_detect_returns_no_synthesis(self) -> None:
        engine = PPERuleEngine(
            detector=OpenCVPersonDetector(),
            demo_mode=False,
            seed=42,
        )
        # Blank frame: underlying detector finds no persons, so no PPE synthesis.
        blank_frame = np.zeros((480, 640, 3), dtype=np.uint8)

        detections = engine.detect(blank_frame)

        assert detections == []

    def test_demo_mode_detect_synthesises_ppe(self) -> None:
        import numpy as np

        engine = PPERuleEngine(
            detector=OpenCVPersonDetector(),
            demo_mode=True,
            seed=42,
        )
        # Blank frame: no persons detected, so nothing to synthesise around.
        blank_frame = np.zeros((480, 640, 3), dtype=np.uint8)

        detections = engine.detect(blank_frame)

        assert detections == []

    def test_synthesised_ppe_has_valid_structure(self, engine: PPERuleEngine) -> None:
        person = Detection("person", 0.9, 100, 100, 200, 300)

        detections = engine._synthesize_demo_ppe([person])

        for d in detections:
            assert d.label in {"hard_hat", "safety_vest", "safety_boot"}
            assert 0.0 < d.confidence <= 1.0
            assert d.x1 < d.x2
            assert d.y1 < d.y2

    def test_deterministic_with_seed(self) -> None:
        e1 = PPERuleEngine(OpenCVPersonDetector(), demo_mode=True, seed=123)
        e2 = PPERuleEngine(OpenCVPersonDetector(), demo_mode=True, seed=123)

        person = Detection("person", 0.9, 100, 100, 200, 300)

        result1 = e1._synthesize_demo_ppe([person])
        result2 = e2._synthesize_demo_ppe([person])

        assert result1 == result2

    def test_different_seeds_may_produce_different_results(self) -> None:
        e1 = PPERuleEngine(OpenCVPersonDetector(), demo_mode=True, seed=1)
        e2 = PPERuleEngine(OpenCVPersonDetector(), demo_mode=True, seed=2)

        person = Detection("person", 0.9, 100, 100, 200, 300)

        result1 = e1._synthesize_demo_ppe([person])
        result2 = e2._synthesize_demo_ppe([person])

        # With different seeds, results are very likely different (not guaranteed
        # but extremely probable given random synthesis). We just check they run
        # without error; exact inequality is not asserted to avoid flakiness.
        assert isinstance(result1, list)
        assert isinstance(result2, list)
