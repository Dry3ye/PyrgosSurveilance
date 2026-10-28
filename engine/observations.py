"""The perception → reasoning contract.

Everything above this line is a model; everything below it is arithmetic and policy. The boundary
between them is where real integrations fail, and they fail in the same few ways every time:

* bounding boxes in normalised coordinates, because that is what the training framework produced;
* confidences as percentages, because the UI wanted 0-100;
* distances in millimetres, because the CAD drawing was in millimetres;
* a timestamp per frame that is not monotonic, because the decoder dropped a frame and the exporter
  kept the old one;
* zone ids that do not exist in the site file, which silently disables every zone rule on that
  camera — the site looks covered and is not.

So the contract is enforced rather than documented. A stream that violates it is rejected with a
message that says which record and which field, because the person reading that message is an
engineer at 19:00 on a commissioning day.

Format: JSONL. One record per line, one line per camera tick. A header record is strongly
recommended and carries the things an event must be able to prove later — the model version and the
camera's calibration.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator

from .compliance import ENVELOPES
from .model import AttributeReading, BBox, Compliance, Frame, Track

SCHEMA_ID = "obsidian.observations/1"
SUPPORTED_MAJOR = 1

# Attributes the reasoning layer can assess. Anything else has no observability envelope, so it can
# never be asserted and must not be silently accepted.
KNOWN_ATTRIBUTES = frozenset(ENVELOPES)

# Physical limits that catch unit confusion before it reaches the geometry.
MAX_PLAUSIBLE_PERSON_PX = 4000.0
MAX_PLAUSIBLE_DISTANCE_M = 500.0
MM_GUARD_M = 100.0          # a ground distance above this is almost certainly millimetres


class ObservationError(ValueError):
    """A stream record violates the contract. Carries enough context to fix it."""

    def __init__(self, record_index: int, path: str, message: str):
        self.record_index = record_index
        self.path = path
        super().__init__(f"record {record_index}: {path}: {message}")


@dataclass
class StreamHeader:
    schema: str = SCHEMA_ID
    site_id: str = ""
    model_version: str = ""
    ruleset: str = ""
    cameras: dict[str, dict[str, Any]] = field(default_factory=dict)
    produced_by: str = ""

    @property
    def major(self) -> int:
        try:
            return int(self.schema.rsplit("/", 1)[-1])
        except (IndexError, ValueError):
            return -1

    def calibration_sigma(self, camera_id: str) -> float | None:
        camera = self.cameras.get(camera_id) or {}
        sigma = camera.get("sigma_m")
        return None if sigma is None else float(sigma)


@dataclass
class ValidationIssue:
    record_index: int
    path: str
    message: str
    severity: str = "error"   # error | warning

    def __str__(self) -> str:
        return f"record {self.record_index}: {self.path}: {self.message}"


# --------------------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------------------


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def parse_header(record: dict[str, Any]) -> StreamHeader:
    schema = str(record.get("schema") or "")
    header = StreamHeader(
        schema=schema,
        site_id=str(record.get("site_id") or ""),
        model_version=str(record.get("model_version") or ""),
        ruleset=str(record.get("ruleset") or ""),
        produced_by=str(record.get("produced_by") or ""),
        cameras=dict(record.get("cameras") or {}),
    )
    if not schema:
        raise ObservationError(1, "schema", f"header must declare schema {SCHEMA_ID!r}")
    if header.major != SUPPORTED_MAJOR:
        raise ObservationError(
            1,
            "schema",
            f"unsupported schema {schema!r}; this build reads major version {SUPPORTED_MAJOR} "
            f"({SCHEMA_ID})",
        )
    if not header.model_version:
        raise ObservationError(
            1,
            "model_version",
            "a stream must declare which model produced it -- an event that cannot name its model "
            "version cannot be defended later",
        )
    return header


def _check_bbox(rec: int, track: dict[str, Any]) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    bbox = track.get("bbox")
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return [ValidationIssue(rec, "bbox", "must be [x1, y1, x2, y2] in pixels")]
    if not all(_is_number(v) for v in bbox):
        return [ValidationIssue(rec, "bbox", "all four coordinates must be numbers")]

    x1, y1, x2, y2 = (float(v) for v in bbox)
    if x2 <= x1 or y2 <= y1:
        issues.append(ValidationIssue(rec, "bbox", f"degenerate box {list(bbox)}: x2>x1 and y2>y1 required"))
    if min(x1, y1) < 0:
        issues.append(ValidationIssue(rec, "bbox", "coordinates must not be negative"))

    height = y2 - y1
    if 0 < max(abs(x1), abs(x2), abs(y1), abs(y2)) <= 1.0:
        issues.append(
            ValidationIssue(
                rec,
                "bbox",
                "coordinates are all within 0..1: this looks like a normalised box. Multiply by the "
                "frame size before export; the observability envelopes are in pixels",
            )
        )
    elif height > MAX_PLAUSIBLE_PERSON_PX:
        issues.append(
            ValidationIssue(
                rec,
                "bbox",
                f"person height {height:.0f} px exceeds any real frame; check the coordinate space",
            )
        )
    return issues


def _check_attributes(rec: int, track: dict[str, Any]) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    attributes = track.get("attributes") or {}
    if not isinstance(attributes, dict):
        return [ValidationIssue(rec, "attributes", "must be an object keyed by attribute name")]

    for name, reading in attributes.items():
        path = f"attributes.{name}"
        if name not in KNOWN_ATTRIBUTES:
            issues.append(
                ValidationIssue(
                    rec,
                    path,
                    f"unknown attribute; the reasoning layer can only assess "
                    f"{sorted(KNOWN_ATTRIBUTES)}. Add an observability envelope in "
                    f"engine/compliance.py before emitting it",
                )
            )
            continue
        if not isinstance(reading, dict):
            issues.append(ValidationIssue(rec, path, "must be an object with state and confidence"))
            continue
        state = reading.get("state")
        if state not in (Compliance.COMPLIANT.value, Compliance.NON_COMPLIANT.value, Compliance.UNKNOWN.value):
            issues.append(
                ValidationIssue(
                    rec,
                    f"{path}.state",
                    f"must be one of compliant / non_compliant / unknown, got {state!r}",
                )
            )
        confidence = reading.get("confidence")
        if not _is_number(confidence):
            issues.append(ValidationIssue(rec, f"{path}.confidence", "must be a number"))
        elif not 0.0 <= float(confidence) <= 1.0:
            issues.append(
                ValidationIssue(
                    rec,
                    f"{path}.confidence",
                    f"{confidence} is outside 0..1; confidences are fractions, not percentages",
                )
            )
        part_px = reading.get("part_px", 0.0)
        if not _is_number(part_px) or float(part_px) < 0:
            issues.append(ValidationIssue(rec, f"{path}.part_px", "must be a non-negative number"))
    return issues


def _check_geometry(rec: int, track: dict[str, Any], sigma: float | None) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    distance = track.get("edge_distance_m")
    if distance is not None:
        if not _is_number(distance):
            issues.append(ValidationIssue(rec, "edge_distance_m", "must be a number in metres"))
        elif float(distance) > MM_GUARD_M:
            issues.append(
                ValidationIssue(
                    rec,
                    "edge_distance_m",
                    f"{distance} m is implausible for a camera's coverage area -- this looks like "
                    "millimetres. The contract is metres",
                )
            )
        elif sigma is None:
            issues.append(
                ValidationIssue(
                    rec,
                    "edge_distance_m",
                    "a distance was sent for a camera with no declared calibration error. The rule "
                    "engine cannot decide whether to trust it, so it will abstain on every frame",
                    severity="warning",
                )
            )

    position = track.get("world_pos")
    if position is not None and (not isinstance(position, (list, tuple)) or len(position) != 2):
        issues.append(ValidationIssue(rec, "world_pos", "must be [x, y] in site metres"))

    occlusion = track.get("occlusion", 0.0)
    if not _is_number(occlusion) or not 0.0 <= float(occlusion) <= 1.0:
        issues.append(ValidationIssue(rec, "occlusion", "must be a fraction in 0..1"))

    upright = track.get("torso_upright", 1.0)
    if not _is_number(upright) or not 0.0 <= float(upright) <= 1.0:
        issues.append(ValidationIssue(rec, "torso_upright", "must be a fraction in 0..1"))

    return issues


def _check_zones(rec: int, track: dict[str, Any], known_zones: set[str] | None) -> list[ValidationIssue]:
    zones = track.get("zones") or []
    if not isinstance(zones, (list, tuple)):
        return [ValidationIssue(rec, "zones", "must be a list of zone ids")]
    if known_zones is None:
        return []
    unknown = [z for z in zones if str(z) not in known_zones]
    if unknown:
        return [
            ValidationIssue(
                rec,
                "zones",
                f"unknown zone id(s) {sorted(map(str, unknown))}; every zone rule bound to them will "
                "never fire. Zone ids must match config/site/*.yaml exactly",
            )
        ]
    return []


def validate_record(
    record: dict[str, Any],
    index: int,
    known_zones: set[str] | None = None,
    frame_size: tuple[int, int] | None = None,
) -> list[ValidationIssue]:
    """Return every problem in one frame record. Never stops at the first one."""
    issues: list[ValidationIssue] = []

    if not isinstance(record, dict):
        return [ValidationIssue(index, "$", "record must be an object")]
    if record.get("type") == "header":
        return issues
    if not record.get("camera_id"):
        issues.append(ValidationIssue(index, "camera_id", "required"))
    if not _is_number(record.get("ts")):
        issues.append(ValidationIssue(index, "ts", "required, seconds (float)"))

    sigma = record.get("calibration_sigma_m")
    if sigma is not None and not _is_number(sigma):
        issues.append(ValidationIssue(index, "calibration_sigma_m", "must be a number in metres"))

    tracks = record.get("tracks")
    if tracks is None:
        tracks = []
    if not isinstance(tracks, (list, tuple)):
        return issues + [ValidationIssue(index, "tracks", "must be a list")]

    seen_ids: set[str] = set()
    for track in tracks:
        if not isinstance(track, dict):
            issues.append(ValidationIssue(index, "tracks[]", "each track must be an object"))
            continue
        track_id = str(track.get("track_id") or "")
        if not track_id:
            issues.append(ValidationIssue(index, "track_id", "required on every track"))
        elif track_id in seen_ids:
            issues.append(
                ValidationIssue(index, "track_id", f"duplicate track id {track_id!r} in one frame")
            )
        seen_ids.add(track_id)

        issues.extend(_check_bbox(index, track))
        issues.extend(_check_attributes(index, track))
        issues.extend(_check_geometry(index, track, sigma))
        issues.extend(_check_zones(index, track, known_zones))

        if frame_size and isinstance(track.get("bbox"), (list, tuple)) and len(track["bbox"]) == 4:
            width, height = frame_size
            x2 = track["bbox"][2]
            y2 = track["bbox"][3]
            if _is_number(x2) and _is_number(y2) and (x2 > width * 1.05 or y2 > height * 1.05):
                issues.append(
                    ValidationIssue(
                        index,
                        "bbox",
                        f"box extends outside a {width}x{height} frame; check the coordinate space",
                        severity="warning",
                    )
                )
    return issues


# --------------------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------------------


def _track_from_record(record: dict[str, Any], camera_id: str) -> Track:
    bbox = record["bbox"]
    attributes: dict[str, AttributeReading] = {}
    for name, reading in (record.get("attributes") or {}).items():
        attributes[name] = AttributeReading(
            name=name,
            state=Compliance(reading["state"]),
            confidence=float(reading["confidence"]),
            part_px=float(reading.get("part_px", 0.0)),
            visible=bool(reading.get("visible", True)),
            note=str(reading.get("note") or ""),
        )
    position = record.get("world_pos")
    return Track(
        track_id=str(record["track_id"]),
        camera_id=camera_id,
        bbox=BBox(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])),
        person_confidence=float(record.get("person_confidence", 0.9)),
        attributes=attributes,
        zones=tuple(str(z) for z in (record.get("zones") or [])),
        world_pos=None if position is None else (float(position[0]), float(position[1])),
        world_sigma_m=None
        if record.get("world_sigma_m") is None
        else float(record["world_sigma_m"]),
        edge_distance_m=None
        if record.get("edge_distance_m") is None
        else float(record["edge_distance_m"]),
        occlusion=float(record.get("occlusion", 0.0)),
        blur=float(record.get("blur", 120.0)),
        lux=float(record.get("lux", 400.0)),
        truncated=bool(record.get("truncated", False)),
        torso_upright=float(record.get("torso_upright", 1.0)),
    )


def frame_from_record(record: dict[str, Any], header: StreamHeader | None = None) -> Frame:
    """Decode one frame.

    Calibration is a property of the camera mount, not of the tick, so the header wins when it
    carries a value. A frame-level ``calibration_sigma_m`` is a fallback for headerless streams and
    a disagreement is reported, because two sources of truth is how a rule ends up abstaining on one
    camera and asserting on another with the same optics.
    """
    camera_id = str(record["camera_id"])
    sigma = record.get("calibration_sigma_m")
    header_sigma = header.calibration_sigma(camera_id) if header is not None else None
    if header_sigma is not None:
        sigma = header_sigma
    return Frame(
        camera_id=camera_id,
        ts=float(record["ts"]),
        tracks=[_track_from_record(t, camera_id) for t in (record.get("tracks") or [])],
        scene_ok=bool(record.get("scene_ok", True)),
        calibration_sigma_m=None if sigma is None else float(sigma),
        scene_notes=tuple(str(n) for n in (record.get("scene_notes") or [])),
    )


def iter_records(lines: Iterable[str]) -> Iterator[tuple[int, dict[str, Any]]]:
    """Yield (line_number, record), skipping blanks and comments."""
    for number, line in enumerate(lines, start=1):
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        try:
            record = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ObservationError(number, "$", f"not valid JSON ({exc.msg})") from exc
        if not isinstance(record, dict):
            raise ObservationError(number, "$", "each line must be a JSON object")
        yield number, record


class StreamReader:
    """Validates and decodes an observation stream in one pass.

    Strict by default. ``allow_warnings`` exists for the commissioning case where an engineer wants
    to see the whole problem list rather than the first fatal one.
    """

    def __init__(
        self,
        known_zones: set[str] | None = None,
        frame_size: tuple[int, int] | None = None,
        allow_warnings: bool = True,
    ):
        self.known_zones = known_zones
        self.frame_size = frame_size
        self.allow_warnings = allow_warnings
        self.header: StreamHeader | None = None
        self.issues: list[ValidationIssue] = []
        self._last_ts: dict[str, float] = {}
        self.records = 0

    def _raise(self, issues: list[ValidationIssue], index: int) -> None:
        errors = [i for i in issues if i.severity == "error"]
        warnings = [i for i in issues if i.severity == "warning"]
        self.issues.extend(issues)
        if errors:
            first = errors[0]
            extra = f" (and {len(errors) - 1} more error(s) in this record)" if len(errors) > 1 else ""
            raise ObservationError(index, first.path, first.message + extra)
        if warnings and not self.allow_warnings:
            raise ObservationError(index, warnings[0].path, warnings[0].message)

    def read(self, lines: Iterable[str]) -> Iterator[Frame]:
        for number, record in iter_records(lines):
            if record.get("type") == "header":
                if self.header is not None:
                    raise ObservationError(number, "type", "duplicate header record")
                self.header = parse_header(record)
                continue

            issues = validate_record(record, number, self.known_zones, self.frame_size)
            self._raise(issues, number)

            # Monotonic time per camera. A decoder that drops a frame and keeps the old timestamp
            # corrupts every persistence window downstream, and the failure is silent.
            camera_id = str(record["camera_id"])
            ts = float(record["ts"])
            previous = self._last_ts.get(camera_id)
            if previous is not None and ts < previous:
                raise ObservationError(
                    number,
                    "ts",
                    f"timestamp went backwards for {camera_id}: {ts} after {previous}. Fix the "
                    "clock or drop the record; out-of-order frames corrupt persistence windows",
                )
            self._last_ts[camera_id] = ts

            frame_sigma = record.get("calibration_sigma_m")
            header_sigma = self.header.calibration_sigma(camera_id) if self.header else None
            if (
                frame_sigma is not None
                and header_sigma is not None
                and abs(float(frame_sigma) - float(header_sigma)) > 0.01
            ):
                self.issues.append(
                    ValidationIssue(
                        number,
                        "calibration_sigma_m",
                        f"frame says {float(frame_sigma):.2f} m but the header says "
                        f"{float(header_sigma):.2f} m for {camera_id}; using the header. Calibration "
                        "belongs in one place",
                        severity="warning",
                    )
                )

            self.records += 1
            yield frame_from_record(record, self.header)

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "warning"]


def read_stream(
    lines: Iterable[str],
    known_zones: set[str] | None = None,
    frame_size: tuple[int, int] | None = None,
    allow_warnings: bool = True,
) -> tuple[StreamHeader | None, Iterator[Frame], StreamReader]:
    reader = StreamReader(known_zones=known_zones, frame_size=frame_size, allow_warnings=allow_warnings)
    frames = reader.read(lines)
    return reader.header, frames, reader


# --------------------------------------------------------------------------------------
# Writing (used for samples, fixtures and the round-trip test)
# --------------------------------------------------------------------------------------


def record_from_frame(frame: Frame, include_calibration: bool = True) -> dict[str, Any]:
    record: dict[str, Any] = {
        "type": "frame",
        "camera_id": frame.camera_id,
        "ts": round(frame.ts, 3),
        "scene_ok": frame.scene_ok,
        "tracks": [],
    }
    if include_calibration and frame.calibration_sigma_m is not None:
        record["calibration_sigma_m"] = frame.calibration_sigma_m
    if frame.scene_notes:
        record["scene_notes"] = list(frame.scene_notes)

    for track in frame.tracks:
        item: dict[str, Any] = {
            "track_id": track.track_id,
            "bbox": [round(v, 1) for v in (track.bbox.x1, track.bbox.y1, track.bbox.x2, track.bbox.y2)],
            "person_confidence": round(track.person_confidence, 3),
            "occlusion": round(track.occlusion, 3),
            "blur": round(track.blur, 1),
            "lux": round(track.lux, 1),
            "truncated": track.truncated,
            "torso_upright": round(track.torso_upright, 3),
            "zones": list(track.zones),
        }
        if track.edge_distance_m is not None:
            item["edge_distance_m"] = round(track.edge_distance_m, 3)
            # The error bar must cross the wire with the distance. Dropping it silently changed
            # which edge observations the rule could assert on -- caught by the round-trip test.
            if track.world_sigma_m is not None:
                item["world_sigma_m"] = round(track.world_sigma_m, 3)
        if track.world_pos is not None:
            item["world_pos"] = [round(track.world_pos[0], 3), round(track.world_pos[1], 3)]
        if track.attributes:
            item["attributes"] = {
                name: {
                    "state": reading.state.value,
                    "confidence": round(reading.confidence, 3),
                    "part_px": round(reading.part_px, 1),
                    "visible": reading.visible,
                }
                for name, reading in track.attributes.items()
            }
        record["tracks"].append(item)
    return record


def header_record(
    site_id: str,
    model_version: str,
    cameras: dict[str, dict[str, Any]] | None = None,
    ruleset: str = "",
    produced_by: str = "obsidian ingest",
) -> dict[str, Any]:
    return {
        "type": "header",
        "schema": SCHEMA_ID,
        "site_id": site_id,
        "model_version": model_version,
        "ruleset": ruleset,
        "produced_by": produced_by,
        "cameras": cameras or {},
    }


def write_stream(frames: Iterable[Frame], header: StreamHeader | None = None) -> Iterator[str]:
    """Serialise frames back to the wire format. Used by fixtures and the round-trip test."""
    if header is not None:
        yield json.dumps(
            {
                "type": "header",
                "schema": header.schema,
                "site_id": header.site_id,
                "model_version": header.model_version,
                "ruleset": header.ruleset,
                "produced_by": header.produced_by,
                "cameras": header.cameras,
            },
            sort_keys=True,
        )
    for frame in frames:
        yield json.dumps(record_from_frame(frame), sort_keys=True)
