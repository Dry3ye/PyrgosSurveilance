# RTSP ingestion (Phase 2B–2C)

This document covers the live RTSP path: configuration, run instructions, the
migration, the health contract, and the verification report. It describes the
behaviour the code and tests show today. Field accuracy is not claimed.

Out of scope here: evidence recording, the operator review UI, field accuracy,
real PPE detection, and multi-person pose.

## 1. Status and scope

* Each RTSP camera is opt-in. It is ingested only if it has an entry in the camera
  TOML file and `enabled = true`.
* Each camera has its own reader thread, processing thread, one-slot latest-frame
  buffer, tracker session, and zone session. Inference runs on a shared bounded
  pool (`INFERENCE_WORKERS`).
* Workers start and stop in the FastAPI lifespan (`app/main.py`).
* Zones are evaluated only when the geometry is valid for the current framing.
  Zones that are not valid are reported separately from capture health.
* The webcam WebSocket response and configuration are unchanged.

## 2. Migration procedure

Migration revision `5b1e7c9d2a80` (Phase 2B) follows `3f9c2a7b1d4e` (Phase 2A). It is
additive and idempotent. It adds `incidents.last_observed_at`,
`incidents.interrupted_at`, `incidents.interruption_reason`, and
`zones.calibration_version`. Full details are in `docs/MIGRATIONS.md`.

Procedure for an existing site database:

1. Stop the service.
2. Back up the database file. For SQLite, copy `pyrgos.db` (or the file named in
   `DATABASE_URL`) to a dated name.
3. Run `alembic upgrade head` with the same `DATABASE_URL` the service uses.
4. Confirm the revision: `alembic current` must print `5b1e7c9d2a80 (head)`.
5. Start the service.

What the upgrade does to existing data:

* Existing incidents get NULL interruption fields, meaning "never interrupted".
* Existing zones get a NULL `calibration_version`.
* Existing zones have NULL reference dimensions if they were created before Phase
  2A. They are **uncalibrated**. The webcam keeps evaluating them as raw pixels.
  RTSP produces no decisions for them until an operator recreates or revalidates
  them with reference dimensions.

Rollback: `alembic downgrade 3f9c2a7b1d4e` drops only the four new columns. Restore
the backup only if data written after the upgrade must be undone.

Tested: `tests/integration/test_migrations.py` upgrades a database built at the
Phase 2A head, checks that rows are preserved, and checks that the interruption
fields start NULL.

### Revalidation rule for zones

Zone polygons are pixel polygons. Each zone stores a reference width and height
that must be set together. For RTSP, an operator must confirm the reference
dimensions before a legacy zone is evaluated.

* A change in aspect ratio, crop, or rotation suspends the camera's zones.
* Repositioning the camera requires revalidating every zone on it.
* A calibration change (`calibration_version`) interrupts open conditions for that
  camera's zones with reason `calibration_changed`.

## 3. Camera configuration

The file is `docs/examples/cameras.example.toml`. It contains placeholder values
only. Copy it outside the repository and set `CAMERA_CONFIG_PATH` to the copy.

```toml
[[cameras]]
camera_id = "cam_north"
name = "North gate (placeholder)"
enabled = true
rtsp_url = "rtsp://cam-north.site.example:554/stream1"   # no credentials in the URL
username_env = "PYRGOS_CAM_NORTH_USER"                     # names an environment variable
password_env = "PYRGOS_CAM_NORTH_PASSWORD"                 # names an environment variable
calibration_version = "YYYY-MM-DD"
open_timeout_seconds = 5.0
read_timeout_seconds = 5.0
```

Rules enforced by the loader (`app/services/camera_config.py`):

* A URL that contains credentials is rejected. The error does not echo the URL.
* Errors name the field or the environment variable, never its value.
* `ResolvedSource` keeps the authenticated URL out of `repr`.
* Stream URLs and credentials never appear in API responses, browser payloads,
  logs, or health output.

### Settings

| Setting (env var) | Default | Purpose |
|---|---|---|
| `CAMERA_CONFIG_PATH` | empty | TOML file. Empty means no RTSP cameras. |
| `OBSERVATION_MAX_GAP_SECONDS` | 1.0 | Processing gap that ends a tracking session. |
| `CAMERA_OFFLINE_SECONDS` | 5.0 | No new frame for this long means offline. |
| `STALE_FRAME_SECONDS` | 1.0 | No processed frame for this long means stale. |
| `RTSP_OPEN_TIMEOUT_SECONDS` | 5.0 | Bound on opening a stream. |
| `RTSP_READ_TIMEOUT_SECONDS` | 5.0 | Bound on a read without a frame. |
| `RTSP_BACKOFF_INITIAL_SECONDS` | 1.0 | First reconnect delay. |
| `RTSP_BACKOFF_MAX_SECONDS` | 30.0 | Reconnect delay cap. |
| `RTSP_BACKOFF_JITTER` | 0.2 | Random jitter fraction on each delay. |
| `INFERENCE_WORKERS` | 2 | Shared inference pool size (1–8). |
| `INFERENCE_TIMEOUT_SECONDS` | 10.0 | Deadline for one inference call. |
| `INGEST_SHUTDOWN_SECONDS` | 10.0 | Bound on the shutdown join. |
| `API_KEY` | empty | Required when `DEMO_MODE=false`. Sent as `X-API-Key`. |

## 4. Run instructions

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
alembic upgrade head
export API_KEY='<set a long random value>'
export CAMERA_CONFIG_PATH=/etc/pyrgos/cameras.toml
export PYRGOS_CAM_NORTH_USER='<camera user>'
export PYRGOS_CAM_NORTH_PASSWORD='<camera password>'
export DEMO_MODE=false
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Check the live health endpoint with the key:

```bash
curl -s -H "X-API-Key: $API_KEY" http://localhost:8000/ingest/health
```

Without `API_KEY` the endpoint returns 401. The key is never echoed.

Local smoke test, no physical camera (requires the dev dependencies and
`imageio-ffmpeg`):

```bash
python scripts/rtsp_smoke.py --max-gap 1.0 --report docs/verification/rtsp_smoke_gap1.0.json
```

The script starts a local relay (`scripts/rtsp_loopback.py`), two ffmpeg
publishers, and the application. It drives the scenario and writes the report.

## 5. Health contract

`GET /ingest/health` requires `X-API-Key`. It is a read-only endpoint.

```json
{
  "generated_at": "2026-11-14T20:00:00+00:00",
  "inference_workers": 2,
  "cameras": [
    {
      "camera_id": "cam_north",
      "name": "North gate (placeholder)",
      "state": "online",
      "reason_code": null,
      "last_error_code": "read_timeout",
      "retry_count": 2,
      "frames_received": 0,
      "frames_dropped": 0,
      "frames_discarded": 0,
      "frames_repeated": 0,
      "frames_processed": 0,
      "inference_errors": 0,
      "inference_timeouts": 0,
      "last_frame_received_at": "2026-11-14T20:00:00+00:00",
      "last_frame_age_seconds": 0.1,
      "last_processed_at": "2026-11-14T20:00:00+00:00",
      "last_processed_age_seconds": 0.2,
      "processed_fps": 7.1,
      "receive_to_processing_p95_ms": 228.0,
      "stream_resolution": {"width": 640, "height": 360},
      "session_number": 2,
      "threads_abandoned": 0,
      "geometry": {
        "calibration_version": "2026-11-01",
        "zones_not_evaluated": []
      },
      "limits": {
        "max_observation_gap_seconds": 1.0,
        "stale_frame_seconds": 1.0,
        "offline_after_seconds": 5.0
      }
    }
  ]
}
```

The values above are an illustration of the shape, not measured output.

### Fields

* **`state`**, capture health only. Precedence: `stopped`, then `offline`, then
  `stale`, then `connecting`, then `online`.
  * `connecting`: no frame yet, or reconnecting before the first frame.
  * `online`: frames arriving and processed within the limits.
  * `stale`: frames arrive but none are processed within `stale_frame_seconds`.
  * `offline`: no new frame for `offline_after_seconds`, or in reconnect backoff.
  * `stopped`: the service stopped the worker, or the camera is disabled.
* **`reason_code`**, the current cause, cleared on recovery.
  Values: `feed_stalled`, `feed_read_failed`, `read_timeout`, `observation_stale`,
  `inference_timeout`, `inference_error`, `service_stop`, `disabled`.
* **`last_error_code`**, the most recent failure, kept after recovery.
* **`geometry`**, reported apart from capture health. A camera can be `online`
  with zones listed in `zones_not_evaluated`. Reasons include `uncalibrated`,
  `aspect_mismatch`, `invalid_frame`, and `calibration_changed`.
* **Timestamps and counters** are for monitoring. They contain no URLs, hosts,
  or credentials.

## 6. Interruptions and incident outcomes

An outage never looks like an exit.

| Event | What is persisted |
|---|---|
| Healthy exit (person leaves the zone for the exit confirmation time) | Incident `ended`, `interruption_reason` NULL, duration from the frame clock. |
| Outage during an active or pending-clearance incident | Incident `observation_unavailable` with `interrupted_at` and `interruption_reason` (for example `feed_stalled`). The dwell timer stops. It is not counted as an exit. |
| Outage during unconfirmed dwell | Unconfirmed dwell is discarded. The row is `observation_unavailable` with `confirmed_at` unset. |
| Recovery after an outage | A new tracking session starts. Its stored track IDs are distinct from the earlier session. |
| Restart with orphaned incidents | `reconcile_persisted_incidents` closes each orphan once, with reason `service_restart`. |

Dwell is measured on the frame clock, so replays at different resolutions produce
identical dwell times. The wall clock is used only when no frame clock is given.

## 7. Verification report

### 7.1 Environment

| Item | Value |
|---|---|
| Host | 2 vCPU Intel Xeon 2.60 GHz, about 3.9 GB RAM, no GPU detected |
| OS and Python | Linux 6.1 x86_64, Python 3.11.2 |
| Detector | Ultralytics YOLO `yolo26n.pt` on CPU, 2 inference workers |
| Input | 640×360 H.264, 10 fps, local ffmpeg publisher to a local RTSP relay |
| Physical camera | **Not tested.** No hardware was available. |

Every RTSP check below used a **local publisher**. None used hardware.

### 7.2 Automated checks

| Check | Result |
|---|---|
| `ruff check .` and `ruff format --check .` | Passed |
| `mypy app/` (`strict = true`, the CI gate) | Passed, 38 source files |
| `pytest` with coverage gate 80% | 241 passed, 1 skipped (the model smoke test without `PYRGOS_REPLAY_VIDEO`), coverage 86.65% |
| Replay, zone lifecycle fixture | 10/10 expected incident rows pass; exit code 0 |
| Phase 1 replay summary (`docs/replay/REPORT.md`, 6/6) | Not re-run separately. The zone lifecycle fixture above, which contains the same rules, passes 10/10. |
| Same scene at 640×360 and 1280×720 | Identical transitions and dwell (`test_resolution_640x360_and_1280x720_give_same_transitions`, `test_resolution_change_gives_identical_transitions_and_dwell`) |
| Uncalibrated RTSP zones | No decisions; visible as `uncalibrated` (`test_uncalibrated_zones_produce_no_decisions`) |
| Incompatible framing | Zero zone decisions (`test_incompatible_framing_produces_zero_decisions`) |
| Webcam payload compatibility | `tests/integration/test_webcam.py`: 9 passed, including production key checks and invalid-frame recovery |
| Migration on an existing SQLite database | `tests/integration/test_migrations.py` passed |
| Deterministic RTSP failure tests (injected reader and clock) | `tests/unit/test_ingest_core.py`, `tests/integration/test_ingest_threads.py`, `tests/integration/test_ingest_supervisor.py` |
| Camera config loader and example file | `tests/unit/test_camera_config.py`; the example loads with placeholder values |

Deterministic tests cover reconnect, two-camera isolation, bounded shutdown on a
hung read, stale-frame drop, repeated frames, and the outage and restart
semantics.

### 7.3 Live smoke runs (local publisher)

Two runs with the final code and the final smoke script:

| Measure | `--max-gap 1.0` | `--max-gap 3.0` |
|---|---|---|
| All smoke checks | Pass | Pass |
| Both cameras online | Yes | Yes |
| Healthy exit ends the incident | Yes (`ended`, `interruption_reason` NULL) | Yes |
| cam1 outage: offline after publisher stop | **5.02 s** | **15.07 s** |
| cam1 outage: interruption recorded | 5.03 s | 15.07 s |
| cam2 outage: offline after publisher stop | 5.03 s | 15.06 s |
| cam1 stays online while cam2 is offline | Yes | Yes |
| Drop recovery (all RTSP connections dropped) | 8.05 s | 7.06 s |
| Shutdown (SIGTERM to exit) | 1.76 s | 1.52 s |
| cam1 processed FPS (median, online) | 7.15 | 7.38 |
| cam2 processed FPS (median, online) | 5.34 | 4.74 |
| cam1 frames received / processed / dropped | 234 / 159 / 72 | 375 / 298 / 76 |
| cam2 frames received / processed / dropped | 133 / 84 / 48 | 240 / 181 / 56 |
| Receive-to-processing p95, final session | 228 ms (cam1), 230 ms (cam2) | 231 ms (cam1), 250 ms (cam2) |
| Retries per camera | 2 | 2 |
| Auth on `/ingest/health` | no key 401, wrong key 401, valid key 200 | same |
| Credentials or URLs in output | None found (`credential_leaks: []`) | None found |

Reports: `docs/verification/rtsp_smoke_gap1.0.json` and
`docs/verification/rtsp_smoke_gap3.0.json`. Each records the thresholds the app
reported at runtime, the timeline summary, and the event log.

The 5.0 s and 15.1 s offline times are not a configuration difference between the
two runs. They come from how the local stream behaves after the publisher is
killed (section 8).

### 7.4 Two-camera isolation

In both runs, cam2 going offline did not change cam1's state, and cam1 went offline
and recovered without touching cam2. Each camera has its own reader, session
counter, and incident rows.

### 7.5 Shutdown

Shutdown took 1.5–1.8 s with two cameras and the shared pool. This is inside the
`INGEST_SHUTDOWN_SECONDS` bound (10 s). A hung read is covered by a deterministic
test (bounded shutdown on a hung read, `tests/integration/test_ingest_threads.py`).

## 8. Known limitations

1. **Offline detection after a killed publisher varies (5 s or 15 s).** After the
   publisher is killed, the reader sometimes returns decoder output about every
   5 s. Those frames are not bit-identical to the previous frame, so the
   identical-frame rule does not catch them, and each one resets the freshness
   timer. Detection then takes about 15 s, until the read fails. In the other run
   the timer was not reset, and detection took 5 s. A fix would base liveness on
   a stronger signal than the decoder output. This is not implemented. Do not
   quote 5 s as the offline time for real cameras.

2. **Identical frames are not treated as live.** A feed whose decoded frames are
   bit-identical for longer than the read timeout is treated as offline. Real
   sensor noise prevents this in normal operation. A test scene without noise
   triggers it. The smoke clip for the empty scene has added noise for this reason.

3. **Earlier periodic processing stall.** An earlier investigation saw about one
   4–5 s processing pause every 10 s on the local publisher. Its cause was not
   confirmed. The final runs did not re-measure it. The ~20 s reconnect cycle seen
   in one run was traced to identical blank frames (limitation 2), not to the
   processing pause.

4. **Processed FPS is limited by CPU.** On 2 vCPUs with CPU inference, the
   processed rate is 5–7 FPS per camera, against 10 FPS input. Frames are
   dropped at the one-slot buffer. This is expected, but it limits the zone dwell
   resolution for fast motion.

5. **No physical camera.** Field behaviour, network loss on a real site, and
   camera-specific RTSP quirks are not verified. A physical-camera run is required
   before pilot use.

6. **The smoke script's own type checks are not gated.** `scripts/` is outside the
   CI mypy gate (`mypy app/`). `scripts/rtsp_smoke.py` has two type errors: a
   stub-less `imageio_ffmpeg` import and one `Any` return.

7. **Docker image not rebuilt locally.** Docker is not installed in the sandbox.
   The Docker build runs in CI.

## 9. Operator checklist before pilot

* Run the migration on a copy of the production database first.
* Recreate or revalidate every RTSP zone with reference width and height.
* Record the `calibration_version` for each camera.
* Confirm `/ingest/health` shows `online` and `geometry.zones_not_evaluated` is
  empty for each enabled camera.
* Run one camera for a full shift and review incidents, including
  `observation_unavailable` rows, before enabling the second.
* Keep the pilot supervised. Cross-camera identity, face recognition, and automated
  intervention are out of scope.
