"""The rule engine: turns per-frame observations into confirmed, deduplicated safety events.

Design notes that matter:

* **Persistence is the precision tax.** A rule fires only after the condition has held for
  ``persistence_s`` and has been seen on ``min_frames`` frames. This is what separates a
  detector demo from a system a supervisor will tolerate.
* **Gaps freeze, they do not forgive.** A few unobservable frames inside a sustained condition
  (a passing truck, a tracker flicker) do not reset the timer, but they do not advance it
  either. Only a gap longer than ``max_gap_s`` breaks the run.
* **One condition, one event.** While an event is open the engine extends it rather than
  creating siblings. A worker without a helmet for twenty minutes is one event with a
  duration, not 240 alerts.
* **Everything declined is recorded.** Suppressed observations are a first-class output,
  because the abstention rate is the honest measure of coverage.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable

from .compliance import Assessment, assess, check_observability, coverage
from .model import (
    Compliance,
    Event,
    Evidence,
    Frame,
    Severity,
    Suppressed,
    Track,
)
from .rules import RuleSet, RuleSpec, rule_matches_shift


# --------------------------------------------------------------------------------------
# Zones
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ZoneSpec:
    zone_id: str
    name: str
    classes: tuple[str, ...]        # e.g. ("head_protection_required", "exclusion")
    camera_ids: tuple[str, ...] = ()


class ZoneRegistry:
    def __init__(self, zones: Iterable[ZoneSpec] = ()) -> None:
        self._zones: dict[str, ZoneSpec] = {z.zone_id: z for z in zones}

    def add(self, zone: ZoneSpec) -> None:
        self._zones[zone.zone_id] = zone

    def get(self, zone_id: str) -> ZoneSpec | None:
        return self._zones.get(zone_id)

    def has_class(self, zone_id: str, zone_class: str) -> bool:
        zone = self._zones.get(zone_id)
        return bool(zone and zone_class in zone.classes)

    def zones_with_class(self, zone_class: str, camera_id: str | None = None) -> list[ZoneSpec]:
        return [
            z
            for z in self._zones.values()
            if zone_class in z.classes and (camera_id is None or camera_id in z.camera_ids)
        ]

    def __len__(self) -> int:
        return len(self._zones)


# --------------------------------------------------------------------------------------
# Candidate state
# --------------------------------------------------------------------------------------


@dataclass
class Candidate:
    """A condition that is currently being watched but may not yet have confirmed."""

    key: tuple[str, str, str]
    rule_id: str
    camera_id: str
    track_id: str
    zone: str | None
    first_seen_ts: float
    last_positive_ts: float
    frames: int = 0
    event_id: str | None = None
    closed_ts: float | None = None

    def duration(self, now: float) -> float:
        return self.last_positive_ts - self.first_seen_ts


@dataclass
class EngineStats:
    frames: int = 0
    observations: int = 0
    assessments: int = 0
    events_created: int = 0
    suppressed: int = 0
    unknown_reasons: dict[str, int] = field(default_factory=dict)
    per_rule: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "frames": self.frames,
            "observations": self.observations,
            "assessments": self.assessments,
            "events_created": self.events_created,
            "suppressed": self.suppressed,
            "unknown_reasons": dict(sorted(self.unknown_reasons.items(), key=lambda kv: -kv[1])),
            "per_rule": dict(sorted(self.per_rule.items())),
        }


# --------------------------------------------------------------------------------------
# Engine
# --------------------------------------------------------------------------------------


class Engine:
    def __init__(self, rules: RuleSet, zones: ZoneRegistry | None = None) -> None:
        self.rules = rules
        self.zones = zones or ZoneRegistry()
        self.events: dict[str, Event] = {}
        self.candidates: dict[tuple[str, str, str], Candidate] = {}
        self.suppressed: list[Suppressed] = []
        self.stats = EngineStats()
        self._assessments: dict[str, list[Assessment]] = {}
        self._last_cooldown: dict[tuple[str, str, str], float] = {}
        self._event_by_key: dict[tuple[str, str, str], str] = {}

    # -- public API --------------------------------------------------------------------

    def tick(self, frame: Frame) -> list[Event]:
        """Process one camera tick. Returns events created on this tick."""
        self.stats.frames += 1
        created: list[Event] = []

        if not frame.scene_ok:
            created.extend(self._scene_event(frame))
            # Scene is untrustworthy: do not evaluate hazard rules against it.
            return created

        is_day = self._is_day(frame.ts)
        for track in frame.tracks:
            self.stats.observations += 1
            for rule in self.rules.enabled():
                if not rule_matches_shift(rule, is_day):
                    continue
                event = self._evaluate(frame, track, rule)
                if event is not None:
                    created.append(event)

        return created

    def escalate_due(self, now: float) -> list[Event]:
        """Escalate unacknowledged events whose SLA has expired."""
        escalated: list[Event] = []
        for event in self.events.values():
            if event.maybe_escalate(now):
                escalated.append(event)
        return escalated

    # -- human disposition -------------------------------------------------------------
    #
    # The engine never closes an event. Closure requires an actor, because an acknowledged
    # and actioned alert is the audit trail; an auto-closed one is a fiction.

    def _require(self, event_id: str) -> Event:
        try:
            return self.events[event_id]
        except KeyError as exc:
            raise KeyError(f"unknown event {event_id}") from exc

    def acknowledge_event(self, event_id: str, actor: str, now_ts: float) -> Event:
        event = self._require(event_id)
        event.acknowledge(actor, now_ts)
        return event

    def action_event(self, event_id: str, actor: str, now_ts: float, note: str = "") -> Event:
        event = self._require(event_id)
        event.action(actor, now_ts, note)
        return event

    def close_event(self, event_id: str, actor: str, now_ts: float, note: str = "") -> Event:
        event = self._require(event_id)
        event.close(actor, now_ts, note)
        self._release(event)
        return event

    def dismiss_event(self, event_id: str, actor: str, now_ts: float, reason, note: str = "") -> Event:
        event = self._require(event_id)
        event.dismiss(actor, now_ts, reason, note)
        self._release(event)
        return event

    def _release(self, event: Event) -> None:
        for key, eid in list(self._event_by_key.items()):
            if eid == event.event_id:
                self._event_by_key.pop(key, None)
                cand = self.candidates.get(key)
                if cand is not None and cand.event_id == event.event_id:
                    self._last_cooldown[key] = event.last_seen_ts + 1e-9
                    cand.closed_ts = event.last_seen_ts
                    self.candidates.pop(key, None)
                break

    def open_events(self, severity: Severity | None = None) -> list[Event]:
        events = [e for e in self.events.values() if e.is_open]
        if severity is not None:
            events = [e for e in events if e.severity is severity]
        events.sort(key=lambda e: (e.severity.value, e.ts))
        return events

    def coverage_report(self) -> dict[str, Any]:
        """Coverage (classifiable fraction) per camera, from assessments seen so far."""
        return {
            camera: coverage(items) for camera, items in sorted(self._assessments.items())
        }

    def load(self, load_per_camera_shift: float, cameras: int) -> dict[str, Any]:
        """Alert-load check against the design budget in docs/01 section 6.3."""
        budget = 5.0 * cameras * load_per_camera_shift
        actual = len([e for e in self.events.values() if e.severity in (Severity.P1, Severity.P2)])
        return {
            "budget": budget,
            "actual": actual,
            "within_budget": actual <= budget,
        }

    # -- rule evaluation ----------------------------------------------------------------

    def _evaluate(self, frame: Frame, track: Track, rule: RuleSpec) -> Event | None:
        if rule.kind == "ppe_absent":
            return self._eval_ppe(frame, track, rule)
        if rule.kind == "zone_intrusion":
            return self._eval_zone(frame, track, rule)
        if rule.kind == "edge_proximity":
            return self._eval_edge(frame, track, rule)
        if rule.kind == "person_down":
            return self._eval_person_down(frame, track, rule)
        return None

    # -- predicates ---------------------------------------------------------------------

    def _zone_for(self, track: Track, zone_class: str) -> str | None:
        for zone_id in track.zones:
            if self.zones.has_class(zone_id, zone_class):
                return zone_id
            # A zone may also be expressed directly as a class name when the caller has not
            # registered a registry entry (useful in tests and in simple single-zone setups).
            if zone_id == zone_class:
                return zone_id
        return None

    def _eval_ppe(self, frame: Frame, track: Track, rule: RuleSpec) -> Event | None:
        zone_id = self._zone_for(track, rule.zone_class or "")
        if zone_id is None:
            return None
        if rule.require_upright and not track.is_upright():
            return None

        result = assess(track, rule.attribute or "")
        self._record_assessment(frame.camera_id, result)

        if result.state is Compliance.UNKNOWN:
            self._suppress(frame, track, rule, zone_id, result.reason, result.gate.detail,
                           result.gate.metrics)
            self._freeze_or_break(frame, track, rule, zone_id)
            return None

        if result.state is Compliance.COMPLIANT:
            self._end_condition(frame, track, rule, zone_id)
            return None

        return self._confirm(frame, track, rule, zone_id, result.confidence, result.gate.metrics,
                             f"{rule.attribute} not observed")

    def _eval_zone(self, frame: Frame, track: Track, rule: RuleSpec) -> Event | None:
        zone_id = self._zone_for(track, rule.zone_class or "")
        if zone_id is None:
            return None
        if rule.require_upright and not track.is_upright():
            return None
        confidence = track.person_confidence
        return self._confirm(frame, track, rule, zone_id, confidence,
                             {"person_px": round(track.person_px, 1),
                              "occlusion": round(track.occlusion, 2)},
                             "person inside exclusion zone")

    def _eval_edge(self, frame: Frame, track: Track, rule: RuleSpec) -> Event | None:
        zone_id = self._zone_for(track, rule.zone_class or "")
        if zone_id is None:
            return None
        distance = track.edge_distance_m
        if distance is None:
            self._suppress(frame, track, rule, None, "no_geometry",
                           "camera has no valid homography; edge distance unavailable",
                           {"person_px": round(track.person_px, 1)})
            return None
        sigma = track.world_sigma_m if track.world_sigma_m is not None else (
            frame.calibration_sigma_m or 1.0
        )
        threshold = float(rule.max_distance_m or 0.0)

        # If the rule declares a calibration requirement and this camera does not meet it, the
        # honest answer is "cannot assess", not a silent never-firing rule.
        if rule.max_sigma_m is not None and sigma > rule.max_sigma_m:
            self._suppress(frame, track, rule, zone_id, "calibration_too_coarse",
                           f"sigma {sigma:.2f} m > {rule.max_sigma_m:.2f} m required",
                           {"sigma_m": round(sigma, 2)})
            self._freeze_or_break(frame, track, rule, zone_id)
            return None

        # Asymmetric handling of error, per docs/03: under-estimation manufactures nuisance
        # alarms, over-estimation delays warnings. Require the *near bound* of the interval to
        # be inside the threshold before asserting anything.
        near_bound = distance + sigma          # conservative (further) estimate
        if near_bound > threshold:
            if distance - sigma <= threshold:
                # ambiguous: inside the error band
                self._suppress(frame, track, rule, zone_id, "within_error_band",
                               f"{distance:.1f}m +-{sigma:.1f}m vs threshold {threshold:.1f}m",
                               {"distance_m": round(distance, 2), "sigma_m": round(sigma, 2)})
                self._freeze_or_break(frame, track, rule, zone_id)
            else:
                self._end_condition(frame, track, rule, zone_id)
            return None

        confidence = min(1.0, max(0.0, 1.0 - (distance / max(threshold, 0.1)) * 0.2))
        return self._confirm(frame, track, rule, zone_id, confidence,
                             {"distance_m": round(distance, 2), "sigma_m": round(sigma, 2),
                              "person_px": round(track.person_px, 1)},
                             f"person {distance:.1f} m from an unprotected edge")

    def _eval_person_down(self, frame: Frame, track: Track, rule: RuleSpec) -> Event | None:
        zone_class = rule.zone_class
        zone_id = self._zone_for(track, zone_class) if zone_class else None
        if zone_class and zone_id is None:
            return None
        if track.is_upright():
            self._end_condition(frame, track, rule, zone_id)
            return None
        # Persistence for person-down is expressed as immobility, which we approximate with
        # the confirmation window; the real product also tracks keypoint motion.
        return self._confirm(frame, track, rule, zone_id, 0.8,
                             {"torso_upright": round(track.torso_upright, 2),
                              "person_px": round(track.person_px, 1)},
                             "person not upright and not moving")

    # -- confirmation machinery ---------------------------------------------------------

    def _key(self, rule: RuleSpec, frame: Frame, track: Track, zone: str | None) -> tuple[str, str, str]:
        # Person conditions dedupe per person; zone occupancy dedupes per zone so that
        # "the zone is occupied" does not become one event per person walking through it.
        if rule.kind == "zone_intrusion":
            subject = f"zone:{zone}"
        else:
            subject = track.track_id
        return (rule.id, frame.camera_id, subject)

    def _confirm(
        self,
        frame: Frame,
        track: Track,
        rule: RuleSpec,
        zone: str | None,
        confidence: float,
        metrics: dict[str, Any],
        reason: str,
    ) -> Event | None:
        key = self._key(rule, frame, track, zone)

        # Existing open event for this condition: extend it, do not duplicate it.
        existing_id = self._event_by_key.get(key)
        if existing_id is not None:
            existing = self.events.get(existing_id)
            if existing is not None and existing.is_open:
                existing.last_seen_ts = max(existing.last_seen_ts, frame.ts)
                existing.confidence = max(existing.confidence, confidence)
                cand = self.candidates.get(key)
                if cand is not None:
                    cand.last_positive_ts = frame.ts
                return None
            self._event_by_key.pop(key, None)

        cooldown_until = self._last_cooldown.get(key)
        if cooldown_until is not None and frame.ts < cooldown_until:
            return None

        cand = self.candidates.get(key)
        if cand is None or frame.ts - cand.last_positive_ts > rule.max_gap_s:
            cand = Candidate(
                key=key,
                rule_id=rule.id,
                camera_id=frame.camera_id,
                track_id=key[2],
                zone=zone,
                first_seen_ts=frame.ts,
                last_positive_ts=frame.ts,
                frames=1,
            )
            self.candidates[key] = cand
            return None

        cand.last_positive_ts = frame.ts
        cand.frames += 1

        duration = cand.last_positive_ts - cand.first_seen_ts
        if duration + 1e-9 < rule.persistence_s or cand.frames < rule.min_frames:
            return None

        event = Event(
            rule_id=rule.id,
            rule_version=rule.version,
            camera_id=frame.camera_id,
            severity=rule.severity,
            description=self._describe(rule, reason, zone),
            ts=cand.first_seen_ts,
            confirmed_ts=frame.ts,
            confidence=confidence,
            observability=dict(metrics),
            zone=zone,
            track_id=None if rule.kind == "zone_intrusion" else track.track_id,
            basis=rule.basis,
            evidence=Evidence(
                clip_pre_s=rule.evidence_pre_s,
                clip_post_s=rule.evidence_post_s,
                bbox=track.bbox,
                frame_ts=frame.ts,
            ),
            escalate_after_s=rule.escalate_after_s,
        )
        self.events[event.event_id] = event
        self._event_by_key[key] = event.event_id
        cand.event_id = event.event_id
        self.stats.events_created += 1
        self.stats.per_rule[rule.id] = self.stats.per_rule.get(rule.id, 0) + 1
        return event

    def _end_condition(self, frame: Frame, track: Track, rule: RuleSpec, zone: str | None) -> None:
        """The condition is no longer true. Close the candidate window and start a cooldown."""
        key = self._key(rule, frame, track, zone)
        cand = self.candidates.get(key)
        if cand is None:
            return
        if frame.ts - cand.last_positive_ts <= rule.max_gap_s:
            return  # still within the hysteresis window
        cand.closed_ts = frame.ts
        self._last_cooldown[key] = frame.ts + rule.cooldown_s
        # The event itself stays open until a human closes it. The engine does not close
        # events -- that is an accountability property, not a technical one.
        self.candidates.pop(key, None)

    def _freeze_or_break(self, frame: Frame, track: Track, rule: RuleSpec, zone: str | None) -> None:
        key = self._key(rule, frame, track, zone)
        cand = self.candidates.get(key)
        if cand is not None and frame.ts - cand.last_positive_ts > rule.max_gap_s:
            self._last_cooldown[key] = frame.ts + rule.cooldown_s
            self.candidates.pop(key, None)

    # -- scene / coverage ---------------------------------------------------------------

    def _scene_event(self, frame: Frame) -> list[Event]:
        key = ("system.coverage", frame.camera_id, "scene")
        for event in self.events.values():
            if event.camera_id == frame.camera_id and event.rule_id == "system.coverage" and event.is_open:
                event.last_seen_ts = max(event.last_seen_ts, frame.ts)
                return []
        event = Event(
            rule_id="system.coverage",
            rule_version=1,
            camera_id=frame.camera_id,
            severity=Severity.P2,
            description="Camera not delivering analysable frames -- site is not covered here",
            ts=frame.ts,
            confidence=1.0,
            observability={"notes": list(frame.scene_notes)},
            basis="system",
            escalate_after_s=900.0,
        )
        self.events[event.event_id] = event
        self.stats.events_created += 1
        self.stats.per_rule["system.coverage"] = self.stats.per_rule.get("system.coverage", 0) + 1
        return [event]

    # -- helpers ------------------------------------------------------------------------

    def _suppress(
        self,
        frame: Frame,
        track: Track,
        rule: RuleSpec,
        zone: str | None,
        reason: str,
        detail: str,
        metrics: dict[str, Any],
    ) -> None:
        self.suppressed.append(
            Suppressed(
                ts=frame.ts,
                camera_id=frame.camera_id,
                rule_id=rule.id,
                track_id=track.track_id,
                reason=reason,
                detail=detail,
                person_px=float(metrics.get("person_px", track.person_px)),
                occlusion=float(metrics.get("occlusion", track.occlusion)),
                zone=zone,
            )
        )
        self.stats.suppressed += 1
        self.stats.unknown_reasons[reason] = self.stats.unknown_reasons.get(reason, 0) + 1

    def _record_assessment(self, camera_id: str, result: Assessment) -> None:
        self.stats.assessments += 1
        self._assessments.setdefault(camera_id, []).append(result)

    @staticmethod
    def _is_day(ts: float) -> bool:
        # Real deployments use the site's local solar position; UTC hour is a placeholder.
        hour = (ts // 3600) % 24
        return 6 <= hour < 18

    @staticmethod
    def _describe(rule: RuleSpec, reason: str, zone: str | None) -> str:
        """Observations, not conclusions. See docs/02 section 8."""
        where = f" in zone {zone}" if zone else ""
        return f"{reason}{where} ({rule.kind})"
