"""Frame-processing pipeline.

Wires detection, PPE reasoning, and zone monitoring together into a single
:func:`process_frame` entry point used by both the REST API and the demo
camera loop.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from app.config import settings
from app.models.detector import Detection, OpenCVPersonDetector, PPERuleEngine
from app.models.zones import Zone, ZoneMonitor


@dataclass
class FrameResult:
    """Outcome of processing a single frame."""

    frame_id: str
    timestamp: float
    detections: List[Dict[str, Any]] = field(default_factory=list)
    ppe_violations: List[Dict[str, Any]] = field(default_factory=list)
    zone_violations: List[Dict[str, Any]] = field(default_factory=list)
    processing_ms: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "frame_id": self.frame_id,
            "timestamp": self.timestamp,
            "detections": self.detections,
            "ppe_violations": self.ppe_violations,
            "zone_violations": self.zone_violations,
            "processing_ms": round(self.processing_ms, 2),
        }


class Pipeline:
    """End-to-end safety-monitoring pipeline.

    Each processing step is a separate method so the pipeline can be
    tested, extended, or replaced step by step.
    """

    def __init__(
        self,
        engine: Optional[PPERuleEngine] = None,
        monitor: Optional[ZoneMonitor] = None,
    ) -> None:
        self.engine = engine or PPERuleEngine(
            detector=OpenCVPersonDetector(confidence_threshold=settings.detection_confidence),
            demo_mode=settings.demo_mode,
        )
        self.monitor = monitor or ZoneMonitor()
        self._frame_counter = 0

    # ------------------------------------------------------------------
    # Zone management
    # ------------------------------------------------------------------
    def add_zone(self, zone: Zone) -> None:
        """Register a danger zone."""
        self.monitor.add_zone(zone)

    def remove_zone(self, zone_id: str) -> bool:
        """Remove a danger zone by id.  Returns False if not found."""
        return self.monitor.remove_zone(zone_id)

    def list_zones(self) -> List[Dict[str, Any]]:
        """Return all registered zones as dicts."""
        return [z.to_dict() for z in self.monitor.zones]

    # ------------------------------------------------------------------
    # Individual processing steps (SRP)
    # ------------------------------------------------------------------
    def detect(self, frame: np.ndarray[Any, Any]) -> List[Detection]:
        """Run object detection on a single BGR frame.

        Returns raw detections (persons and any PPE items the detector
        surfaces).  Does not perform PPE or zone reasoning.
        """
        return self.engine.detect(frame)

    def evaluate_ppe(self, detections: List[Detection]) -> List[Dict[str, Any]]:
        """Flag persons missing required PPE (demo heuristic).

        This is a rule-based approximation used only while no trained PPE
        detection model is wired in.  In production, replace this method
        with inference from a real PPE model (e.g. YOLOv8 on hard-hat /
        safety-vest classes).

        Matching rules
        --------------
        * A PPE item (hard hat / safety vest) is attributed to a person if
          the item's centre falls inside the person's bounding box
          (:meth:`point_in_bbox`).
        * Mandatory PPE on construction sites: hard hat + safety vest.

        Severity rules
        --------------
        * ``high``   — person is missing a hard hat (head injury risk).
        * ``medium`` — person is missing only a safety vest.

        Args:
            detections: Raw detection list from :meth:`detect`.

        Returns:
            A list of PPE violation dicts, one per person missing mandatory PPE.
        """
        persons = [d for d in detections if d.label == "person"]
        hats = [d for d in detections if d.label == "hard_hat"]
        vests = [d for d in detections if d.label == "safety_vest"]

        violations: List[Dict[str, Any]] = []
        for person in persons:
            # A PPE item "belongs" to a person if its centre falls inside
            # the person's bounding box.
            has_hat = any(self.point_in_bbox(d.center, person.bbox) for d in hats)
            has_vest = any(self.point_in_bbox(d.center, person.bbox) for d in vests)

            missing: List[str] = []
            if not has_hat:
                missing.append("hard_hat")
            if not has_vest:
                missing.append("safety_vest")

            if missing:
                violations.append(
                    {
                        "type": "ppe_violation",
                        "person_bbox": person.bbox,
                        "person_center": person.center,
                        "person_confidence": person.confidence,
                        "missing_ppe": missing,
                        # Hard hat absence is higher severity than vest absence.
                        "severity": "high" if "hard_hat" in missing else "medium",
                    }
                )
        return violations

    def evaluate_zones(self, detections: List[Detection]) -> List[Dict[str, Any]]:
        """Flag persons inside active danger zones.

        Returns one violation record per (person, zone) pair where the
        person's centroid lies inside the zone polygon.
        """
        return self.monitor.evaluate(detections)

    # ------------------------------------------------------------------
    # Orchestration
    # ------------------------------------------------------------------
    def process_frame(
        self,
        frame: np.ndarray[Any, Any],
        frame_id: Optional[str] = None,
    ) -> FrameResult:
        """Run detection + PPE + zone checks on one BGR frame.

        This is the orchestration entry point.  It delegates to
        :meth:`detect`, :meth:`evaluate_ppe`, and :meth:`evaluate_zones`
        and assembles a :class:`FrameResult`.
        """
        start = time.perf_counter()
        self._frame_counter += 1
        if frame_id is None:
            frame_id = f"frame_{self._frame_counter:06d}"

        detections = self.detect(frame)
        detection_dicts = [d.to_dict() for d in detections]

        ppe_violations = self.evaluate_ppe(detections)
        zone_violations = self.evaluate_zones(detections)

        elapsed = (time.perf_counter() - start) * 1000.0
        return FrameResult(
            frame_id=frame_id,
            timestamp=time.time(),
            detections=detection_dicts,
            ppe_violations=ppe_violations,
            zone_violations=zone_violations,
            processing_ms=elapsed,
        )

    @staticmethod
    def point_in_bbox(point: Tuple[int, int], bbox: Tuple[int, int, int, int]) -> bool:
        """Return True if ``point`` lies within ``bbox`` (inclusive on all edges).

        Used to determine whether a detected PPE item (hard hat, vest, boot)
        "belongs" to a detected person: if the PPE item's centre falls inside
        the person's bounding box, the item is attributed to that person.

        Args:
            point: (x, y) coordinate to test.
            bbox: (x1, y1, x2, y2) bounding box, where x1<=x2 and y1<=y2.

        Returns:
            True if x1 <= x <= x2 and y1 <= y <= y2.
        """
        px, py = point
        x1, y1, x2, y2 = bbox
        return x1 <= px <= x2 and y1 <= py <= y2
