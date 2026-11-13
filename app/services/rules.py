"""Dwell / zone-rule evaluator (C02 Restricted areas and intrusion detection).

Evaluates per-camera tracks against configured danger zones, tracking dwell
duration per (track, zone) and producing condition lifecycle changes:

    clear → pending_confirmation → active → pending_clearance → ended

Condition changes are consumed by the incident service for deduplication
and persistence.  This module produces structured condition changes, not
browser markup.

Design
------
* One `ZoneRuleEvaluator` per camera, holding zone definitions and per-track
  dwell state.
* Zone polygons are normalized to 0-1; track bottom-centre is used as the
  ground-contact approximation.
* Entry/exit hysteresis: a track must dwell for `confirmation_duration_seconds`
  before the condition becomes active, and must be outside for
  `exit_confirmation_seconds` before it clears.
"""

from __future__ import annotations

import json
import time
from typing import Any

from app.config import settings
from app.models.db import Zone, ZoneCondition
from app.models.track import Track


def _point_in_polygon(px: float, py: float, polygon: list[list[float]]) -> bool:
    """Ray-casting point-in-polygon test for normalized coordinates."""
    if len(polygon) < 3:
        return False
    inside = False
    n = len(polygon)
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / (yj - yi + 1e-9) + xi):
            inside = not inside
        j = i
    return inside


def _bottom_centre(bbox: tuple[int, int, int, int]) -> tuple[float, float]:
    """Bottom-centre of a bounding box as ground-contact approximation."""
    x1, y1, x2, y2 = bbox
    cx = (x1 + x2) / 2.0
    cy = float(y2)  # bottom edge
    return cx, cy


class ZoneRuleEvaluator:
    """Evaluates tracks against zones for a single camera.

    Maintains per-track dwell state: when a track's bottom-centre enters a
    zone, a dwell timer starts.  After `confirmation_duration_seconds` of
    continuous presence, the condition becomes active.  If the track leaves,
    a clearance timer starts; after `exit_confirmation_seconds` outside,
    the condition ends.
    """

    def __init__(
        self,
        camera_id: str,
        zones: list[Zone],
        *,
        confirmation_seconds: float | None = None,
        exit_confirmation_seconds: float | None = None,
    ) -> None:
        self.camera_id = camera_id
        self.confirmation_seconds = (
            confirmation_seconds
            if confirmation_seconds is not None
            else settings.zone_confirmation_seconds
        )
        self.exit_confirmation_seconds = (
            exit_confirmation_seconds
            if exit_confirmation_seconds is not None
            else settings.zone_exit_confirmation_seconds
        )
        # Zone definitions keyed by zone_id.
        self._zones: dict[str, dict[str, Any]] = {}
        for zone in zones:
            self._zones[zone.id] = {
                "zone": zone,
                "polygon": json.loads(zone.polygon_json),
            }
        # Per-track, per-zone dwell state:
        #   (track_id, zone_id) -> {
        #       "state": "clear" | "pending_confirmation" | "active" | "pending_clearance",
        #       "entered_at": float | None,
        #       "exited_at": float | None,
        #   }
        self._dwell_state: dict[tuple[str, str], dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def update_zones(self, zones: list[Zone]) -> None:
        """Replace zone definitions (called when zones change)."""
        self._zones = {}
        for zone in zones:
            self._zones[zone.id] = {
                "zone": zone,
                "polygon": json.loads(zone.polygon_json),
            }

    def evaluate(
        self,
        tracks: list[Track],
        frame_time: float | None = None,
    ) -> list[dict[str, Any]]:
        """Evaluate tracks against zones and return condition changes.

        Each condition change is a dict with keys:
            camera_id, track_id, zone_id, zone_name, severity,
            condition_state (clear/pending_confirmation/active/pending_clearance/ended),
            confirmation_duration_seconds, timestamp.

        The incident service consumes these for deduplication and persistence.
        """
        now = frame_time if frame_time is not None else time.perf_counter()

        changes: list[dict[str, Any]] = []

        # Build a lookup of track bottom-centres.
        track_points: dict[str, tuple[float, float]] = {}
        for track in tracks:
            track_points[track.track_id] = _bottom_centre(track.bbox)

        # Tracks that disappeared from the tracker output (expired after the
        # gap) must still be evaluated as outside, otherwise an exited person
        # would hold their zone condition forever.
        present_ids = {track.track_id for track in tracks}
        absent_ids = sorted({key[0] for key in self._dwell_state} - present_ids)

        # Evaluate each zone for each track.
        for zone_id, zone_def in self._zones.items():
            polygon = zone_def["polygon"]

            for track_id in [*(track.track_id for track in tracks), *absent_ids]:
                key = (track_id, zone_id)
                state = self._dwell_state.get(
                    key,
                    {
                        "state": ZoneCondition.clear.value,
                        "entered_at": None,
                        "exited_at": None,
                    },
                )

                point = track_points.get(track_id)
                inside = _point_in_polygon(point[0], point[1], polygon) if point else False

                new_state = state["state"]
                entered_at = state["entered_at"]
                exited_at = state["exited_at"]

                if inside:
                    # Track is inside the zone.
                    if state["state"] == ZoneCondition.clear.value:
                        # Entered: start confirmation timer.
                        new_state = ZoneCondition.pending_confirmation.value
                        entered_at = now
                        exited_at = None
                    elif state["state"] == ZoneCondition.pending_clearance.value:
                        # Re-entered before clearance: back to pending_confirmation.
                        new_state = ZoneCondition.pending_confirmation.value
                        entered_at = now
                        exited_at = None
                    elif state["state"] == ZoneCondition.pending_confirmation.value:
                        # Check confirmation duration.
                        if (
                            entered_at is not None
                            and (now - entered_at) >= self.confirmation_seconds
                        ):
                            new_state = ZoneCondition.active.value
                    # active state stays active while inside.

                    if new_state != state["state"]:
                        changes.append(self._make_change(track_id, zone_def, new_state, now))
                    self._dwell_state[key] = {
                        "state": new_state,
                        "entered_at": entered_at,
                        "exited_at": exited_at,
                    }
                else:
                    # Track is outside the zone.
                    if state["state"] in (
                        ZoneCondition.pending_confirmation.value,
                        ZoneCondition.active.value,
                    ):
                        # Exited: start clearance timer.
                        new_state = ZoneCondition.pending_clearance.value
                        exited_at = now
                    elif state["state"] == ZoneCondition.pending_clearance.value:
                        # Check clearance duration.
                        if (
                            exited_at is not None
                            and (now - exited_at) >= self.exit_confirmation_seconds
                        ):
                            new_state = ZoneCondition.ended.value
                    # clear and ended stay as-is.

                    if new_state != state["state"]:
                        changes.append(self._make_change(track_id, zone_def, new_state, now))
                    self._dwell_state[key] = {
                        "state": new_state,
                        "entered_at": entered_at,
                        "exited_at": exited_at,
                    }

        # Clean up dwell state for tracks no longer present (their zones
        # will naturally clear on next evaluation with no inside match).
        # We keep the state so a re-entering track resumes correctly.

        return changes

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _make_change(
        self,
        track_id: str,
        zone_def: dict[str, Any],
        condition_state: str,
        timestamp: float,
    ) -> dict[str, Any]:
        zone = zone_def["zone"]
        return {
            "camera_id": self.camera_id,
            "track_id": track_id,
            "zone_id": zone.zone_id,
            "zone_name": zone.name,
            "severity": zone.severity,
            "condition_state": condition_state,
            "confirmation_duration_seconds": zone.confirmation_duration_seconds,
            "timestamp": timestamp,
        }


# Global evaluator registry: one per camera_id.
_evaluators: dict[str, ZoneRuleEvaluator] = {}


def get_evaluator(camera_id: str, zones: list[Zone]) -> ZoneRuleEvaluator:
    """Return the evaluator for a camera, creating it if needed."""
    if camera_id not in _evaluators:
        _evaluators[camera_id] = ZoneRuleEvaluator(camera_id, zones)
    return _evaluators[camera_id]


def update_evaluator_zones(camera_id: str, zones: list[Zone]) -> None:
    """Update zone definitions for an existing evaluator."""
    evaluator = get_evaluator(camera_id, zones)
    evaluator.update_zones(zones)
