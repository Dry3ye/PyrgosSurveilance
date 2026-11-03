"""Unit tests for the danger-zone monitor (Zone / ZoneMonitor)."""

from __future__ import annotations

import pytest
from app.models.zones import Zone, ZoneMonitor


@pytest.fixture
def square_zone() -> Zone:
    """A 100x100 square zone from (0,0) to (100,100)."""
    return Zone(
        zone_id="zone-square",
        name="Test square",
        polygon=[(0, 0), (100, 0), (100, 100), (0, 100)],
        severity="high",
    )


class TestZoneContains:
    """Tests for Zone.contains() point-in-polygon logic."""

    def test_point_inside_polygon(self, square_zone: Zone) -> None:
        assert square_zone.contains((50, 50)) is True

    def test_point_outside_polygon(self, square_zone: Zone) -> None:
        assert square_zone.contains((150, 50)) is False
        assert square_zone.contains((50, 150)) is False
        assert square_zone.contains((-10, 50)) is False
        assert square_zone.contains((50, -10)) is False

    def test_point_on_left_edge_is_inside(self, square_zone: Zone) -> None:
        # Points on the left edge count as inside (ray-casting casts +x,
        # crossing the left vertical edge).
        assert square_zone.contains((0, 50)) is True  # left edge
        assert square_zone.contains((0, 0)) is True  # top-left corner

    def test_point_on_top_edge_is_inside(self, square_zone: Zone) -> None:
        assert square_zone.contains((50, 0)) is True  # top edge

    def test_point_on_right_edge_is_outside(self, square_zone: Zone) -> None:
        # Ray-casting casts +x, so right-edge points are not crossed.
        assert square_zone.contains((100, 50)) is False

    def test_point_on_bottom_edge_is_outside(self, square_zone: Zone) -> None:
        # Strict `>` comparison in ray-casting excludes bottom edge.
        assert square_zone.contains((50, 100)) is False

    def test_triangle_zone(self) -> None:
        zone = Zone(
            zone_id="zone-tri",
            name="Test triangle",
            polygon=[(0, 0), (100, 0), (50, 100)],
            severity="medium",
        )
        assert zone.contains((50, 50)) is True
        assert zone.contains((90, 90)) is False

    def test_inactive_zone_returns_false(self, square_zone: Zone) -> None:
        square_zone.active = False
        assert square_zone.contains((50, 50)) is False

    def test_zone_with_less_than_three_points_raises(self) -> None:
        with pytest.raises(ValueError, match="at least 3 points"):
            Zone(zone_id="bad", name="bad", polygon=[(0, 0), (10, 10)])

    def test_zone_with_negative_coordinates_raises(self) -> None:
        with pytest.raises(ValueError, match="non-negative"):
            Zone(
                zone_id="bad",
                name="bad",
                polygon=[(-1, 0), (10, 0), (10, 10)],
            )


class TestZoneMonitorEvaluate:
    """Tests for ZoneMonitor.evaluate() violation generation."""

    def test_person_inside_zone_generates_violation(self, square_zone: Zone) -> None:
        monitor = ZoneMonitor()
        monitor.add_zone(square_zone)

        from app.models.detector import Detection

        person = Detection("person", 0.9, 40, 40, 60, 60)  # center (50, 50)
        violations = monitor.evaluate([person])

        assert len(violations) == 1
        assert violations[0]["type"] == "danger_zone_violation"
        assert violations[0]["zone_id"] == "zone-square"
        assert violations[0]["severity"] == "high"
        assert violations[0]["person_center"] == (50, 50)

    def test_person_outside_zone_no_violation(self, square_zone: Zone) -> None:
        monitor = ZoneMonitor()
        monitor.add_zone(square_zone)

        from app.models.detector import Detection

        person = Detection("person", 0.9, 150, 150, 170, 170)  # center (160, 160)
        violations = monitor.evaluate([person])

        assert violations == []

    def test_non_person_detection_ignored(self, square_zone: Zone) -> None:
        monitor = ZoneMonitor()
        monitor.add_zone(square_zone)

        from app.models.detector import Detection

        # A hard hat inside the zone should NOT trigger a zone violation.
        hat = Detection("hard_hat", 0.9, 40, 40, 60, 60)
        violations = monitor.evaluate([hat])

        assert violations == []

    def test_multiple_zones_multiple_violations(self) -> None:
        monitor = ZoneMonitor()

        zone_a = Zone(
            zone_id="zone-a",
            name="Zone A",
            polygon=[(0, 0), (100, 0), (100, 100), (0, 100)],
        )
        zone_b = Zone(
            zone_id="zone-b",
            name="Zone B",
            polygon=[(200, 200), (300, 200), (300, 300), (200, 300)],
        )
        monitor.add_zone(zone_a)
        monitor.add_zone(zone_b)

        from app.models.detector import Detection

        # Person at (50, 50) is only in zone A.
        person = Detection("person", 0.9, 40, 40, 60, 60)
        violations = monitor.evaluate([person])

        assert len(violations) == 1
        assert violations[0]["zone_id"] == "zone-a"

    def test_remove_zone_stops_violations(self, square_zone: Zone) -> None:
        monitor = ZoneMonitor()
        monitor.add_zone(square_zone)

        from app.models.detector import Detection

        person = Detection("person", 0.9, 40, 40, 60, 60)
        assert len(monitor.evaluate([person])) == 1

        assert monitor.remove_zone("zone-square") is True
        assert len(monitor.evaluate([person])) == 0

        assert monitor.remove_zone("nonexistent") is False
