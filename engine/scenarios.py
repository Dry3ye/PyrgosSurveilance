"""Synthetic site scenarios.

These exist so the reasoning layer can be exercised and regression-tested without footage, and
so the behaviour that matters -- what the system *declines* to alert on -- can be demonstrated
to a safety team before a single camera is installed.

They are not a substitute for field evaluation (see docs/04). They are a substitute for a demo
that only ever shows true positives.

Timeline convention: ``ts`` is seconds since midnight. The scenarios start at 09:00 so that
shift-based rules evaluate as daytime.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .model import AttributeReading, BBox, Compliance, Frame, Track

FPS = 5.0
START_TS = 9 * 3600.0


@dataclass
class Scenario:
    name: str
    description: str
    frames: list[Frame] = field(default_factory=list)
    expectations: dict[str, object] = field(default_factory=dict)

    @property
    def duration_s(self) -> float:
        return self.frames[-1].ts - self.frames[0].ts if self.frames else 0.0


def _bbox(person_px: float, x: float = 400.0, aspect: float = 0.38) -> BBox:
    w = person_px * aspect
    return BBox(x, 700.0 - person_px, x + w, 700.0)


def person(
    track_id: str,
    camera_id: str,
    person_px: float,
    *,
    helmet: tuple[Compliance, float] | None = None,
    vest: tuple[Compliance, float] | None = None,
    harness: tuple[Compliance, float] | None = None,
    zones: tuple[str, ...] = (),
    occlusion: float = 0.05,
    lux: float = 900.0,
    blur: float = 180.0,
    truncated: bool = False,
    torso_upright: float = 1.0,
    edge_distance_m: float | None = None,
    sigma_m: float = 0.35,
    x: float = 400.0,
) -> Track:
    head_px = person_px * 0.22
    torso_px = person_px * 0.44
    attrs: dict[str, AttributeReading] = {}
    if helmet is not None:
        state, conf = helmet
        attrs["helmet"] = AttributeReading("helmet", state, conf, part_px=head_px)
    if vest is not None:
        state, conf = vest
        attrs["vest"] = AttributeReading("vest", state, conf, part_px=torso_px)
    if harness is not None:
        state, conf = harness
        attrs["harness"] = AttributeReading("harness", state, conf, part_px=torso_px)
    return Track(
        track_id=track_id,
        camera_id=camera_id,
        bbox=_bbox(person_px, x=x),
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


# Calibration per camera, mirroring config/site/example-site.yaml. The synthetic site should agree
# with the shipped site file, or the fixture teaches integrators the wrong numbers.
SITE_SIGMA_M: dict[str, float | None] = {
    "cam-01": 0.21,   # 8-point survey, held-out error
    "cam-02": 0.60,   # too coarse for the 1.5 m edge rule
    "cam-03": None,   # no homography at all
}


def _frames(camera_id: str, t0: float, t1: float, builder, scene_ok: bool = True):
    out: list[Frame] = []
    t = t0
    sigma = SITE_SIGMA_M.get(camera_id, 0.25)
    while t < t1:
        tracks = builder(t)
        out.append(
            Frame(
                camera_id=camera_id,
                ts=t,
                tracks=tracks,
                scene_ok=scene_ok,
                calibration_sigma_m=sigma,
            )
        )
        t += 1.0 / FPS
    return out


# --------------------------------------------------------------------------------------
# Scenario 1: a morning that ends in the incident the whole system exists to prevent
# --------------------------------------------------------------------------------------


def riverside_morning() -> Scenario:
    """One shift on the Riverside Phase 2 site, with true positives and honest abstentions.

    cam-01  level 3 north edge: a worker drifts toward the edge, returns, comes back at the
            edge line (P1), later a second worker without a helmet walks into the crane swing
            radius, and finally a worker goes down in the work-at-height zone. The camera is
            then knocked offline.
    cam-02  level 2 laydown: three near-miss observations that the system must *not* alert on
            (too small, occluded, ambiguous), and one that it must (clear vest absence).
    cam-03  gate 2: a legacy 720p camera with no homography -- zone rules work, metric rules
            correctly return UNKNOWN.
    """
    frames: list[Frame] = []
    t0 = START_TS

    # -- cam-01: level 3 north ------------------------------------------------------------
    def cam01(t: float) -> list[Track]:
        local = t - t0
        tracks: list[Track] = []

        # W1: safe at 3.5 m, then drifts to 1.2 m (P2), then to 0.4 m (P1), then leaves.
        if 0 <= local < 300:
            if local < 60:
                dist, helmet = 3.5, (Compliance.COMPLIANT, 0.94)
            elif local < 100:
                dist, helmet = 1.2, (Compliance.COMPLIANT, 0.93)
            elif local < 260:
                dist, helmet = 0.4, (Compliance.COMPLIANT, 0.95)
            else:
                dist, helmet = 4.0, (Compliance.COMPLIANT, 0.94)
            tracks.append(
                person("w1", "cam-01", 190, helmet=helmet, zones=("z-l3-north-edge",),
                       edge_distance_m=dist, x=430)
            )

        # W2: no helmet in a head-protection zone, then walks into the crane swing radius.
        #
        # One track, whose zone membership changes -- not a second track with the same id. The
        # earlier version appended w2 twice for 340-420 s, which the engine tolerated because its
        # dedupe key is (rule, track, zone) and the two copies agreed; but it double-counted every
        # assessment and violated the one-track-per-person invariant. The observation-stream
        # validator caught it (`tools/ingest.py validate`: "duplicate track id 'w2' in one frame").
        if 200 <= local < 420:
            in_swing = 340 <= local < 420
            zones = ("z-l3-north-edge", "z-crane-swing") if in_swing else ("z-l3-north-edge",)
            tracks.append(
                person("w2", "cam-01", 150, helmet=(Compliance.NON_COMPLIANT, 0.91),
                       zones=zones, edge_distance_m=3.0, x=760 if in_swing else 700)
            )

        # W3: partially occluded by a rebar bundle -- helmet claim is not assertable.
        if 430 <= local < 470:
            tracks.append(
                person("w3", "cam-01", 140, helmet=(Compliance.NON_COMPLIANT, 0.88),
                       zones=("z-l3-north-edge",), occlusion=0.55, edge_distance_m=3.2, x=520)
            )

        # W4: goes down inside the work-at-height zone.
        if 500 <= local < 600:
            down = local >= 510
            tracks.append(
                person("w4", "cam-01", 150 if not down else 60,
                       helmet=(Compliance.COMPLIANT, 0.9),
                       zones=("z-l3-north-edge",),
                       torso_upright=0.15 if down else 1.0,
                       edge_distance_m=3.4, x=610)
            )
        return tracks

    frames += _frames("cam-01", t0, t0 + 620, cam01)

    # Camera knocked / feed lost at 620 s: no frames at all, then a frozen scene flag.
    frames.append(
        Frame(camera_id="cam-01", ts=t0 + 700, tracks=[], scene_ok=False,
              calibration_sigma_m=SITE_SIGMA_M["cam-01"],
              scene_notes=("no_frames_for_78s",))
    )

    # -- cam-02: level 2 laydown -----------------------------------------------------------
    def cam02(t: float) -> list[Track]:
        local = t - t0
        tracks: list[Track] = []

        # W5: 45 px tall at the far end of the laydown -- helmet region is 10 px.
        if 40 <= local < 200:
            tracks.append(
                person("w5", "cam-02", 45, helmet=(Compliance.NON_COMPLIANT, 0.83),
                       zones=("z-l2-laydown",), x=300)
            )

        # W6: clearly visible, no vest (should alert).
        if 120 <= local < 260:
            tracks.append(
                person("w6", "cam-02", 205, helmet=(Compliance.COMPLIANT, 0.92),
                       vest=(Compliance.NON_COMPLIANT, 0.9), zones=("z-l2-laydown",), x=520)
            )

        # W7: vest claim at 0.62 confidence, on an occluded torso -- ambiguous, must abstain.
        if 260 <= local < 400:
            tracks.append(
                person("w7", "cam-02", 180, helmet=(Compliance.COMPLIANT, 0.9),
                       vest=(Compliance.NON_COMPLIANT, 0.62), zones=("z-l2-laydown",),
                       occlusion=0.45, x=560)
            )

        # W10: fully visible, but the classifier is only 62% sure the vest is absent.
        # The gate passes; the confidence does not. Declining here is the whole point.
        if 520 <= local < 580:
            tracks.append(
                person("w10", "cam-02", 220, helmet=(Compliance.COMPLIANT, 0.93),
                       vest=(Compliance.NON_COMPLIANT, 0.62), zones=("z-l2-laydown",), x=480)
            )

        # W8: clipped by the frame edge -- cannot claim either way.
        if 420 <= local < 500:
            tracks.append(
                person("w8", "cam-02", 170, helmet=(Compliance.NON_COMPLIANT, 0.9),
                       zones=("z-l2-laydown",), truncated=True, x=20)
            )
        return tracks

    frames += _frames("cam-02", t0, t0 + 620, cam02)

    # -- cam-03: gate 2 --------------------------------------------------------------------
    def cam03(t: float) -> list[Track]:
        local = t - t0
        tracks: list[Track] = []
        # W9: inside the gate interface exclusion zone (zone rule works without homography).
        if 300 <= local < 360:
            tracks.append(
                person("w9", "cam-03", 160, vest=(Compliance.COMPLIANT, 0.88),
                       zones=("z-gate2-interface",), x=380)
            )
        return tracks

    frames += _frames("cam-03", t0, t0 + 620, cam03)

    frames.sort(key=lambda f: (f.ts, f.camera_id))

    return Scenario(
        name="riverside-morning",
        description=(
            "One 10-minute window on a pilot site: two genuine PPE observations, a tiered "
            "edge-proximity sequence, an exclusion intrusion, a person-down, four observations "
            "the system must abstain on, and a camera failure."
        ),
        frames=frames,
        expectations={
            "alerts": {
                "fall.edge.proximity": 1,
                "ppe.helmet.absent_in_zone": 1,
                "zone.exclusion.intrusion": 2,
                "person.down.no_motion": 1,
                "ppe.vest.absent_in_zone": 1,
                "system.coverage": 1,
            },
            "must_abstain_reasons": {
                "too_small_person",
                "occluded",
                "absent_low_confidence",
                "truncated",
                "within_error_band",
            },
            "coverage_event_cameras": {"cam-01"},
        },
    )


# --------------------------------------------------------------------------------------
# Scenario 2: the quiet site -- the system must stay silent
# --------------------------------------------------------------------------------------


def quiet_site() -> Scenario:
    """Compliant site, no hazards. Any alert here is a defect.

    This is the scenario a vendor demo never shows and every customer wants: proof that the
    system can be silent when nothing is wrong.
    """
    frames: list[Frame] = []
    t0 = START_TS

    def cam01(t: float) -> list[Track]:
        local = t - t0
        out: list[Track] = []
        # Three compliant workers moving around the edge zone at safe distances.
        for i, (tid, dist, x) in enumerate(
            [("a", 3.2, 380.0), ("b", 4.6, 520.0), ("c", 2.9, 660.0)]
        ):
            if (local // 120) % 3 != i:
                out.append(
                    person(tid, "cam-01", 170, helmet=(Compliance.COMPLIANT, 0.93),
                           zones=("z-l3-north-edge",), edge_distance_m=dist, x=x)
                )
        return out

    frames += _frames("cam-01", t0, t0 + 480, cam01)

    def cam02(t: float) -> list[Track]:
        return [
            person("d", "cam-02", 210, helmet=(Compliance.COMPLIANT, 0.95),
                   vest=(Compliance.COMPLIANT, 0.92), zones=("z-l2-laydown",), x=500)
        ]

    frames += _frames("cam-02", t0, t0 + 480, cam02)
    frames.sort(key=lambda f: (f.ts, f.camera_id))

    return Scenario(
        name="quiet-site",
        description="Four compliant workers over eight minutes. Expected output: nothing at all.",
        frames=frames,
        expectations={"alerts": {}, "must_abstain_reasons": set(), "coverage_event_cameras": set()},
    )


SCENARIOS = {
    "riverside-morning": riverside_morning,
    "quiet-site": quiet_site,
}
