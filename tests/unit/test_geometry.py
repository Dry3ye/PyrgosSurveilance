"""Zone coordinate contract: reference frames, scaling, and mid-stream suspension."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from app.models.detector import Detection
from app.services.frame_processing import ZoneSession
from app.services.geometry import (
    REASON_ASPECT_MISMATCH,
    REASON_INVALID_FRAME,
    REASON_UNCALIBRATED,
    ReferenceFrame,
    validate_polygon,
    validate_reference_dimensions,
    zone_polygon_for_frame,
)
from app.services.rules import ZoneRuleEvaluator
from app.services.tracking import CameraTracker

POLYGON = [[100, 100], [300, 100], [300, 300], [100, 300]]


def _zone(polygon=POLYGON, reference=(640, 360)) -> SimpleNamespace:
    width, height = reference if reference else (None, None)
    return SimpleNamespace(
        id="zp-1",
        zone_id="zone-1",
        name="Zone 1",
        polygon_json=json.dumps(polygon),
        reference_width=width,
        reference_height=height,
        severity="high",
        confirmation_duration_seconds=2.0,
        active=True,
    )


# ---------------------------------------------------------------------------
# Reference dimensions and polygons
# ---------------------------------------------------------------------------
def test_reference_dimensions_are_optional() -> None:
    assert validate_reference_dimensions(None, None) is None


@pytest.mark.parametrize("width,height", [(640, None), (None, 360)])
def test_reference_dimensions_must_come_together(width: int | None, height: int | None) -> None:
    with pytest.raises(ValueError, match="together"):
        validate_reference_dimensions(width, height)


@pytest.mark.parametrize("width,height", [(0, 360), (640, -1)])
def test_reference_dimensions_must_be_positive(width: int, height: int) -> None:
    with pytest.raises(ValueError, match="positive"):
        validate_reference_dimensions(width, height)


def test_boolean_reference_dimension_rejected() -> None:
    with pytest.raises(TypeError):
        validate_reference_dimensions(True, 360)  # type: ignore[arg-type]


def test_polygon_outside_reference_rejected() -> None:
    with pytest.raises(ValueError, match="outside"):
        validate_polygon([[0, 0], [700, 0], [0, 10]], ReferenceFrame(640, 360))


def test_polygon_with_nan_rejected() -> None:
    with pytest.raises(ValueError, match="finite"):
        validate_polygon([[0, 0], [float("nan"), 0], [0, 10]])


# ---------------------------------------------------------------------------
# Frame-to-reference scaling
# ---------------------------------------------------------------------------
def test_legacy_zone_is_used_as_raw_pixels_in_webcam_mode() -> None:
    polygon, reason = zone_polygon_for_frame(POLYGON, None, 640, 360, require_reference=False)
    assert reason is None
    assert polygon == POLYGON


def test_legacy_zone_is_uncalibrated_when_reference_required() -> None:
    polygon, reason = zone_polygon_for_frame(POLYGON, None, 640, 360, require_reference=True)
    assert polygon is None
    assert reason == REASON_UNCALIBRATED


def test_proportional_resolution_scales_polygon() -> None:
    polygon, reason = zone_polygon_for_frame(
        POLYGON, ReferenceFrame(640, 360), 1280, 720, require_reference=True
    )
    assert reason is None
    assert polygon == [[200, 200], [600, 200], [600, 600], [200, 600]]


def test_aspect_mismatch_suspends() -> None:
    polygon, reason = zone_polygon_for_frame(
        POLYGON, ReferenceFrame(640, 360), 640, 480, require_reference=True
    )
    assert polygon is None
    assert reason == REASON_ASPECT_MISMATCH


def test_small_encoder_rounding_is_tolerated() -> None:
    # 1280x722 differs from 16:9 by about 0.3%, inside the 0.5% tolerance.
    _, reason = zone_polygon_for_frame(
        POLYGON, ReferenceFrame(640, 360), 1280, 722, require_reference=True
    )
    assert reason is None


def test_zero_sized_frame_is_invalid() -> None:
    _, reason = zone_polygon_for_frame(
        POLYGON, ReferenceFrame(640, 360), 0, 360, require_reference=True
    )
    assert reason == REASON_INVALID_FRAME


# ---------------------------------------------------------------------------
# Mid-stream suspension in ZoneSession
# ---------------------------------------------------------------------------
def _session(zone: SimpleNamespace) -> ZoneSession:
    evaluator = ZoneRuleEvaluator(
        "cam", [zone], confirmation_seconds=1.0, exit_confirmation_seconds=0.5
    )
    return ZoneSession("cam", evaluator, max_gap_seconds=1.0)


def test_aspect_change_interrupts_open_condition_and_resumes_later() -> None:
    zone = _zone()
    session = _session(zone)
    tracker = CameraTracker("cam", "s", gap_seconds=1.0)
    inside = [Detection("person", 0.9, 160, 160, 240, 290)]  # bottom-centre (200, 290)

    changes_all: list[dict] = []
    t = 0.0
    while t < 1.5:  # confirm the dwell at 640x360
        tracks = tracker.update(inside, frame_time=t)
        changes, issues = session.evaluate(tracks, [zone], t, 640, 360, require_reference=True)
        changes_all += changes
        assert issues == []
        t = round(t + 0.1, 3)
    assert any(c["condition_state"] == "active" for c in changes_all)

    # Framing changes to 4:3: the zone is suspended and the condition interrupted.
    tracks = tracker.update(inside, frame_time=t)
    changes, issues = session.evaluate(tracks, [zone], t, 640, 480, require_reference=True)
    assert issues == [{"zone_id": "zone-1", "reason": REASON_ASPECT_MISMATCH}]
    interrupted = [c for c in changes if c["condition_state"] == "observation_unavailable"]
    assert len(interrupted) == 1
    assert interrupted[0]["zone_id"] == "zone-1"
    assert interrupted[0]["gap"]["reason"] == "geometry_aspect_mismatch"

    # While suspended the zone produces no decisions.
    t = round(t + 0.1, 3)
    tracks = tracker.update(inside, frame_time=t)
    changes, issues = session.evaluate(tracks, [zone], t, 640, 480, require_reference=True)
    assert [c for c in changes if c["zone_id"] == "zone-1"] == []
    assert issues[0]["reason"] == REASON_ASPECT_MISMATCH

    # Framing restored: the zone is evaluated again without issues.
    t = round(t + 0.1, 3)
    tracks = tracker.update(inside, frame_time=t)
    _, issues = session.evaluate(tracks, [zone], t, 640, 360, require_reference=True)
    assert issues == []
