"""Behavioural tests for the reasoning layer.

These are the executable form of the design documents. Each test names the claim it protects;
if a future change breaks the claim, the test fails and the docs are wrong.

Run: python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.compliance import (  # noqa: E402
    ASSERT_ABSENT,
    ENVELOPES,
    assess,
    check_observability,
    coverage,
)
from engine.engine import Engine, ZoneRegistry, ZoneSpec  # noqa: E402
from engine.model import (  # noqa: E402
    AttributeReading,
    BBox,
    Compliance,
    DismissReason,
    EventStatus,
    Frame,
    Severity,
    Track,
)
from engine.rules import RuleConfigError, RuleSet, from_mapping, load_rules  # noqa: E402
from engine.runner import run_frames  # noqa: E402
from engine.scenarios import FPS, START_TS, quiet_site, riverside_morning  # noqa: E402
from engine.site import audit_site, load_site  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RULES_PATH = os.path.join(ROOT, "config", "rules", "mvp.yaml")
SITE_PATH = os.path.join(ROOT, "config", "site", "example-site.yaml")


# --------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------


def zone_registry(*specs: tuple[str, tuple[str, ...]]) -> ZoneRegistry:
    return ZoneRegistry(ZoneSpec(zone_id=z, name=z, classes=classes) for z, classes in specs)


def track(
    *,
    person_px: float = 160.0,
    helmet: tuple[Compliance, float] | None = None,
    vest: tuple[Compliance, float] | None = None,
    zones: tuple[str, ...] = ("z-head",),
    occlusion: float = 0.0,
    blur: float = 180.0,
    lux: float = 900.0,
    truncated: bool = False,
    torso_upright: float = 1.0,
    edge_distance_m: float | None = None,
    sigma_m: float = 0.3,
    track_id: str = "t1",
    camera_id: str = "cam-x",
) -> Track:
    attrs = {}
    if helmet is not None:
        attrs["helmet"] = AttributeReading("helmet", helmet[0], helmet[1], part_px=person_px * 0.22)
    if vest is not None:
        attrs["vest"] = AttributeReading("vest", vest[0], vest[1], part_px=person_px * 0.44)
    return Track(
        track_id=track_id,
        camera_id=camera_id,
        bbox=BBox(100, 100, 100 + person_px * 0.38, 100 + person_px),
        attributes=attrs,
        zones=zones,
        occlusion=occlusion,
        blur=blur,
        lux=lux,
        truncated=truncated,
        torso_upright=torso_upright,
        edge_distance_m=edge_distance_m,
        world_sigma_m=sigma_m if edge_distance_m is not None else None,
    )


def helmet_rule(**overrides):
    payload = {
        "id": "test.helmet",
        "version": 1,
        "kind": "ppe_absent",
        "severity": "P2",
        "description": "test helmet rule",
        "zone_class": "head_protection_required",
        "attribute": "helmet",
        "persistence_s": 2.0,
        "min_frames": 4,
        "max_gap_s": 0.6,
        "cooldown_s": 60,
    }
    payload.update(overrides)
    return from_mapping(payload)


def feed(engine: Engine, tracks_per_frame, frames: int, camera: str = "cam-x", start: float = START_TS, dt: float = 0.2):
    """Feed a sequence of frames; ``tracks_per_frame`` is either a list or a callable(i) -> list."""
    created = []
    for i in range(frames):
        tracks = tracks_per_frame(i) if callable(tracks_per_frame) else tracks_per_frame
        frame = Frame(camera_id=camera, ts=start + i * dt, tracks=list(tracks))
        created.extend(engine.tick(frame))
    return created


# --------------------------------------------------------------------------------------
# Three-valued logic: the central claim
# --------------------------------------------------------------------------------------


class TestThreeValuedLogic(unittest.TestCase):
    """claim: uncertainty is never converted into an accusation."""

    def test_confident_absence_is_a_violation(self):
        t = track(helmet=(Compliance.NON_COMPLIANT, 0.95))
        result = assess(t, "helmet")
        self.assertIs(result.state, Compliance.NON_COMPLIANT)

    def test_low_confidence_absence_is_unknown_not_a_violation(self):
        t = track(helmet=(Compliance.NON_COMPLIANT, ASSERT_ABSENT - 0.05))
        result = assess(t, "helmet")
        self.assertIs(result.state, Compliance.UNKNOWN)
        self.assertEqual(result.reason, "absent_low_confidence")

    def test_occluded_subject_cannot_be_accused(self):
        t = track(helmet=(Compliance.NON_COMPLIANT, 0.99), occlusion=0.6)
        result = assess(t, "helmet")
        self.assertIs(result.state, Compliance.UNKNOWN)
        self.assertEqual(result.reason, "occluded")

    def test_small_subject_cannot_be_accused(self):
        t = track(person_px=40, helmet=(Compliance.NON_COMPLIANT, 0.99))
        self.assertIs(assess(t, "helmet").state, Compliance.UNKNOWN)

    def test_truncated_subject_cannot_be_accused(self):
        t = track(helmet=(Compliance.NON_COMPLIANT, 0.99), truncated=True)
        self.assertEqual(assess(t, "helmet").reason, "truncated")

    def test_dark_scene_cannot_be_accused(self):
        t = track(helmet=(Compliance.NON_COMPLIANT, 0.99), lux=10.0)
        self.assertEqual(assess(t, "helmet").reason, "too_dark")

    def test_motion_blur_cannot_be_accused(self):
        t = track(helmet=(Compliance.NON_COMPLIANT, 0.99), blur=20.0)
        self.assertEqual(assess(t, "helmet").reason, "motion_blur")

    def test_missing_reading_is_unknown(self):
        t = track(helmet=None)
        result = assess(t, "helmet")
        self.assertIs(result.state, Compliance.UNKNOWN)
        self.assertEqual(result.reason, "no_reading")

    def test_attribute_without_envelope_is_unknown(self):
        t = track()
        result = assess(t, "respirator")
        self.assertIs(result.state, Compliance.UNKNOWN)
        self.assertEqual(result.reason, "no_envelope")

    def test_unknown_never_raises_an_alert(self):
        engine = Engine(RuleSet([helmet_rule()]), zone_registry(("z-head", ("head_protection_required",))))
        t = track(helmet=(Compliance.NON_COMPLIANT, 0.99), occlusion=0.8)
        created = feed(engine, [t], frames=40)
        self.assertEqual(created, [])
        self.assertEqual(engine.stats.events_created, 0)
        self.assertGreater(engine.stats.suppressed, 0)

    def test_coverage_reports_abstention(self):
        results = [
            assess(track(helmet=(Compliance.COMPLIANT, 0.9)), "helmet"),
            assess(track(helmet=(Compliance.NON_COMPLIANT, 0.95)), "helmet"),
            assess(track(helmet=(Compliance.NON_COMPLIANT, 0.95), occlusion=0.9), "helmet"),
        ]
        report = coverage(results)
        self.assertEqual(report["total"], 3)
        self.assertEqual(report["classifiable"], 2)
        self.assertAlmostEqual(report["coverage"], 2 / 3, places=3)
        self.assertIn("occluded", report["by_reason"])


# --------------------------------------------------------------------------------------
# Persistence, dedupe, cooldown
# --------------------------------------------------------------------------------------


class TestPersistenceAndDedupe(unittest.TestCase):
    """claim: one sustained condition produces one alert, after it has actually persisted."""

    def setUp(self):
        self.engine = Engine(RuleSet([helmet_rule()]), zone_registry(("z-head", ("head_protection_required",))))
        self.violation = track(helmet=(Compliance.NON_COMPLIANT, 0.95))

    def test_no_alert_before_persistence_window(self):
        created = feed(self.engine, [self.violation], frames=5, dt=0.2)  # 0.8 s < 2.0 s
        self.assertEqual(created, [])

    def test_alert_after_persistence_window(self):
        created = feed(self.engine, [self.violation], frames=15, dt=0.2)  # 2.8 s
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].rule_id, "test.helmet")

    def test_sustained_condition_is_one_event_not_many(self):
        feed(self.engine, [self.violation], frames=100, dt=0.2)  # 20 s, well past cooldown
        self.assertEqual(self.engine.stats.events_created, 1)
        event = list(self.engine.events.values())[0]
        self.assertGreater(event.age_s, 15.0)  # duration is captured, not repeated

    def test_short_gap_does_not_break_persistence(self):
        def flaky(i):
            return [] if 5 <= i < 7 else [self.violation]  # 0.4 s gap < max_gap_s 0.6

        created = feed(self.engine, flaky, frames=20, dt=0.2)
        self.assertEqual(len(created), 1)

    def test_long_gap_breaks_persistence(self):
        # 8 frames (1.6 s) at 5 fps, then a 2.4 s gap longer than max_gap_s: the run is void.
        def interrupted(i):
            return [] if 8 <= i < 20 else [self.violation]

        created = feed(self.engine, interrupted, frames=20, dt=0.2)
        self.assertEqual(created, [])

    def test_persistence_restarts_after_a_break(self):
        def interrupted(i):
            return [] if 8 <= i < 20 else [self.violation]

        created = feed(self.engine, interrupted, frames=40, dt=0.2)
        self.assertEqual(len(created), 1)
        # the event starts at the second run, not the first
        self.assertGreaterEqual(created[0].ts, START_TS + 20 * 0.2)

    def test_compliance_ends_the_condition_and_starts_cooldown(self):
        engine = self.engine
        feed(engine, [self.violation], frames=15, dt=0.2)
        self.assertEqual(engine.stats.events_created, 1)
        compliant = track(helmet=(Compliance.COMPLIANT, 0.95))
        feed(engine, [compliant], frames=10, dt=0.2, start=START_TS + 10)
        # condition returns immediately, but we are inside the cooldown
        feed(engine, [self.violation], frames=20, dt=0.2, start=START_TS + 40)
        self.assertEqual(engine.stats.events_created, 1)

    def test_new_event_after_cooldown_expires(self):
        engine = Engine(
            RuleSet([helmet_rule(cooldown_s=5)]), zone_registry(("z-head", ("head_protection_required",)))
        )
        feed(engine, [self.violation], frames=15, dt=0.2)
        self.assertEqual(engine.stats.events_created, 1)
        # close it, wait past the cooldown, and let the condition recur
        eid = list(engine.events)[0]
        engine.close_event(eid, "supervisor", START_TS + 20, "corrected")
        feed(engine, [self.violation], frames=60, dt=0.2, start=START_TS + 60)
        self.assertEqual(engine.stats.events_created, 2)

    def test_rule_outside_its_zone_never_fires(self):
        t = track(helmet=(Compliance.NON_COMPLIANT, 0.95), zones=("z-other",))
        created = feed(self.engine, [t], frames=50)
        self.assertEqual(created, [])


# --------------------------------------------------------------------------------------
# Geometry: distance is a distribution, not a number
# --------------------------------------------------------------------------------------


class TestGeometricAssertion(unittest.TestCase):
    """claim: a metric rule abstains when the threshold sits inside the error band."""

    def setUp(self):
        self.rule = from_mapping(
            {
                "id": "test.edge",
                "version": 1,
                "kind": "edge_proximity",
                "severity": "P2",
                "description": "edge",
                "zone_class": "leading_edge",
                "max_distance_m": 1.5,
                "max_sigma_m": 0.5,
                "persistence_s": 1.0,
                "min_frames": 3,
                "max_gap_s": 0.6,
            }
        )
        self.zones = zone_registry(("z-edge", ("leading_edge",)))

    def _run(self, distance, sigma, frames=12):
        engine = Engine(RuleSet([self.rule]), self.zones)
        t = track(zones=("z-edge",), edge_distance_m=distance, sigma_m=sigma)
        created = feed(engine, [t], frames=frames)
        return engine, created

    def test_clearly_inside_threshold_asserts(self):
        engine, created = self._run(distance=0.5, sigma=0.25)
        self.assertEqual(len(created), 1)

    def test_clearly_outside_threshold_is_silent(self):
        engine, created = self._run(distance=4.0, sigma=0.25)
        self.assertEqual(created, [])
        self.assertEqual(engine.stats.suppressed, 0)

    def test_inside_error_band_abstains(self):
        engine, created = self._run(distance=1.4, sigma=0.3)  # 1.4 + 0.3 > 1.5
        self.assertEqual(created, [])
        self.assertIn("within_error_band", engine.stats.unknown_reasons)

    def test_asymmetric_error_does_not_favour_alarm(self):
        # 1.4 m with 0.3 m sigma: the near bound is 1.1 m (inside) but we require the far
        # bound to be inside, because a wrong alarm costs trust and a late one costs time.
        engine, created = self._run(distance=1.4, sigma=0.3)
        self.assertEqual(created, [])

    def test_coarse_calibration_disables_metric_rules(self):
        engine, created = self._run(distance=0.3, sigma=0.9)
        self.assertEqual(created, [])
        self.assertIn("calibration_too_coarse", engine.stats.unknown_reasons)

    def test_missing_geometry_abstains(self):
        engine = Engine(RuleSet([self.rule]), self.zones)
        t = track(zones=("z-edge",), edge_distance_m=None)
        created = feed(engine, [t], frames=10)
        self.assertEqual(created, [])
        self.assertIn("no_geometry", engine.stats.unknown_reasons)


# --------------------------------------------------------------------------------------
# Alert lifecycle and accountability
# --------------------------------------------------------------------------------------


class TestEventLifecycle(unittest.TestCase):
    """claim: every alert ends in a recorded disposition, and an ignored P1 escalates."""

    def setUp(self):
        self.engine = Engine(RuleSet([helmet_rule()]), zone_registry(("z-head", ("head_protection_required",))))
        feed(self.engine, [track(helmet=(Compliance.NON_COMPLIANT, 0.95))], frames=15)
        self.event = list(self.engine.events.values())[0]

    def test_event_starts_open_with_audit_entry(self):
        self.assertIs(self.event.status, EventStatus.OPEN)
        self.assertEqual(self.event.audit[0].action, "created")

    def test_full_disposition_chain_is_recorded(self):
        eid = self.event.event_id
        self.engine.acknowledge_event(eid, "sup-1", START_TS + 10)
        self.engine.action_event(eid, "sup-1", START_TS + 40, "worker given a helmet")
        self.engine.close_event(eid, "sup-1", START_TS + 60, "verified")
        actions = [a.action for a in self.event.audit]
        self.assertEqual(actions, ["created", "acknowledged", "action_taken", "closed"])
        self.assertIs(self.event.status, EventStatus.CLOSED)
        self.assertFalse(self.event.is_open)

    def test_dismissal_requires_a_reason_code(self):
        eid = self.event.event_id
        self.engine.dismiss_event(eid, "sup-1", START_TS + 10, DismissReason.FALSE_POSITIVE_OCCLUSION, "rebar")
        self.assertEqual(self.event.dismiss_reason, "false_positive_occlusion")
        self.assertIs(self.event.status, EventStatus.DISMISSED)

    def test_cannot_acknowledge_a_closed_event(self):
        eid = self.event.event_id
        self.engine.close_event(eid, "sup-1", START_TS + 30)
        with self.assertRaises(ValueError):
            self.engine.acknowledge_event(eid, "sup-2", START_TS + 40)

    def test_unacknowledged_event_escalates_after_sla(self):
        self.assertFalse(self.event.escalated)
        self.engine.escalate_due(START_TS + 10)
        self.assertFalse(self.event.escalated)
        escalated = self.engine.escalate_due(self.event.ts + (self.event.escalate_after_s or 0) + 1)
        self.assertEqual(len(escalated), 1)
        self.assertTrue(self.event.escalated)
        self.assertIn("escalated", [a.action for a in self.event.audit])

    def test_acknowledged_event_does_not_escalate(self):
        self.engine.acknowledge_event(self.event.event_id, "sup-1", START_TS + 5)
        self.engine.escalate_due(self.event.ts + 10_000)
        self.assertFalse(self.event.escalated)

    def test_serialisation_carries_evidence_and_audit(self):
        payload = self.event.to_dict()
        for key in ("event_id", "rule_id", "severity", "confidence", "observability", "evidence", "audit"):
            self.assertIn(key, payload)
        self.assertIsNotNone(payload["evidence"]["bbox"])


# --------------------------------------------------------------------------------------
# Coverage gaps
# --------------------------------------------------------------------------------------


class TestCoverageGap(unittest.TestCase):
    """claim: a blind camera is an alert, not an absence of alerts."""

    def test_scene_failure_raises_a_coverage_event(self):
        engine = Engine(RuleSet([helmet_rule()]), ZoneRegistry())
        created = engine.tick(Frame(camera_id="cam-1", ts=START_TS, tracks=[], scene_ok=False))
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].rule_id, "system.coverage")
        self.assertIs(created[0].severity, Severity.P2)

    def test_repeat_scene_failures_do_not_spam(self):
        engine = Engine(RuleSet([helmet_rule()]), ZoneRegistry())
        for i in range(20):
            engine.tick(Frame(camera_id="cam-1", ts=START_TS + i, tracks=[], scene_ok=False))
        self.assertEqual(engine.stats.events_created, 1)

    def test_coverage_events_are_deduplicated_per_camera(self):
        engine = Engine(RuleSet([helmet_rule()]), ZoneRegistry())
        engine.tick(Frame(camera_id="cam-1", ts=START_TS, tracks=[], scene_ok=False))
        engine.tick(Frame(camera_id="cam-2", ts=START_TS, tracks=[], scene_ok=False))
        self.assertEqual(engine.stats.events_created, 2)


# --------------------------------------------------------------------------------------
# Rules as data
# --------------------------------------------------------------------------------------


class TestRuleValidation(unittest.TestCase):
    """claim: a misconfigured rule fails loudly at load time instead of silently never firing."""

    def test_rejects_unknown_field(self):
        with self.assertRaises(RuleConfigError):
            from_mapping(
                {
                    "id": "x",
                    "version": 1,
                    "kind": "ppe_absent",
                    "severity": "P2",
                    "description": "d",
                    "zone_class": "z",
                    "attribute": "helmet",
                    "persistence_seconds": 3,  # typo
                }
            )

    def test_rejects_ppe_rule_without_attribute(self):
        with self.assertRaises(RuleConfigError):
            from_mapping(
                {
                    "id": "x",
                    "version": 1,
                    "kind": "ppe_absent",
                    "severity": "P2",
                    "description": "d",
                    "zone_class": "z",
                }
            )

    def test_rejects_sitewide_zone_scope(self):
        with self.assertRaises(RuleConfigError):
            from_mapping(
                {
                    "id": "x",
                    "version": 1,
                    "kind": "zone_intrusion",
                    "severity": "P2",
                    "description": "d",
                    "zone_class": "all",
                }
            )

    def test_rejects_slow_p1(self):
        with self.assertRaises(RuleConfigError):
            from_mapping(
                {
                    "id": "x",
                    "version": 1,
                    "kind": "zone_intrusion",
                    "severity": "P1",
                    "description": "d",
                    "zone_class": "exclusion",
                    "persistence_s": 8.0,
                }
            )

    def test_person_down_is_allowed_to_be_slow(self):
        spec = from_mapping(
            {
                "id": "x",
                "version": 1,
                "kind": "person_down",
                "severity": "P1",
                "description": "d",
                "zone_class": "work_at_height",
                "persistence_s": 30.0,
                "min_frames": 15,
            }
        )
        self.assertEqual(spec.severity, Severity.P1)

    def test_rejects_threshold_inside_noise(self):
        with self.assertRaises(RuleConfigError):
            from_mapping(
                {
                    "id": "x",
                    "version": 1,
                    "kind": "edge_proximity",
                    "severity": "P2",
                    "description": "d",
                    "zone_class": "leading_edge",
                    "max_distance_m": 0.5,
                    "max_sigma_m": 0.8,
                }
            )

    def test_rejects_duplicate_ids(self):
        spec = helmet_rule()
        with self.assertRaises(RuleConfigError):
            RuleSet([spec, spec])


# --------------------------------------------------------------------------------------
# Real configuration and end-to-end scenarios
# --------------------------------------------------------------------------------------


class TestShippedConfiguration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = load_rules(RULES_PATH)
        cls.site = load_site(SITE_PATH)

    def test_rules_load_and_validate(self):
        self.assertGreaterEqual(len(self.rules), 5)
        self.assertEqual(len(self.rules.enabled()), len(self.rules) - 1)  # harness is disabled

    def test_every_enabled_rule_is_cited_or_site_scoped(self):
        for rule in self.rules.enabled():
            self.assertIn(rule.basis, {"standard", "site_policy", "system"})
            self.assertTrue(rule.notes.strip(), f"{rule.id} has no reviewer note")

    def test_site_audit_is_clean_apart_from_known_informational_findings(self):
        findings = audit_site(self.site, self.rules)
        errors = [f for f in findings if f["level"] == "error"]
        self.assertEqual(errors, [], f"configuration errors: {errors}")

    def test_high_vis_rule_is_labelled_as_site_policy(self):
        # There is no general federal high-vis requirement; getting this wrong is a credibility bug.
        rule = self.rules.by_id("ppe.vest.absent_in_zone")
        self.assertEqual(rule.basis, "site_policy")

    def test_person_down_is_not_attributed_to_a_standard(self):
        rule = self.rules.by_id("person.down.no_motion")
        self.assertEqual(rule.basis, "system")
        self.assertEqual(rule.severity, Severity.P1)


class TestScenarios(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = load_rules(RULES_PATH)
        cls.site = load_site(SITE_PATH)

    def _run(self, builder):
        scenario = builder()
        engine = Engine(self.rules, self.site.registry)
        return scenario, run_frames(engine, scenario.frames)

    def test_riverside_scenario_produces_exactly_the_expected_alerts(self):
        scenario, result = self._run(riverside_morning)
        self.assertEqual(result.alerts_by_rule, scenario.expectations["alerts"])

    def test_riverside_scenario_abstains_for_the_expected_reasons(self):
        scenario, result = self._run(riverside_morning)
        self.assertTrue(
            scenario.expectations["must_abstain_reasons"] <= set(result.suppressed_by_reason),
            f"missing abstention reasons: {scenario.expectations['must_abstain_reasons'] - set(result.suppressed_by_reason)}",
        )

    def test_quiet_site_raises_nothing(self):
        scenario, result = self._run(quiet_site)
        self.assertEqual(result.alerts_by_rule, {})
        self.assertEqual(result.suppressed_by_reason, {})

    def test_poor_camera_coverage_is_visible_not_hidden(self):
        _, result = self._run(riverside_morning)
        cam02 = result.coverage["cam-02"]
        self.assertLess(cam02["coverage"], 0.6, "cam-02 should fail the coverage gate")
        self.assertIn("too_small_person", cam02["by_reason"])

    def test_good_camera_passes_the_coverage_gate(self):
        _, result = self._run(riverside_morning)
        self.assertGreaterEqual(result.coverage["cam-01"]["coverage"], 0.6)

    def test_confirmation_never_exceeds_the_configured_persistence_window(self):
        # Latency is dominated by the persistence window, which is a deliberate product choice.
        # The invariant is that nothing else adds delay: confirmation happens within one
        # analysis tick of the window elapsing.
        scenario, result = self._run(riverside_morning)
        rules = self.rules
        for event in result.events:
            if event.rule_id == "system.coverage":
                continue
            spec = rules.by_id(event.rule_id)
            latency = (event.confirmed_ts or event.ts) - event.ts
            self.assertLessEqual(
                latency, spec.persistence_s + (1.0 / FPS) + 1e-6,
                f"{event.rule_id} confirmed in {latency:.1f}s vs window {spec.persistence_s}s",
            )

    def test_alert_load_is_within_the_design_budget(self):
        _, result = self._run(riverside_morning)
        p12 = [e for e in result.events if e.severity in (Severity.P1, Severity.P2)]
        # 10 minutes on 3 cameras; budget is 5 per camera-shift, so this is a sanity bound only
        self.assertLessEqual(len(p12), 15)


if __name__ == "__main__":
    unittest.main(verbosity=2)
