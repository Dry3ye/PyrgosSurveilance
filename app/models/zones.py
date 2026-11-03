"""Danger-zone / geofence monitoring.

A zone is a polygon on the image plane.  Persons whose centroid falls inside a
zone are flagged, enabling construction sites to cordon off danger areas
(e.g. open excavations, crane swing radii, active plant operating zones).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple

from app.models.detector import Detection

Point = Tuple[int, int]


@dataclass
class Zone:
    """A named polygonal danger zone."""

    zone_id: str
    name: str
    polygon: List[Point]
    severity: str = "high"
    active: bool = True

    def __post_init__(self) -> None:
        """Validate zone polygon after dataclass initialization."""
        if len(self.polygon) < 3:
            raise ValueError("Zone polygon needs at least 3 points")  # noqa: TRY003 — validation message
        for x, y in self.polygon:
            if x < 0 or y < 0:
                raise ValueError("Polygon coordinates must be non-negative")  # noqa: TRY003 — validation message

    def contains(self, point: Point) -> bool:
        """Return True if ``point`` lies inside the polygon."""
        if not self.active or len(self.polygon) < 3:
            return False
        px, py = point
        inside = False
        n = len(self.polygon)
        j = n - 1
        for i in range(n):
            xi, yi = self.polygon[i]
            xj, yj = self.polygon[j]
            if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / (yj - yi + 1e-9) + xi):
                inside = not inside
            j = i
        return inside

    def to_dict(self) -> Dict[str, Any]:
        return {
            "zone_id": self.zone_id,
            "name": self.name,
            "polygon": self.polygon,
            "severity": self.severity,
            "active": self.active,
        }


@dataclass
class ZoneMonitor:
    """Evaluates detections against registered danger zones."""

    zones: List[Zone] = field(default_factory=list)

    def add_zone(self, zone: Zone) -> None:
        self.zones.append(zone)

    def remove_zone(self, zone_id: str) -> bool:
        for i, z in enumerate(self.zones):
            if z.zone_id == zone_id:
                self.zones.pop(i)
                return True
        return False

    def evaluate(self, detections: List[Detection]) -> List[Dict[str, Any]]:
        """Return a list of zone-violation records for the given detections.

        Each record describes a ``person`` detection whose centroid falls inside
        an active danger zone.
        """
        violations: List[Dict[str, Any]] = []
        for det in detections:
            if det.label != "person":
                continue
            for zone in self.zones:
                if zone.contains(det.center):
                    violations.append(
                        {
                            "type": "danger_zone_violation",
                            "zone_id": zone.zone_id,
                            "zone_name": zone.name,
                            "severity": zone.severity,
                            "person_bbox": det.bbox,
                            "person_center": det.center,
                            "person_confidence": det.confidence,
                        }
                    )
        return violations
