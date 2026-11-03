"""Unit tests for ZoneRuleEvaluator (dwell condition lifecycle).

Covers the condition lifecycle:
    clear → pending_confirmation → active → pending_clearance → ended

plus entry/exit hysteresis and multi-track/multi-zone evaluation.

Note: track coordinates are in the same normalized 0-1 space as zone
polygons, since the evaluator compares track bottom-centre directly
against zone polygon coordinates.
"""

from __future__ import annotations

import json

from app.models.db import Zone, ZoneCondition
from app.models.track import Track
from app.services.rules import ZoneRuleEvaluator


def _make_zone(
    zone_id: str,
    polygon: list[list[float]],
    confirmation_seconds: float = 2.0,
    active: bool = True,
) -> Zone:
    return Zone(
        id=f"id_{zone_id}",
        zone_id=zone_id,
        camera_id="cam_1",
        name=f"Zone {zone_id}",
        polygon_json=json.dumps(polygon),
        severity="high",
        confirmation_duration_seconds=confirmation_seconds,
        active=active,
    )


_TRACK_COUNTER = 0


def _make_track(
    track_id: str,
    x: float,
    y: float,
    bbox: tuple[float, float, float, float] | None = None,
    local_track_id: int | None = None,
) -> Track:
    global _TRACK_COUNTER
    if bbox is None:
        size = 0.1
        bbox = (x - size / 2, y - size / 2, x + size / 2, y + size / 2)
    if local_track_id is None:
        _TRACK_COUNTER += 1
        local_track_id = _TRACK_COUNTER
    return Track(
        camera_id="cam_1",
        session_id="sess_1",
        local_track_id=local_track_id,
        lifecycle="confirmed",
        bbox=bbox,  # type: ignore[arg-type]
        center=(x, y),
        confidence=0.9,
    )


# Square zone: [0.1, 0.1] to [0.4, 0.4] in normalized coordinates.
# Track bottom-centre at [0.25, 0.30] is inside this zone.
SQUARE_POLYGON = [[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]]


def test_evaluator_init_stores_zones() -> None:
    zone = _make_zone("z1", SQUARE_POLYGON)
    evaluator = ZoneRuleEvaluator("cam_1", [zone])
    assert evaluator.camera_id == "cam_1"
    assert evaluator.confirmation_seconds == 2.0
    assert evaluator.exit_confirmation_seconds == 1.0


def test_evaluator_uses_custom_confirmation_seconds() -> None:
    zone = _make_zone("z1", SQUARE_POLYGON, confirmation_seconds=5.0)
    evaluator = ZoneRuleEvaluator("cam_1", [zone], confirmation_seconds=5.0)
    assert evaluator.confirmation_seconds == 5.0


def test_evaluator_uses_custom_exit_confirmation_seconds() -> None:
    zone = _make_zone("z1", SQUARE_POLYGON)
    evaluator = ZoneRuleEvaluator("cam_1", [zone], exit_confirmation_seconds=3.0)
    assert evaluator.exit_confirmation_seconds == 3.0


def test_track_inside_zone_starts_pending_confirmation() -> None:
    zone = _make_zone("z1", SQUARE_POLYGON, confirmation_seconds=2.0)
    evaluator = ZoneRuleEvaluator("cam_1", [zone], confirmation_seconds=2.0)
    # Bottom-centre at (0.25, 0.30) is inside [0.1,0.1]-[0.4,0.4]
    track = _make_track("t1", 0.25, 0.30, (0.20, 0.20, 0.30, 0.30))

    changes = evaluator.evaluate([track], frame_time=100.0)

    assert len(changes) == 1
    assert changes[0]["track_id"] == track.track_id
    assert changes[0]["zone_id"] == "z1"
    assert changes[0]["zone_name"] == "Zone z1"
    assert changes[0]["severity"] == "high"
    assert changes[0]["condition_state"] == ZoneCondition.pending_confirmation.value
    assert changes[0]["camera_id"] == "cam_1"


def test_track_outside_zone_no_change() -> None:
    zone = _make_zone("z1", SQUARE_POLYGON)
    evaluator = ZoneRuleEvaluator("cam_1", [zone])
    # Bottom-centre at (0.50, 0.50) is outside [0.1,0.1]-[0.4,0.4]
    track = _make_track("t1", 0.50, 0.50, (0.45, 0.45, 0.55, 0.55))

    changes = evaluator.evaluate([track], frame_time=100.0)

    assert changes == []


def test_track_dwells_long_enough_becomes_active() -> None:
    zone = _make_zone("z1", SQUARE_POLYGON, confirmation_seconds=2.0)
    evaluator = ZoneRuleEvaluator("cam_1", [zone], confirmation_seconds=2.0)
    track = _make_track("t1", 0.25, 0.30, (0.20, 0.20, 0.30, 0.30))

    # First frame: enters pending_confirmation at t=100.0
    changes = evaluator.evaluate([track], frame_time=100.0)
    assert changes[0]["condition_state"] == ZoneCondition.pending_confirmation.value

    # Second frame: still inside, but 101.0 - 100.0 = 1.0 < 2.0, no change
    changes = evaluator.evaluate([track], frame_time=101.0)
    assert changes == []

    # Third frame: 102.0 - 100.0 = 2.0 >= 2.0, becomes active
    changes = evaluator.evaluate([track], frame_time=102.0)
    assert len(changes) == 1
    assert changes[0]["condition_state"] == ZoneCondition.active.value


def test_track_stays_active_while_inside() -> None:
    zone = _make_zone("z1", SQUARE_POLYGON, confirmation_seconds=1.0)
    evaluator = ZoneRuleEvaluator("cam_1", [zone], confirmation_seconds=1.0)
    track = _make_track("t1", 0.25, 0.30, (0.20, 0.20, 0.30, 0.30))

    # Become active (1.0 second dwell)
    evaluator.evaluate([track], frame_time=100.0)  # pending_confirmation
    evaluator.evaluate([track], frame_time=101.0)  # active

    # Still inside, should not emit another change
    changes = evaluator.evaluate([track], frame_time=102.0)
    assert changes == []


def test_track_leaves_zone_starts_pending_clearance() -> None:
    zone = _make_zone("z1", SQUARE_POLYGON, confirmation_seconds=1.0)
    evaluator = ZoneRuleEvaluator("cam_1", [zone], confirmation_seconds=1.0)
    track = _make_track("t1", 0.25, 0.30, (0.20, 0.20, 0.30, 0.30))

    # Enter and become active (1.0 second dwell)
    evaluator.evaluate([track], frame_time=100.0)
    evaluator.evaluate([track], frame_time=101.0)

    # Same track moves outside → pending_clearance
    track.bbox = (0.45, 0.45, 0.55, 0.55)  # bottom-centre (0.50, 0.55) outside zone
    changes = evaluator.evaluate([track], frame_time=102.0)
    assert len(changes) == 1
    assert changes[0]["condition_state"] == ZoneCondition.pending_clearance.value


def test_track_stays_outside_long_enough_ends() -> None:
    zone = _make_zone("z1", SQUARE_POLYGON, confirmation_seconds=1.0)
    evaluator = ZoneRuleEvaluator(
        "cam_1", [zone], confirmation_seconds=1.0, exit_confirmation_seconds=1.0
    )
    track = _make_track("t1", 0.25, 0.30, (0.20, 0.20, 0.30, 0.30))

    # Enter and become active
    evaluator.evaluate([track], frame_time=100.0)
    evaluator.evaluate([track], frame_time=101.0)

    # Leave → pending_clearance at t=102.0
    track.bbox = (0.45, 0.45, 0.55, 0.55)
    evaluator.evaluate([track], frame_time=102.0)

    # 103.0 - 102.0 = 1.0 >= 1.0 → ended
    changes = evaluator.evaluate([track], frame_time=103.0)
    assert len(changes) == 1
    assert changes[0]["condition_state"] == ZoneCondition.ended.value


def test_track_re_enters_during_pending_clearance() -> None:
    zone = _make_zone("z1", SQUARE_POLYGON, confirmation_seconds=1.0)
    evaluator = ZoneRuleEvaluator("cam_1", [zone], confirmation_seconds=1.0)
    track = _make_track("t1", 0.25, 0.30, (0.20, 0.20, 0.30, 0.30))

    # Enter and become active
    evaluator.evaluate([track], frame_time=100.0)
    evaluator.evaluate([track], frame_time=101.0)

    # Leave → pending_clearance
    track.bbox = (0.45, 0.45, 0.55, 0.55)
    evaluator.evaluate([track], frame_time=102.0)

    # Re-enter before clearance → back to pending_confirmation
    track.bbox = (0.20, 0.20, 0.30, 0.30)
    changes = evaluator.evaluate([track], frame_time=102.5)
    assert len(changes) == 1
    assert changes[0]["condition_state"] == ZoneCondition.pending_confirmation.value


def test_multiple_tracks_multiple_zones() -> None:
    zone_a = _make_zone("zone_a", SQUARE_POLYGON, confirmation_seconds=1.0)
    zone_b = _make_zone(
        "zone_b",
        [[0.6, 0.6], [0.9, 0.6], [0.9, 0.9], [0.6, 0.9]],
        confirmation_seconds=1.0,
    )
    evaluator = ZoneRuleEvaluator("cam_1", [zone_a, zone_b], confirmation_seconds=1.0)

    track_a = _make_track("t_a", 0.25, 0.30, (0.20, 0.20, 0.30, 0.30))  # inside zone_a
    track_b = _make_track("t_b", 0.75, 0.75, (0.70, 0.70, 0.80, 0.80))  # inside zone_b

    changes = evaluator.evaluate([track_a, track_b], frame_time=100.0)

    assert len(changes) == 2
    states = {c["zone_id"]: c["condition_state"] for c in changes}
    assert states["zone_a"] == ZoneCondition.pending_confirmation.value
    assert states["zone_b"] == ZoneCondition.pending_confirmation.value


def test_update_zones_replaces_definitions() -> None:
    zone_a = _make_zone("zone_a", SQUARE_POLYGON)
    evaluator = ZoneRuleEvaluator("cam_1", [zone_a])

    zone_b = _make_zone("zone_b", [[0.6, 0.6], [0.9, 0.6], [0.9, 0.9], [0.6, 0.9]])
    evaluator.update_zones([zone_b])

    # Track in old zone_a area should not trigger anything
    track = _make_track("t1", 0.25, 0.30, (0.20, 0.20, 0.30, 0.30))
    changes = evaluator.evaluate([track], frame_time=100.0)
    assert changes == []


def test_triangle_zone() -> None:
    triangle = [[0.2, 0.8], [0.5, 0.2], [0.8, 0.8]]
    zone = _make_zone("z1", triangle)
    evaluator = ZoneRuleEvaluator("cam_1", [zone])

    # Point at [0.5, 0.5] should be inside the triangle
    track = _make_track("t1", 0.50, 0.50, (0.45, 0.45, 0.55, 0.55))
    changes = evaluator.evaluate([track], frame_time=100.0)
    assert len(changes) == 1
    assert changes[0]["condition_state"] == ZoneCondition.pending_confirmation.value


def test_tentative_track_generates_changes() -> None:
    zone = _make_zone("z1", SQUARE_POLYGON, confirmation_seconds=1.0)
    evaluator = ZoneRuleEvaluator("cam_1", [zone], confirmation_seconds=1.0)
    track = _make_track("t1", 0.25, 0.30, (0.20, 0.20, 0.30, 0.30))
    track.lifecycle = "tentative"

    changes = evaluator.evaluate([track], frame_time=100.0)
    assert len(changes) == 1
    assert changes[0]["condition_state"] == ZoneCondition.pending_confirmation.value
