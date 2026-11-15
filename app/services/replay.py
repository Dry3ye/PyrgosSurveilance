"""Deterministic replay of recorded video or fixed detections through the live rules.

The replay drives the same tracker, zone evaluator, and incident persistence
as the live paths (see :mod:`app.services.frame_processing`), but:

* every run gets a fresh tracker, a fresh zone session, and a fresh SQLite file,
  so repeated runs cannot inherit state from earlier runs;
* timestamps are explicit (``frame_index / fps``), so dwell does not depend on
  wall-clock speed;
* a gap between usable observations longer than ``max_gap_seconds`` interrupts
  open conditions and starts a new tracking session, as a live feed outage would;
* zones are evaluated against each frame's own size, so a proportional
  resolution change gives the same decisions;
* optional ground-truth ``actor`` labels on fixture detections are used only to
  score the output.  They are never passed to the detector or tracker.

Two entry points:

* ``python -m app.services.replay --fixture tests/fixtures/replay/zone_lifecycle.json``
  replays fixed detections (fast, no model needed).
* ``python -m app.services.replay --video clip.avi --zones zones.json --detector yolo``
  runs the configured detector over a recorded clip and writes a report.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.models.db import DbBase, Incident, Zone
from app.models.detector import BaseDetector, Detection
from app.services.database import create_camera
from app.services.frame_processing import ZoneSession, apply_zone_changes
from app.services.routing import SOURCE_REPLAY
from app.services.rules import ZoneRuleEvaluator
from app.services.tracking import CameraTracker
from app.services.zones import create_zone, list_zones


@dataclass(frozen=True)
class ReplayFrame:
    """One frame's detections at an explicit timestamp (seconds from clip start)."""

    index: int
    timestamp: float
    detections: list[Detection]
    frame_width: int
    frame_height: int
    # Ground-truth labels aligned with ``detections``; scoring only.
    actors: list[str | None] = field(default_factory=list)
    detect_ms: float = 0.0


@dataclass
class ReplayResult:
    """Outcome of one replay run."""

    events: list[dict[str, Any]]
    incidents: list[dict[str, Any]]
    actor_track_ids: dict[str, list[str]]
    zone_issues: list[dict[str, Any]]
    frame_count: int
    process_ms: list[float]
    detect_ms: list[float]


class ReplayRun:
    """Feeds frames through tracking and zone rules into a private SQLite store."""

    def __init__(
        self,
        database_url: str,
        camera_id: str,
        zones: list[dict[str, Any]],
        *,
        confirmation_seconds: float,
        exit_confirmation_seconds: float,
        max_gap_seconds: float,
    ) -> None:
        self.camera_id = camera_id
        self.engine: Engine = create_engine(database_url, connect_args={"check_same_thread": False})
        DbBase.metadata.drop_all(self.engine)
        DbBase.metadata.create_all(self.engine)
        self._factory: sessionmaker[Session] = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        with self.session() as db:
            create_camera(db, camera_id, name="Replay camera", source="replay")
            for zone in zones:
                reference = zone.get("reference") or {}
                create_zone(
                    db,
                    camera_id=camera_id,
                    zone_id=zone["zone_id"],
                    name=zone.get("name", zone["zone_id"]),
                    polygon=zone["polygon"],
                    severity=zone.get("severity", "high"),
                    confirmation_duration_seconds=confirmation_seconds,
                    reference_width=reference.get("width"),
                    reference_height=reference.get("height"),
                )
        self.zone_session = ZoneSession(
            camera_id,
            ZoneRuleEvaluator(
                camera_id,
                [],
                confirmation_seconds=confirmation_seconds,
                exit_confirmation_seconds=exit_confirmation_seconds,
            ),
            max_gap_seconds=max_gap_seconds,
        )
        self._tracker_seq = 0
        self.tracker = self._new_tracker()
        self._track_actor: dict[str, str] = {}
        self._actor_tracks: dict[str, list[str]] = {}
        self._events: list[dict[str, Any]] = []
        self._zone_issues: list[dict[str, Any]] = []
        self._process_ms: list[float] = []
        self._detect_ms: list[float] = []
        self._frames = 0

    def _new_tracker(self) -> CameraTracker:
        self._tracker_seq += 1
        return CameraTracker(self.camera_id, f"replay{self._tracker_seq}")

    @contextmanager
    def session(self) -> Iterator[Session]:
        db = self._factory()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def process(self, frame: ReplayFrame) -> list[dict[str, Any]]:
        """Track one frame and apply zone rules at its explicit timestamp."""
        started = time.perf_counter()
        self._frames += 1
        self._detect_ms.append(frame.detect_ms)

        new_session, gap_changes = self.zone_session.observe(frame.timestamp)
        if new_session:
            # A new tracking session: nothing from the old one may update state.
            self.tracker = self._new_tracker()
        tracks = self.tracker.update(list(frame.detections), frame_time=frame.timestamp)

        # Scoring only: link ground-truth actors to the track that matched their box.
        for det, actor in zip(frame.detections, frame.actors, strict=False):
            if actor is None:
                continue
            for track in tracks:
                if track.bbox == det.bbox:
                    self._track_actor[track.track_id] = actor
                    known = self._actor_tracks.setdefault(actor, [])
                    if track.track_id not in known:
                        known.append(track.track_id)

        with self.session() as db:
            zones = list_zones(db, camera_id=self.camera_id)
            changes, issues = self.zone_session.evaluate(
                tracks,
                zones,
                frame.timestamp,
                frame.frame_width,
                frame.frame_height,
                require_reference=True,
            )
            for issue in issues:
                self._zone_issues.append({"frame_index": frame.index, **issue})
            # Replay never alerts: its source is not live.
            apply_zone_changes(db, self.camera_id, gap_changes + changes, source=SOURCE_REPLAY)

        new_events = []
        for change in gap_changes + changes:
            new_events.append(
                {
                    "frame_index": frame.index,
                    "timestamp": round(change["timestamp"], 3),
                    "actor": self._track_actor.get(change["track_id"]),
                    "track_id": change["track_id"],
                    "zone_id": change["zone_id"],
                    "condition_state": change["condition_state"],
                    "gap": change.get("gap"),
                }
            )
        self._events.extend(new_events)
        self._process_ms.append((time.perf_counter() - started) * 1000.0)
        return new_events

    def finish(self) -> ReplayResult:
        """Read back persisted incidents and return the run's outcome."""
        incidents: list[dict[str, Any]] = []
        with self.session() as db:
            rows = db.execute(
                select(Incident, Zone.zone_id)
                .join(Zone, Incident.zone_id == Zone.zone_id)
                .where(Incident.camera_id == self.camera_id)
                .order_by(Incident.started_at, Incident.id)
            ).all()
            for incident, zone_business_id in rows:
                gaps = json.loads(incident.coverage_gaps) if incident.coverage_gaps else []
                incidents.append(
                    {
                        "incident_id": incident.id,
                        "zone_id": zone_business_id,
                        "track_id": incident.track_id,
                        "actor": self._track_actor.get(incident.track_id),
                        "condition_state": incident.condition_state,
                        "review_state": incident.review_state,
                        "confirmed": incident.confirmed_at is not None,
                        "coverage_gaps": gaps,
                    }
                )
        self.engine.dispose()
        return ReplayResult(
            events=self._events,
            incidents=incidents,
            actor_track_ids={k: list(v) for k, v in sorted(self._actor_tracks.items())},
            zone_issues=self._zone_issues,
            frame_count=self._frames,
            process_ms=self._process_ms,
            detect_ms=self._detect_ms,
        )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
def load_fixture(path: Path) -> dict[str, Any]:
    """Load a replay fixture JSON file."""
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def scaled_fixture(fixture: dict[str, Any], factor: float) -> dict[str, Any]:
    """Return a copy of a fixture recorded at ``factor`` times the resolution.

    Frame size and detection boxes are scaled; zones keep their reference
    dimensions, which is what makes resolution changes testable.
    """
    scaled: dict[str, Any] = json.loads(json.dumps(fixture))
    scaled["frame_width"] = round(fixture["frame_width"] * factor)
    scaled["frame_height"] = round(fixture["frame_height"] * factor)
    for frame in scaled["frames"]:
        for det in frame["detections"]:
            det["bbox"] = [round(v * factor) for v in det["bbox"]]
    scaled["name"] = f"{fixture.get('name', 'fixture')} @ {factor}x"
    return scaled


def fixture_frames(fixture: dict[str, Any]) -> Iterator[ReplayFrame]:
    """Yield fixture frames with timestamps derived from the fixture fps."""
    fps = float(fixture["fps"])
    width = int(fixture["frame_width"])
    height = int(fixture["frame_height"])
    for frame in fixture["frames"]:
        detections: list[Detection] = []
        actors: list[str | None] = []
        for det in frame["detections"]:
            x1, y1, x2, y2 = (int(v) for v in det["bbox"])
            detections.append(Detection("person", float(det["confidence"]), x1, y1, x2, y2))
            actors.append(det.get("actor"))
        index = int(frame["index"])
        yield ReplayFrame(
            index=index,
            timestamp=index / fps,
            detections=detections,
            frame_width=width,
            frame_height=height,
            actors=actors,
        )


def _observed_incidents(result: ReplayResult) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Group persisted incidents by (actor, zone), ordered by first appearance."""
    states: dict[tuple[str, str], list[str]] = {}
    first_frame: dict[tuple[str, str], int] = {}
    for event in result.events:
        key = (event["track_id"], event["zone_id"])
        seq = states.setdefault(key, [])
        if not seq or seq[-1] != event["condition_state"]:
            seq.append(event["condition_state"])
        first_frame.setdefault(key, event["frame_index"])

    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for incident in result.incidents:
        if incident["actor"] is None:
            continue
        key = (incident["track_id"], incident["zone_id"])
        grouped.setdefault((incident["actor"], incident["zone_id"]), []).append(
            {
                "states": states.get(key, []),
                "confirmed": incident["confirmed"],
                "gaps": len(incident["coverage_gaps"]),
                "first_frame": first_frame.get(key, -1),
                "incident_id": incident["incident_id"],
            }
        )
    for items in grouped.values():
        items.sort(key=lambda item: item["first_frame"])
    return grouped


def score(
    expected: list[dict[str, Any]],
    result: ReplayResult,
) -> list[dict[str, Any]]:
    """Compare expected incidents with observed ones, per (actor, zone), in order.

    The i-th expected entry for an (actor, zone) pair is matched against the
    i-th observed incident for that pair, ordered by first frame.
    """
    observed = _observed_incidents(result)
    expected_by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for entry in expected:
        expected_by_key.setdefault((entry["actor"], entry["zone_id"]), []).append(entry)

    rows: list[dict[str, Any]] = []
    for key in sorted(set(expected_by_key) | set(observed)):
        exp_list = expected_by_key.get(key, [])
        obs_list = observed.get(key, [])
        for i in range(max(len(exp_list), len(obs_list))):
            exp = exp_list[i] if i < len(exp_list) else None
            obs = obs_list[i] if i < len(obs_list) else None
            if exp is not None and obs is not None:
                ok = (
                    obs["states"] == exp["condition_states"]
                    and obs["confirmed"] == exp["confirmed"]
                    and obs["gaps"] == exp.get("coverage_gaps", 0)
                )
                status = "PASS" if ok else "FAIL"
            elif exp is not None:
                status = "FAIL"  # expected incident not observed
            else:
                status = "UNEXPECTED"
            rows.append(
                {
                    "actor": key[0],
                    "zone_id": key[1],
                    "occurrence": i + 1,
                    "expected_states": exp["condition_states"] if exp else [],
                    "observed_states": obs["states"] if obs else [],
                    "expected_confirmed": exp["confirmed"] if exp else False,
                    "observed_confirmed": obs["confirmed"] if obs else False,
                    "expected_gaps": exp.get("coverage_gaps", 0) if exp else 0,
                    "observed_gaps": obs["gaps"] if obs else 0,
                    "status": status,
                }
            )
    return rows


def run_fixture(
    fixture: dict[str, Any],
    database_url: str,
) -> tuple[ReplayResult, list[dict[str, Any]]]:
    """Replay a fixture and score it against its expected incidents."""
    run = ReplayRun(
        database_url,
        fixture.get("camera_id", "replay-fixture-cam"),
        fixture["zones"],
        confirmation_seconds=float(fixture["confirmation_seconds"]),
        exit_confirmation_seconds=float(fixture["exit_confirmation_seconds"]),
        max_gap_seconds=float(fixture.get("max_gap_seconds", settings.observation_max_gap_seconds)),
    )
    for frame in fixture_frames(fixture):
        run.process(frame)
    result = run.finish()
    return result, score(fixture.get("expected_incidents", []), result)


# ---------------------------------------------------------------------------
# Video replay
# ---------------------------------------------------------------------------
def iter_video_frames(
    video_path: Path,
    detector: BaseDetector,
    *,
    fps_override: float | None = None,
    max_frames: int | None = None,
) -> Iterator[ReplayFrame]:
    """Decode a clip, run the detector on each frame, and yield timed frames."""
    import cv2

    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise RuntimeError(f"Cannot open video: {video_path}")  # noqa: TRY003 — CLI message
    try:
        fps = fps_override or capture.get(cv2.CAP_PROP_FPS)
        if not fps or fps <= 0:
            raise RuntimeError("Video has no frame rate; pass --fps")  # noqa: TRY003 — CLI message
        index = 0
        while max_frames is None or index < max_frames:
            ok, frame = capture.read()
            if not ok:
                break
            started = time.perf_counter()
            detections = detector.detect(frame)
            detect_ms = (time.perf_counter() - started) * 1000.0
            height, width = frame.shape[:2]
            yield ReplayFrame(
                index=index,
                timestamp=index / fps,
                detections=detections,
                frame_width=int(width),
                frame_height=int(height),
                actors=[None] * len(detections),
                detect_ms=detect_ms,
            )
            index += 1
    finally:
        capture.release()


def run_video(
    video_path: Path,
    zones: list[dict[str, Any]],
    database_url: str,
    detector_factory: Callable[[], BaseDetector],
    *,
    confirmation_seconds: float,
    exit_confirmation_seconds: float,
    max_gap_seconds: float,
    fps: float | None = None,
    max_frames: int | None = None,
) -> ReplayResult:
    """Replay a recorded clip through the detector, tracker, and zone rules."""
    detector = detector_factory()
    run = ReplayRun(
        database_url,
        "replay-video-cam",
        zones,
        confirmation_seconds=confirmation_seconds,
        exit_confirmation_seconds=exit_confirmation_seconds,
        max_gap_seconds=max_gap_seconds,
    )
    for frame in iter_video_frames(video_path, detector, fps_override=fps, max_frames=max_frames):
        run.process(frame)
    return run.finish()


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------
def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, round(pct / 100.0 * (len(ordered) - 1))))
    return ordered[k]


def timing_summary(values: list[float]) -> dict[str, float]:
    if not values:
        return {"mean": 0.0, "p50": 0.0, "p95": 0.0, "max": 0.0}
    return {
        "mean": round(statistics.fmean(values), 2),
        "p50": round(_percentile(values, 50), 2),
        "p95": round(_percentile(values, 95), 2),
        "max": round(max(values), 2),
    }


def render_markdown(
    title: str,
    meta: dict[str, Any],
    result: ReplayResult,
    scored: list[dict[str, Any]] | None,
) -> str:
    lines = [f"# {title}", "", f"Generated {datetime.now(timezone.utc).isoformat()}", ""]
    lines += ["## Settings", ""]
    lines += [f"- {k}: `{v}`" for k, v in meta.items()]
    lines += ["", "## Timing", ""]
    det = timing_summary(result.detect_ms)
    proc = timing_summary(result.process_ms)
    lines += [
        f"Frames processed: {result.frame_count}",
        "",
        "| Stage | mean ms | p50 ms | p95 ms | max ms |",
        "|---|---|---|---|---|",
        f"| Detection | {det['mean']} | {det['p50']} | {det['p95']} | {det['max']} |",
        f"| Track + zone rules + persistence | {proc['mean']} | {proc['p50']} | {proc['p95']} | {proc['max']} |",
        "",
    ]
    if scored is not None:
        lines += ["## Expected versus observed", ""]
        lines += [
            "| Actor | Zone | # | Expected states | Observed states | Confirmed (exp/obs) | Gaps (exp/obs) | Status |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for row in scored:
            lines.append(
                f"| {row['actor']} | {row['zone_id']} | {row['occurrence']} "
                f"| {' → '.join(row['expected_states']) or '—'} "
                f"| {' → '.join(row['observed_states']) or '—'} "
                f"| {row['expected_confirmed']}/{row['observed_confirmed']} "
                f"| {row['expected_gaps']}/{row['observed_gaps']} | {row['status']} |"
            )
        passed = sum(1 for r in scored if r["status"] == "PASS")
        lines += ["", f"Result: {passed}/{len(scored)} expected incidents matched.", ""]
    if result.zone_issues:
        lines += ["## Zone issues", ""]
        lines += ["| First frame | Zone | Reason |", "|---|---|---|"]
        seen: set[tuple[str, str]] = set()
        for issue in result.zone_issues:
            key = (issue["zone_id"], issue["reason"])
            if key in seen:
                continue
            seen.add(key)
            lines.append(f"| {issue['frame_index']} | {issue['zone_id']} | {issue['reason']} |")
        lines += [""]
    lines += ["## Incidents", ""]
    lines += [
        "| Incident | Zone | Actor | Track | Final state | Confirmed | Interruptions | Review |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for inc in result.incidents:
        lines.append(
            f"| `{inc['incident_id']}` | {inc['zone_id']} | {inc['actor'] or '—'} | "
            f"{inc['track_id']} | {inc['condition_state']} | {inc['confirmed']} | "
            f"{len(inc['coverage_gaps'])} | {inc['review_state']} |"
        )
    lines += ["", "## Zone events", ""]
    lines += ["| Frame | t (s) | Actor | Track | Zone | Condition |", "|---|---|---|---|---|---|"]
    for ev in result.events:
        lines.append(
            f"| {ev['frame_index']} | {ev['timestamp']} | {ev['actor'] or '—'} | "
            f"{ev['track_id']} | {ev['zone_id']} | {ev['condition_state']} |"
        )
    lines += [""]
    return "\n".join(lines)


def environment_info() -> dict[str, str]:
    info = {"python": platform.python_version(), "platform": platform.platform()}
    try:
        import importlib.metadata as md

        info["ultralytics"] = md.version("ultralytics")
    except Exception:  # optional package
        info["ultralytics"] = "not installed"
    return info


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replay recorded frames through zone rules.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--fixture", type=Path, help="Fixed-detection fixture JSON")
    source.add_argument("--video", type=Path, help="Recorded clip to run through the detector")
    parser.add_argument("--zones", type=Path, help="Zones JSON for --video mode")
    parser.add_argument("--detector", choices=["yolo", "hog"], default=settings.detector_backend)
    parser.add_argument("--model", default=settings.yolo_model)
    parser.add_argument("--device", default=settings.yolo_device)
    parser.add_argument("--imgsz", type=int, default=settings.yolo_image_size)
    parser.add_argument("--confidence", type=float, default=settings.detection_confidence)
    parser.add_argument("--fps", type=float, default=None)
    parser.add_argument("--max-frames", type=int, default=None)
    parser.add_argument(
        "--confirmation-seconds", type=float, default=settings.zone_confirmation_seconds
    )
    parser.add_argument(
        "--exit-confirmation-seconds", type=float, default=settings.zone_exit_confirmation_seconds
    )
    parser.add_argument(
        "--max-gap-seconds", type=float, default=settings.observation_max_gap_seconds
    )
    parser.add_argument("--db", type=Path, default=Path("data/replay/replay.db"))
    parser.add_argument("--report", type=Path, default=None, help="Markdown report path")
    parser.add_argument("--json", type=Path, default=None, help="Machine-readable JSON output")
    args = parser.parse_args(list(argv) if argv is not None else None)

    args.db.parent.mkdir(parents=True, exist_ok=True)
    if args.db.exists():
        args.db.unlink()
    database_url = f"sqlite:///{args.db.resolve()}"

    if args.fixture is not None:
        fixture = load_fixture(args.fixture)
        result, scored = run_fixture(fixture, database_url)
        meta: dict[str, Any] = {
            "source": str(args.fixture),
            "fps": fixture["fps"],
            "frame_size": f"{fixture['frame_width']}x{fixture['frame_height']}",
            "confirmation_seconds": fixture["confirmation_seconds"],
            "exit_confirmation_seconds": fixture["exit_confirmation_seconds"],
            "max_gap_seconds": fixture.get("max_gap_seconds", settings.observation_max_gap_seconds),
            "detector": "fixed detections (no model)",
            **environment_info(),
        }
        title = f"Replay report: {fixture.get('name', args.fixture.stem)}"
    else:
        if args.zones is None:
            parser.error("--zones is required with --video")
        from app.models.detector import OpenCVPersonDetector
        from app.models.yolo import YOLOPersonDetector

        zones = json.loads(args.zones.read_text(encoding="utf-8"))["zones"]

        def factory() -> BaseDetector:
            if args.detector == "yolo":
                return YOLOPersonDetector(args.model, args.confidence, args.device, args.imgsz)
            return OpenCVPersonDetector(args.confidence)

        started = time.perf_counter()
        result = run_video(
            args.video,
            zones,
            database_url,
            factory,
            confirmation_seconds=args.confirmation_seconds,
            exit_confirmation_seconds=args.exit_confirmation_seconds,
            max_gap_seconds=args.max_gap_seconds,
            fps=args.fps,
            max_frames=args.max_frames,
        )
        wall = time.perf_counter() - started
        scored = None
        meta = {
            "source": str(args.video),
            "detector": args.detector,
            "model": args.model if args.detector == "yolo" else "OpenCV HOG",
            "device": args.device if args.detector == "yolo" else "cpu",
            "imgsz": args.imgsz,
            "confidence": args.confidence,
            "fps": args.fps or "from container",
            "confirmation_seconds": args.confirmation_seconds,
            "exit_confirmation_seconds": args.exit_confirmation_seconds,
            "max_gap_seconds": args.max_gap_seconds,
            "wall_clock_seconds": round(wall, 2),
            **environment_info(),
        }
        title = f"Replay report: {args.video.name}"

    payload = {
        "meta": meta,
        "expected_vs_observed": scored,
        "incidents": result.incidents,
        "events": result.events,
        "zone_issues": result.zone_issues,
        "actor_track_ids": result.actor_track_ids,
        "timing_ms": {
            "detect": timing_summary(result.detect_ms),
            "process": timing_summary(result.process_ms),
        },
        "frame_count": result.frame_count,
    }
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    markdown = render_markdown(title, meta, result, scored)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(markdown, encoding="utf-8")
    print(markdown)

    if scored is not None and any(r["status"] != "PASS" for r in scored):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
