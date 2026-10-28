"""Site configuration: cameras, calibration state and zones.

The site file is where vision meets safety management. Keeping it as data means that changing
which zones require hard hats is a reviewed config change, not a deployment.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .engine import ZoneRegistry, ZoneSpec
from .geometry import DegenerateCalibration, apply_homography
from .miniyaml import load_file


class SiteConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Calibration:
    """How much a camera's ground-plane mapping can be trusted.

    ``sigma_m`` is the measured error from ``tools/calibrate.py``, not an assumed one. A camera
    may declare a homography without a matrix (installed by a third party); it may not declare
    a matrix that is not 3x3.
    """

    has_homography: bool = False
    sigma_m: float | None = None
    homography: tuple[tuple[float, float, float], ...] | None = None

    @property
    def metric_rules_allowed(self) -> bool:
        return self.has_homography and self.sigma_m is not None

    def image_to_ground(self, x: float, y: float) -> tuple[float, float]:
        if self.homography is None:
            raise ValueError("camera has no homography matrix")
        return apply_homography([list(row) for row in self.homography], x, y)


@dataclass(frozen=True)
class CameraSpec:
    id: str
    name: str
    resolution: str = "1920x1080"
    fps: int = 15
    mounting_height_m: float = 4.0
    purpose: str = ""
    calibration: Calibration = field(default_factory=Calibration)
    grade: str = "B"
    notes: str = ""

    @property
    def height_px(self) -> int:
        try:
            return int(self.resolution.lower().split("x")[1])
        except (IndexError, ValueError):
            return 1080


@dataclass
class Site:
    id: str
    name: str
    cameras: list[CameraSpec]
    zones: list[ZoneSpec]
    timezone: str = "UTC"
    raw_zones: list[dict[str, Any]] = field(default_factory=list)

    @property
    def registry(self) -> ZoneRegistry:
        return ZoneRegistry(self.zones)

    def camera(self, camera_id: str) -> CameraSpec | None:
        for cam in self.cameras:
            if cam.id == camera_id:
                return cam
        return None

    def zone_policies(self) -> dict[str, str]:
        return {z["id"]: z.get("policy", "") for z in self.raw_zones if "id" in z}


def _parse_homography(camera_id: object, raw: object):
    """Accept a 3x3 numeric matrix, reject anything else with a useful message."""
    if raw is None:
        return None
    try:
        rows = [[float(v) for v in row] for row in raw]  # type: ignore[union-attr]
    except (TypeError, ValueError):
        raise SiteConfigError(f"camera {camera_id}: homography must be a 3x3 numeric matrix")
    if len(rows) != 3 or any(len(row) != 3 for row in rows):
        raise SiteConfigError(f"camera {camera_id}: homography must be 3 rows of 3 numbers")
    return tuple(tuple(row) for row in rows)


def load_site(path: str) -> Site:
    data = load_file(path)
    site = data.get("site") or {}
    if not site.get("id"):
        raise SiteConfigError("site.id is required")

    cameras: list[CameraSpec] = []
    for raw in data.get("cameras") or []:
        if "id" not in raw:
            raise SiteConfigError("every camera needs an id")
        cal_raw = raw.get("calibration") or {}
        matrix = _parse_homography(raw.get("id"), cal_raw.get("homography"))
        calibration = Calibration(
            has_homography=bool(cal_raw.get("has_homography", matrix is not None)),
            sigma_m=cal_raw.get("sigma_m"),
            homography=matrix,
        )
        if calibration.has_homography and calibration.sigma_m is None:
            raise SiteConfigError(
                f"camera {raw['id']}: has_homography is true but no sigma_m was given -- an "
                "unquantified calibration error cannot be used for metric rules"
            )
        cameras.append(
            CameraSpec(
                id=str(raw["id"]),
                name=str(raw.get("name", raw["id"])),
                resolution=str(raw.get("resolution", "1920x1080")),
                fps=int(raw.get("fps", 15)),
                mounting_height_m=float(raw.get("mounting_height_m", 4.0)),
                purpose=str(raw.get("purpose", "")),
                calibration=calibration,
                grade=str(raw.get("grade", "B")),
                notes=str(raw.get("notes", "")),
            )
        )

    zones: list[ZoneSpec] = []
    raw_zones = data.get("zones") or []
    for raw in raw_zones:
        if "id" not in raw:
            raise SiteConfigError("every zone needs an id")
        classes = raw.get("classes") or []
        if not classes:
            raise SiteConfigError(f"zone {raw['id']} has no classes -- it can never match a rule")
        zones.append(
            ZoneSpec(
                zone_id=str(raw["id"]),
                name=str(raw.get("name", raw["id"])),
                classes=tuple(str(c) for c in classes),
                camera_ids=tuple(str(c) for c in (raw.get("cameras") or [])),
            )
        )

    known = {c.id for c in cameras}
    for zone in zones:
        for cam_id in zone.camera_ids:
            if cam_id not in known:
                raise SiteConfigError(f"zone {zone.zone_id} references unknown camera {cam_id}")

    return Site(
        id=str(site["id"]),
        name=str(site.get("name", site["id"])),
        cameras=cameras,
        zones=zones,
        timezone=str(site.get("timezone", "UTC")),
        raw_zones=raw_zones,
    )


def audit_site(site: Site, rules) -> list[dict[str, str]]:
    """Static checks that catch the configuration mistakes people actually make.

    Run this in CI and at commissioning. Every finding here has caused a silent no-alert or a
    nuisance-alert storm in a real deployment.
    """
    findings: list[dict[str, str]] = []
    registry = site.registry

    def add(level: str, subject: str, message: str) -> None:
        findings.append({"level": level, "subject": subject, "message": message})

    if not site.cameras:
        add("error", "site", "no cameras configured")

    purposes = {c.id: c.purpose for c in site.cameras}
    for cam in site.cameras:
        if not cam.purpose.strip():
            add("warning", cam.id, "no documented purpose -- required for the DPIA record")
        if not cam.calibration.metric_rules_allowed:
            add(
                "info",
                cam.id,
                "no usable homography: metric rules (edge proximity) will return UNKNOWN on this camera",
            )
        if cam.height_px < 720:
            add("warning", cam.id, "sub-720p source: PPE classification will be mostly UNKNOWN")

    for zone in site.zones:
        if not zone.camera_ids:
            add("warning", zone.zone_id, "zone is not bound to any camera, so no rule can ever fire")
        for cam_id in zone.camera_ids:
            cam = site.camera(cam_id)
            if cam is not None and not cam.calibration.metric_rules_allowed and "leading_edge" in zone.classes:
                add(
                    "error",
                    zone.zone_id,
                    f"zone has leading_edge class but {cam_id} has no homography; move the metric "
                    "rules to a calibrated camera or reclassify the zone",
                )

    # Rule coverage: every enabled rule needs at least one zone that can satisfy it.
    for rule in rules.enabled():
        if rule.zone_class:
            zones = registry.zones_with_class(rule.zone_class)
            if not zones:
                add("error", rule.id, f"no zone carries class '{rule.zone_class}', so the rule is dead")
                continue
            if not any(z.camera_ids for z in zones):
                add("warning", rule.id, "matching zones are not bound to any camera")

    # Metric rules must be supportable by the camera's calibration on the zones they bind to.
    for rule in rules.enabled():
        if rule.kind != "edge_proximity" or not rule.zone_class:
            continue
        for zone in registry.zones_with_class(rule.zone_class):
            for cam_id in zone.camera_ids:
                cam = site.camera(cam_id)
                if cam is None or not cam.calibration.metric_rules_allowed:
                    continue
                sigma = float(cam.calibration.sigma_m or 0.0)
                if rule.max_sigma_m is not None and sigma > rule.max_sigma_m:
                    add(
                        "error",
                        rule.id,
                        f"camera {cam_id} has sigma {sigma:.2f} m > max_sigma_m "
                        f"{rule.max_sigma_m:.2f} m: the rule can never assert on this camera",
                    )
                elif rule.max_distance_m is not None and sigma >= rule.max_distance_m / 2:
                    add(
                        "warning",
                        rule.id,
                        f"camera {cam_id}: sigma {sigma:.2f} m is more than half of the "
                        f"{rule.max_distance_m:.1f} m threshold, so most observations will abstain",
                    )

    # Camera purposes must not be empty strings masquerading as documentation
    for cam_id, purpose in purposes.items():
        if purpose and len(purpose) < 15:
            add("info", cam_id, "camera purpose is very short; a DPIA reviewer will ask for more")

    return findings
