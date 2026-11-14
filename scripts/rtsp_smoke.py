"""Real RTSP smoke test: local relay, ffmpeg publishers, and the running application.

What it runs (all local; no physical camera):

* ``scripts/rtsp_loopback.py`` serves two RTSP paths over TCP.
* two ffmpeg publishers send H.264 RTP to the relay.  ``cam1`` shows a crowd scene
  for 12 s and then a blank scene for 8 s, looping.  ``cam2`` shows a second scene.
* the application runs under uvicorn in production mode (API key required) with a
  camera file that names both cameras.  Credentials for ``cam1`` come from environment
  variables; they are checked for absence from every output the run produces.
* zones are created through ``POST /zones`` with reference dimensions and a
  calibration version.
* the driver samples ``GET /ingest/health`` and ``GET /incidents`` once per second and
  injects failures: a dropped RTSP connection, a stopped publisher, an outage during
  an active incident, and a stop of one camera while the other keeps running.
* the application is then stopped with SIGINT, and the shutdown report is read.

Output: a JSON report (``--report``) and a timeline (``--timeline``).  Nothing secret
is written.  The driver fails if the credentials appear in any output.

    python scripts/rtsp_smoke.py --work /tmp/smoke --report docs/verification/rtsp_smoke.json
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
PY = sys.executable
SCENE_ASSETS = Path(
    os.environ.get(
        "SMOKE_ASSETS",
        "/home/user/.venv/lib/python3.11/site-packages/ultralytics/assets",
    )
)
CAM1_USER = "smoke-operator"
CAM1_PASS = "smoke-Pass-7f3e9a"  # noqa: S105 - local test value; never a site credential
API_KEY = "smoke-api-key-4c1d8e"
SECRET = "smoke-secret-key-0b7a2f1c9d3e4f5a6b7c8d9e0f1a2b3c"  # noqa: S105 - local test value


def ffmpeg_exe() -> str:
    import imageio_ffmpeg

    return str(imageio_ffmpeg.get_ffmpeg_exe())


def build_clips(work: Path) -> dict[str, Path]:
    ff = ffmpeg_exe()
    clips = {"cam1": work / "scene.mp4", "cam2": work / "bus.mp4"}
    if not clips["cam1"].exists():
        a, b = work / "scene_a.mp4", work / "blank.mp4"
        run(
            [
                ff,
                "-y",
                "-loglevel",
                "error",
                "-loop",
                "1",
                "-i",
                str(SCENE_ASSETS / "zidane.jpg"),
                "-vf",
                "scale=640:360",
                "-t",
                "12",
                "-r",
                "10",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(a),
            ]
        )
        run(
            [
                ff,
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=0x303030:s=640x360:r=10",
                # Sensor-like grain: a real camera never produces bit-identical frames.
                "-vf",
                "noise=alls=6:allf=t+u",
                "-t",
                "8",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(b),
            ]
        )
        (work / "list.txt").write_text(f"file '{a.name}'\nfile '{b.name}'\n", encoding="utf-8")
        run(
            [
                ff,
                "-y",
                "-loglevel",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(work / "list.txt"),
                "-c",
                "copy",
                str(clips["cam1"]),
            ],
            cwd=work,
        )
    if not clips["cam2"].exists():
        run(
            [
                ff,
                "-y",
                "-loglevel",
                "error",
                "-loop",
                "1",
                "-i",
                str(SCENE_ASSETS / "bus.jpg"),
                "-vf",
                "scale=-2:360,pad=640:360:(ow-iw)/2:0:black",
                "-t",
                "30",
                "-r",
                "10",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(clips["cam2"]),
            ]
        )
    return clips


def run(argv: list[str], cwd: Path | None = None) -> None:
    subprocess.run(argv, check=True, cwd=cwd, capture_output=True)  # noqa: S603


class Procs:
    """Child processes owned by the driver.  All are stopped on exit."""

    def __init__(self, log_dir: Path) -> None:
        self.log_dir = log_dir
        self.items: dict[str, subprocess.Popen[bytes]] = {}

    def start(self, name: str, argv: list[str], env: dict[str, str] | None = None) -> None:
        log = open(self.log_dir / f"{name}.log", "ab")
        self.items[name] = subprocess.Popen(  # noqa: S603
            argv,
            cwd=ROOT,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    def alive(self, name: str) -> bool:
        proc = self.items.get(name)
        return proc is not None and proc.poll() is None

    def stop(self, name: str, sig: int = signal.SIGTERM, wait: float = 10.0) -> float:
        proc = self.items.get(name)
        if proc is None or proc.poll() is not None:
            return 0.0
        started = time.monotonic()
        proc.send_signal(sig)
        try:
            proc.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        return round(time.monotonic() - started, 3)

    def stop_all(self) -> None:
        for name in list(self.items):
            self.stop(name, wait=5)


def http(method: str, url: str, body: Any = None, key: str | None = API_KEY) -> tuple[int, Any]:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method)  # noqa: S310 - http only
    req.add_header("Content-Type", "application/json")
    if key:
        req.add_header("X-API-Key", key)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 - local URL
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, None


def wait_http(url: str, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2)  # noqa: S310 - local URL
            return True
        except (urllib.error.URLError, OSError):
            time.sleep(0.5)
    return False


def person_box(video: Path) -> tuple[int, int, int, int]:
    """Largest detected person in the first frame of ``video`` (640x360)."""
    import cv2
    from app.models.yolo import create_person_detector

    cap = cv2.VideoCapture(str(video))
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise RuntimeError("cannot read the smoke clip")  # noqa: TRY003
    detections = [d for d in create_person_detector().detect(frame) if d.label == "person"]
    if not detections:
        raise RuntimeError("no person found in the smoke scene")  # noqa: TRY003
    best = max(detections, key=lambda d: (d.x2 - d.x1) * (d.y2 - d.y1))
    return best.x1, best.y1, best.x2, best.y2


def zone_polygon(box: tuple[int, int, int, int]) -> list[list[float]]:
    x1, y1, x2, y2 = box
    top = y1 + (y2 - y1) * 0.5
    left, right = max(0, x1 - 12), min(639, x2 + 12)
    bottom = min(359, y2 + 12)
    return [[left, top], [right, top], [right, bottom], [left, bottom]]


def write_config(path: Path) -> None:
    path.write_text(
        """# Smoke-test camera file.  Local relay URLs; no real site data.
[[cameras]]
camera_id = "cam1"
name = "Smoke camera 1 (crowd scene)"
rtsp_url = "rtsp://127.0.0.1:8554/cam1"
username_env = "SMOKE_CAM1_USER"
password_env = "SMOKE_CAM1_PASSWORD"
calibration_version = "smoke-cal-1"

[[cameras]]
camera_id = "cam2"
name = "Smoke camera 2 (bus scene)"
rtsp_url = "rtsp://127.0.0.1:8554/cam2"
calibration_version = "smoke-cal-1"
""",
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--work", default="/tmp/smoke")  # noqa: S108 - local workspace
    parser.add_argument("--report", default="docs/verification/rtsp_smoke.json")
    parser.add_argument("--timeline", default="/tmp/smoke/timeline.json")  # noqa: S108
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--max-gap",
        type=float,
        default=1.0,
        help="OBSERVATION_MAX_GAP_SECONDS for this run (default: the application default)",
    )
    args = parser.parse_args(argv)

    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    clips = build_clips(work)
    cfg = work / "cameras.toml"
    write_config(cfg)
    db_path = work / "smoke.db"
    if db_path.exists():
        db_path.unlink()
    sdp = {"cam1": work / "cam1.sdp", "cam2": work / "cam2.sdp"}
    secrets = [CAM1_PASS, SECRET, API_KEY]

    procs = Procs(work)
    base = f"http://127.0.0.1:{args.port}"
    env = {
        **os.environ,
        "DEMO_MODE": "false",
        "API_KEY": API_KEY,
        "SECRET_KEY": SECRET,
        "DATABASE_URL": f"sqlite:///{db_path.as_posix()}",
        "CAMERA_CONFIG_PATH": str(cfg),
        "DETECTOR_BACKEND": "yolo",
        "INFERENCE_WORKERS": "2",
        "SMOKE_CAM1_USER": CAM1_USER,
        "SMOKE_CAM1_PASSWORD": CAM1_PASS,
        "INGEST_SHUTDOWN_SECONDS": "10",
        "OBSERVATION_MAX_GAP_SECONDS": str(args.max_gap),
        "PYTHONUNBUFFERED": "1",
    }
    timeline: list[dict[str, Any]] = []
    observed_limits: dict[str, Any] = {}  # thresholds as the running app reports them
    events: list[dict[str, Any]] = []
    t0 = time.monotonic()

    def mark(name: str, **extra: Any) -> None:
        events.append({"t": round(time.monotonic() - t0, 2), "event": name, **extra})

    report: dict[str, Any] = {}
    boxes: dict[str, tuple[int, int, int, int]] = {}
    try:
        procs.start(
            "relay",
            [
                PY,
                "scripts/rtsp_loopback.py",
                "--listen",
                "127.0.0.1:8554",
                "--path",
                f"/cam1:5004:{sdp['cam1']}",
                "--path",
                f"/cam2:5006:{sdp['cam2']}",
            ],
        )
        time.sleep(0.5)
        publisher_argv = {
            name: [
                ffmpeg_exe(),
                "-re",
                "-stream_loop",
                "-1",
                "-loglevel",
                "warning",
                "-i",
                str(clips[name]),
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-tune",
                "zerolatency",
                "-g",
                "10",
                "-x264-params",
                "repeat-headers=1",
                "-f",
                "rtp",
                "-sdp_file",
                str(sdp[name]),
                f"rtp://127.0.0.1:{5004 if name == 'cam1' else 5006}",
            ]
            for name in ("cam1", "cam2")
        }
        for name in ("cam1", "cam2"):
            procs.start(f"pub_{name}", publisher_argv[name])
        # The SDP is written when each publisher starts.
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not all(p.exists() for p in sdp.values()):
            time.sleep(0.2)
        mark("publishers_started")

        procs.start(
            "app",
            [
                PY,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(args.port),
                "--log-level",
                "info",
            ],
            env=env,
        )
        if not wait_http(f"{base}/health", 120):
            raise RuntimeError("application did not start")  # noqa: TRY003
        mark("app_ready")

        boxes.update({"cam1": person_box(clips["cam1"]), "cam2": person_box(clips["cam2"])})
        for name in ("cam1", "cam2"):
            status, body = http(
                "POST",
                f"{base}/zones",
                {
                    "zone_id": f"{name}-zone",
                    "name": f"{name} person zone",
                    "polygon": zone_polygon(boxes[name]),
                    "reference_width": 640,
                    "reference_height": 360,
                    "camera_id": name,
                    "calibration_version": "smoke-cal-1",
                    "confirmation_duration_seconds": 2.0,
                },
            )
            if status != 201:
                raise RuntimeError(f"zone create failed for {name}: {status}")  # noqa: TRY003
            mark(
                "zone_created", camera=name, box=list(boxes[name]), geometry=body["geometry_status"]
            )

        # Anonymous and wrong-key requests must be refused in production mode.
        report["auth_checks"] = {
            "no_key": http("GET", f"{base}/ingest/health", key=None)[0],
            "wrong_key": http("GET", f"{base}/ingest/health", key="wrong")[0],
            "valid_key": http("GET", f"{base}/ingest/health")[0],
        }

        def sample() -> dict[str, Any]:
            _, health = http("GET", f"{base}/ingest/health")
            elapsed = round(time.monotonic() - t0, 2)
            row = {
                "t": elapsed,
                "cameras": {
                    c["camera_id"]: {
                        k: c.get(k)
                        for k in (
                            "state",
                            "reason_code",
                            "last_error_code",
                            "retry_count",
                            "frames_received",
                            "frames_processed",
                            "frames_dropped",
                            "processed_fps",
                            "receive_to_processing_p95_ms",
                            "last_frame_age_seconds",
                            "last_processed_age_seconds",
                            "session_number",
                        )
                    }
                    for c in health["cameras"]
                },
            }
            for c in health["cameras"]:
                if c.get("limits"):
                    observed_limits.update(c["limits"])
            timeline.append(row)
            return row

        def wait_for(predicate: Any, timeout: float, label: str) -> float | None:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                row = sample()
                if predicate(row):
                    mark(label)
                    return round(time.monotonic() - t0, 2)
                time.sleep(1.0)
            mark(f"{label}_TIMEOUT")
            return None

        def cam_state(row: dict[str, Any], cam: str) -> str | None:
            return row["cameras"].get(cam, {}).get("state")

        def incidents(cam: str) -> list[dict[str, Any]]:
            _, body = http("GET", f"{base}/incidents?camera_id={cam}")
            return body or []

        # Phase 1: both cameras online; cam1 completes a visit (confirm, then exit).
        wait_for(
            lambda r: cam_state(r, "cam1") == "online" and cam_state(r, "cam2") == "online",
            60,
            "both_online",
        )
        wait_for(
            lambda r: any(i["condition_state"] == "active" for i in incidents("cam1")),
            60,
            "cam1_incident_active",
        )
        wait_for(
            lambda r: any(i["condition_state"] == "ended" for i in incidents("cam1")),
            90,
            "cam1_incident_ended",
        )
        report["healthy_exit_incidents"] = [
            {k: i[k] for k in ("condition_state", "duration_seconds", "interruption_reason")}
            for i in incidents("cam1")
        ]

        # Phase 2: the relay drops every RTSP connection.  Both cameras reconnect.
        mark("inject_drop_connections")
        procs.items["relay"].send_signal(signal.SIGUSR1)
        drop_at = time.monotonic()
        wait_for(
            lambda r: cam_state(r, "cam1") in ("offline", "stale"), 30, "cam1_degraded_after_drop"
        )
        wait_for(
            lambda r: cam_state(r, "cam1") == "online" and cam_state(r, "cam2") == "online",
            60,
            "both_recovered_after_drop",
        )
        report["drop_recovery_seconds"] = round(time.monotonic() - drop_at, 2)

        # Phase 3: an outage during an active incident (publisher stopped).
        wait_for(
            lambda r: any(i["condition_state"] == "active" for i in incidents("cam1")),
            60,
            "cam1_active_before_outage",
        )

        def interrupted(cam: str) -> int:
            return sum(
                1 for inc in incidents(cam) if inc["condition_state"] == "observation_unavailable"
            )

        mark("inject_publisher_stop_cam1")
        base_interrupted = interrupted("cam1")
        stop_at = time.monotonic()
        procs.stop("pub_cam1", sig=signal.SIGKILL, wait=5)
        wait_for(lambda r: cam_state(r, "cam1") == "offline", 40, "cam1_offline")
        wait_for(lambda r: interrupted("cam1") > base_interrupted, 40, "cam1_incident_interrupted")
        report["cam1_outage_offline_seconds"] = round(
            next(e["t"] for e in events if e["event"] == "cam1_offline") - (stop_at - t0), 2
        )
        report["cam1_outage_interruption_seconds"] = round(
            next(e["t"] for e in events if e["event"] == "cam1_incident_interrupted")
            - (stop_at - t0),
            2,
        )
        report["outage_incidents"] = [
            {k: i[k] for k in ("condition_state", "interruption_reason", "ended_at")}
            for i in incidents("cam1")
        ]

        # Phase 4: cam2 keeps running while cam1 is restarted; then cam2 fails alone.
        mark("restart_publisher_cam1")
        procs.start("pub_cam1", publisher_argv["cam1"])
        wait_for(lambda r: cam_state(r, "cam1") == "online", 60, "cam1_recovered")
        mark("inject_publisher_stop_cam2")
        stop2 = time.monotonic()
        procs.stop("pub_cam2", sig=signal.SIGKILL, wait=5)
        wait_for(lambda r: cam_state(r, "cam2") == "offline", 40, "cam2_offline")
        cam1_during = [row["cameras"]["cam1"]["state"] for row in timeline[-3:]]
        report["cam2_outage_offline_seconds"] = round(
            next(e["t"] for e in events if e["event"] == "cam2_offline") - (stop2 - t0), 2
        )
        report["cam1_state_while_cam2_offline"] = cam1_during
        procs.start("pub_cam2", publisher_argv["cam2"])
        wait_for(lambda r: cam_state(r, "cam2") == "online", 60, "cam2_recovered")

        summary: dict[str, dict[str, int]] = {}
        for cam in ("cam1", "cam2"):
            counts: dict[str, int] = {}
            for inc in incidents(cam):
                key = f"{inc['condition_state']}:{inc.get('interruption_reason') or '-'}"
                counts[key] = counts.get(key, 0) + 1
            summary[cam] = counts
        report["incident_summary"] = summary

        # Shutdown: SIGINT to the application, measured.
        for _ in range(5):
            sample()
        mark("shutdown_requested")
        shutdown_seconds = procs.stop("app", sig=signal.SIGINT, wait=30)
        report["shutdown_seconds"] = shutdown_seconds
        mark("app_exited", seconds=shutdown_seconds)
    finally:
        procs.stop_all()
        timeline_path = Path(args.timeline)
        timeline_path.parent.mkdir(parents=True, exist_ok=True)
        timeline_path.write_text(json.dumps({"events": events, "samples": timeline}, indent=1))

    report.update(collect_report(work, timeline, events, boxes, secrets, observed_limits))
    out = Path(args.report)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("credentials_absent", "checks") if k in report}))
    return 0 if report.get("credentials_absent") else 1


def report_outage_outcome_is_interruption(report: dict[str, Any]) -> bool:
    """True when an outage left at least one incident interrupted and none marked ended.

    An interrupted incident has no end time: the outage did not confirm an exit.
    """
    outcomes = report.get("outage_incidents", [])
    interrupted = [o for o in outcomes if o.get("condition_state") == "observation_unavailable"]
    return bool(interrupted) and all(o.get("ended_at") is None for o in interrupted)


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))], 1)


def collect_report(
    work: Path,
    timeline: list[dict[str, Any]],
    events: list[dict[str, Any]],
    boxes: dict[str, tuple[int, int, int, int]],
    secrets: list[str],
    limits: dict[str, Any],
) -> dict[str, Any]:
    cpu = ""
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    mem_kb = 0
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal"):
                mem_kb = int(line.split()[1])
                break
    except OSError:
        pass
    processed: dict[str, Any] = {}
    for cam in ("cam1", "cam2"):
        rows = [row["cameras"][cam] for row in timeline if cam in row["cameras"]]
        if not rows:
            continue
        online = [r for r in rows if r["state"] == "online" and r.get("processed_fps")]
        fps = sorted(r["processed_fps"] for r in online)
        p95_all = [
            r["receive_to_processing_p95_ms"]
            for r in rows
            if r.get("receive_to_processing_p95_ms") is not None
        ]
        final = rows[-1]
        processed[cam] = {
            "frames_received": final["frames_received"],
            "frames_processed": final["frames_processed"],
            "frames_dropped": final["frames_dropped"],
            "processed_fps_online_median": round(fps[len(fps) // 2], 2) if fps else None,
            "receive_to_processing_p95_ms_final": final.get("receive_to_processing_p95_ms"),
            "receive_to_processing_p95_ms_max_including_warmup": (
                max(p95_all) if p95_all else None
            ),
            "retry_count": final["retry_count"],
            "session_number_final": final["session_number"],
        }
    # Credentials must not appear in any artefact the run produced.
    leaks: list[str] = []
    for path in [*work.glob("*.log"), work / "timeline.json", work / "cameras.toml"]:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for secret in secrets:
            if secret and secret in text:
                leaks.append(f"{path.name}:{secret[:4]}***")
    checks = {
        "both_online": any(e["event"] == "both_online" for e in events),
        "cam1_incident_ended": any(e["event"] == "cam1_incident_ended" for e in events),
        "drop_recovered": any(e["event"] == "both_recovered_after_drop" for e in events),
        "outage_interrupts_active": any(e["event"] == "cam1_incident_interrupted" for e in events),
        "cam2_independent": any(e["event"] == "cam2_offline" for e in events)
        and any(e["event"] == "cam1_recovered" for e in events),
        "cam2_recovered": any(e["event"] == "cam2_recovered" for e in events),
        "no_timeouts": not any(e["event"].endswith("TIMEOUT") for e in events),
    }
    return {
        "environment": {
            "cpu": cpu,
            "logical_cpus": os.cpu_count(),
            "memory_mb": round(mem_kb / 1024),
            "gpu": "none detected",
            "python": platform.python_version(),
            "platform": platform.platform(),
            "publisher": "local ffmpeg (imageio-ffmpeg) to local relay; no physical camera",
            "input": "640x360 H.264 at 10 fps",
            "model": "yolo26n.pt (Ultralytics YOLO, CPU)",
            "inference_workers": 2,
            "thresholds": {
                "offline_after_s": limits.get("offline_after_seconds"),
                "stale_frame_s": limits.get("stale_frame_seconds"),
                "max_gap_s": limits.get("max_observation_gap_seconds"),
            },
            "rtsp_read_timeout_s": 5.0,
        },
        "zone_person_boxes": {k: list(v) for k, v in boxes.items()},
        "processing": processed,
        "events": events,
        "checks": checks,
        "credentials_absent": not leaks,
        "credential_leaks": leaks,
    }


if __name__ == "__main__":
    sys.exit(main())
