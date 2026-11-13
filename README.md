# Pyrgos

Computer vision safety-monitoring service for construction sites.

Pyrgos watches site cameras and flags:

* **PPE violations** — workers missing hard hats, safety vests, or safety boots
* **Danger-zone violations** — persons inside cordoned-off areas (open excavations, crane swing radii, active plant zones)

## Architecture

```mermaid
graph TD
    subgraph "Site Network"
        CAM[Site Cameras<br/>RTSP / IP cameras]
        EDGE[Edge Device<br/>Pyrgos service]
    end

    subgraph "Pyrgos Service"
        API[FastAPI REST API]
        PIPE[Safety Pipeline]
        DET[YOLO Person Detector]
        PPE[PPE Rule Engine]
        ZONE[Danger Zone Monitor]
    end

    subgraph "State"
        ALERTS[Violation Alerts<br/>In-memory store]
        ZONES[Danger Zones<br/>Polygon geofences]
        CAMS[Cameras<br/>Registry]
    end

    CAM -->|Video frames| EDGE
    EDGE -->|Upload| API
    API --> PIPE
    PIPE --> DET
    PIPE --> PPE
    PIPE --> ZONE
    PPE --> ALERTS
    ZONE --> ALERTS
    ZONES --> ZONE
    CAMS --> API
```

### Module responsibility map

| Module | Responsibility |
|--------|---------------|
| `app/api/routes.py` | REST API endpoints, request validation, dependency injection |
| `app/services/pipeline.py` | Frame processing orchestration: detect → evaluate PPE → evaluate zones |
| `app/services/frame_processing.py` | Shared track → zone → incident path used by webcam and replay |
| `app/services/replay.py` | Deterministic replay of fixtures and recorded video, with scoring and reports |
| `app/models/detector.py`, `app/models/yolo.py` | Person detection backends and PPE rule engine |
| `app/models/zones.py` | Polygon danger zones with point-in-polygon violation checks |
| `app/repositories/memory.py` | Thread-safe in-memory repositories (alerts, cameras, pipeline provider) |
| `app/main.py` | App wiring: logging, exception handlers, lifespan, route mounting |
| `app/config.py` | Pydantic settings with production validation |
| `app/logging.py` | Structured JSON logging configuration |

## Quick start

### Local development

```bash
# Clone
git clone https://github.com/Dry3ye/PyrgosSurveilance.git
cd PyrgosSurveilance

# Create a virtualenv and install runtime dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Install dev + test dependencies (linting, type-checking, tests)
pip install -r requirements-dev.txt -r requirements-test.txt

# Copy config and review
cp .env.example .env

# Run the service
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open http://localhost:8000/dashboard for the web UI, or POST an image to
`http://localhost:8000/process` to run the safety pipeline on a single frame.

### Live webcam person detection

Start the service, then open **http://localhost:8000/webcam** in your browser:

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

1. Select your camera (or leave Default camera selected).
2. Click **Start webcam** and allow camera permission.
3. Stand far enough back for your head and feet to be visible. Have other
   people walk through the frame to test multiple simultaneous detections.
4. Green boxes and the current person count appear on the analysed image.
5. Click **Stop** to release the webcam, or select another camera after stopping.

This page uses `/ws/people` for **real person-only detection**. It does not
simulate PPE or create safety alerts. The existing `/ws/process` safety pipeline
endpoint remains available separately. Outside demo mode, enter your configured
`API_KEY` in the page; it is sent inside the WebSocket message, not the URL.
Use HTTPS when accessing the service from another computer. Browsers permit
camera access on localhost without HTTPS. The webcam is on the computer running
the browser, so Docker needs no USB device mapping for this page.

#### Person detector

**YOLO26n** is the default person detector for both the safety pipeline and
webcam. It uses a COCO-pretrained model. `requirements.txt` includes
Ultralytics. To download and warm the model before opening the webcam page:

```bash
pip install -r requirements.txt
python -c 'from ultralytics import YOLO; import numpy as np; YOLO("yolo26n.pt").predict(np.zeros((640,640,3), dtype=np.uint8), device="cpu", verbose=False)'
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

If you installed dependencies before this fix, rerun `pip install -r requirements.txt`
in your virtual environment. YOLO26 requires Ultralytics
8.4 or newer; older versions can load the weights but return incorrect classes.

The `yolo26n.pt` weights (about 5.5 MB) are tracked in this repository at the
root, so the default `YOLO_MODEL=yolo26n.pt` works offline from a checkout. If the
file is missing, download it from the URL in `.env.example`. Ultralytics fetches
its own dependencies (PyTorch) on install; expect a large download on first setup.
For offline use with a different model, set `YOLO_MODEL` to the local model path. With
Docker, mount a downloaded model file and set `YOLO_MODEL` to its container path,
or allow the container to download it on first use.
`YOLO_DEVICE=0` selects an NVIDIA GPU when a compatible PyTorch/CUDA installation
is available. CPU is the default. `YOLO_IMAGE_SIZE=640` controls inference input
size. Set `DETECTOR_BACKEND=hog` to use the lightweight OpenCV HOG detector.

Both the safety pipeline and the person-only webcam page use the selected
backend. This YOLO adapter returns only COCO persons; it does **not** recognize
hard hats, vests, boots, or worker identity. A separately trained PPE detector
and PPE-to-person association remain future work. Benchmark actual footage
before making accuracy or FPS claims.

HOG works best with full-body views; YOLO is the recommended starting point for
more varied poses and multiple people. Neither guarantees detection of every
person. Counts describe the current frame, not unique visitors or tracking IDs.
Only one image is in flight per browser, avoiding a stale frame backlog. Boxes
are drawn on the exact image analysed by the server. Preview refresh rate
depends on detection speed. Models are loaded per connection and predictions
are serialized per model instance; start with one camera when testing memory use.

Upstream references: [Ultralytics README and model documentation](https://github.com/ultralytics/ultralytics)
and [licensing](https://www.ultralytics.com/license). The Ultralytics
software/model licensing is separate from this repository's MIT license; assess
the applicable AGPL-3.0 or Enterprise terms before distributing a product.

### Replay recorded video

Use replay to reproduce zone incidents from a recorded clip, through the same
tracker, zone rules, and incident store as the live webcam path. Replay uses
explicit frame timestamps (`frame_index / fps`), so repeated runs with the same
inputs produce the same events.

Two checks are available:

```bash
# 1. Fixed-detection fixture (no model, fast). Lifecycle assertions run in the test suite.
python -m app.services.replay --fixture tests/fixtures/replay/zone_lifecycle.json \
  --report docs/replay/zone_lifecycle_report.md

# 2. Model-backed run over a recorded clip (YOLO on CPU by default).
python -m app.services.replay --video path/to/clip.avi \
  --zones docs/replay/vtest_zones.json --detector yolo \
  --report docs/replay/vtest_smoke_report.md --json replay.json
```

Replay writes its own SQLite file under `data/replay/` (git-ignored) and deletes
it before each run. Zone polygons are **pixel coordinates in a reference frame**: each zone carries `reference_width` and `reference_height`, and the replay scales the polygon to each frame's size. A zone without reference dimensions is uncalibrated and produces no decisions in replay. The fixture `zone_lifecycle.json` is drawn at 640×360 and includes a resolution-invariance check at 2× and 0.5×.
Use `--max-frames` for a quick check and `--fps` if the container frame rate is
wrong. The model-backed smoke test runs only when `PYRGOS_REPLAY_VIDEO` is set:
`PYRGOS_REPLAY_VIDEO=path/to/clip.avi pytest tests/integration/test_replay_smoke.py`.

The fixture generator is `tests/fixtures/replay/make_zone_lifecycle.py`. The report
at `docs/replay/REPORT.md` records the model, hardware, clip, and timing.

### Docker

```bash
docker compose up --build
```

The service will be available at http://localhost:8000.

## Configuration

Copy `.env.example` to `.env` and adjust as needed:

| Variable | Default | Description |
|----------|---------|-------------|
| `APP_NAME` | `Pyrgos` | Service name |
| `DEBUG` | `false` | Enable debug mode (auto-reload, verbose logging) |
| `DEMO_MODE` | `true` | Synthesize PPE observations for demo (disable in production) |
| `DETECTION_CONFIDENCE` | `0.25` | Person detection confidence threshold (0–1) |
| `MAX_CAMERAS` | `16` | Maximum number of registered cameras |
| `HOST` | `0.0.0.0` | Bind address |
| `PORT` | `8000` | HTTP port |
| `SECRET_KEY` | *(required if `DEMO_MODE=false`)* | Secret key for production deployments |
| `DETECTION_WORKERS` | `4` | Thread pool size for CPU-bound CV detection |
| `CACHE_TTL_SECONDS` | `30` | TTL for frame-result cache (seconds) |
| `CACHE_MAX_SIZE` | `1000` | Max entries in frame-result cache |

**Important:** When `DEMO_MODE=false`, you must set `SECRET_KEY` or the service will refuse to start.

## API

FastAPI automatically generates OpenAPI documentation at `http://localhost:8000/docs`.

| Endpoint | Method | Description |
|---|---|---|
| `/` | GET | Health check |
| `/health` | GET | Health check |
| `/process` | POST | Upload an image frame; returns detections + violations |
| `/cameras` | GET | List registered cameras |
| `/cameras` | POST | Register a new site camera |
| `/alerts` | GET | Recent PPE / danger-zone violations |
| `/zones` | GET | List configured danger zones |
| `/zones` | POST | Create a new danger zone (optional `reference_width` + `reference_height`) |
| `/zones/{zone_id}` | DELETE | Remove a danger zone |
| `/dashboard` | GET | Web UI |

### Example: Upload a frame for analysis

```bash
curl -X POST http://localhost:8000/process \
  -F "file=@site_photo.jpg"
```

Response:

```json
{
  "frame_id": "frame_000001",
  "timestamp": 1793621425.79,
  "detections": [
    {
      "label": "person",
      "confidence": 0.91,
      "bbox": [100, 100, 200, 300],
      "center": [150, 200]
    }
  ],
  "ppe_violations": [
    {
      "type": "ppe_violation",
      "person_bbox": [100, 100, 200, 300],
      "missing_ppe": ["hard_hat", "safety_vest"],
      "severity": "high"
    }
  ],
  "zone_violations": [],
  "processing_ms": 84.5
}
```

### Example: Create a danger zone

```bash
curl -X POST http://localhost:8000/zones \
  -H 'Content-Type: application/json' \
  -d '{
    "zone_id": "zone-excav-1",
    "name": "Open excavation",
    "polygon": [[100, 100], [400, 100], [400, 400], [100, 400]],
    "reference_width": 640,
    "reference_height": 360,
    "severity": "high",
    "active": true
  }'
```

`polygon` vertices are pixels of the reference frame, which is the image size you drew the zone on. Send `reference_width` and `reference_height` together, or omit both. A zone without them is **uncalibrated**: the webcam keeps its historical behaviour, but RTSP and replay produce no decisions for it. Response fields `reference` and `geometry_status` (`calibrated` or `uncalibrated`) show which applies. Zones are suspended when the frame's aspect ratio changes. Moving the camera or changing its crop or rotation requires revalidating the zone.

## Demo mode

Demo mode is enabled by default (`DEMO_MODE=true`). In this mode:

* PPE observations (hard hat, safety vest, safety boots) are **synthesised** around detected persons using randomised probabilities — they are **not** real detections.
* This lets you demonstrate the full pipeline without a trained PPE model or physical cameras.
* A warning banner appears on the dashboard.

**Never rely on demo-mode PPE data for real safety decisions.** Set `DEMO_MODE=false` and wire in a trained PPE detection model for production deployments.

## Testing

```bash
# Install test dependencies
pip install -r requirements-test.txt

# Run the test suite with coverage
pytest

# Run with verbose output
pytest -v

# Run only unit tests
pytest tests/unit

# Run only integration tests
pytest tests/integration
```

The project enforces a minimum coverage of 80% (`--cov-fail-under=80`).

### Load testing

```bash
# Start the server in one terminal
uvicorn app.main:app --host 0.0.0.0 --port 8000

# Run the load test in another
python tests/load_test.py
```

## Code quality

The project uses `ruff` (linting + formatting) and `mypy` (strict type checking):

```bash
# Install dev dependencies
pip install -r requirements-dev.txt

# Lint
ruff check .

# Format check
ruff format --check .

# Type check
mypy app/

# Auto-fix and format
ruff check --fix .
ruff format .
```

Pre-commit hooks are configured in `.pre-commit-config.yaml`. Install them with:

```bash
pre-commit install
```

## CI/CD

GitHub Actions runs on every push and pull request:

* **Lint** — ruff check + ruff format check
* **Type check** — mypy strict mode
* **Test** — pytest with coverage gate (80%)
* **Docker build** — builds the container image (depends on lint, type-check, test)

## Deployment

### Production checklist

1. Set `DEMO_MODE=false` in `.env`
2. Set a strong `SECRET_KEY`
3. Set `DEBUG=false`
4. Replace the demo PPE synthesis in `app/models/detector.py` with a trained PPE detection model (e.g. YOLOv8)
5. Replace in-memory repositories with a database (PostgreSQL/TimescaleDB recommended)
6. Wire RTSP camera ingestion into `app/services/pipeline.py`
7. Deploy behind HTTPS with authentication
8. Set `DETECTION_WORKERS` to match your CPU core count
9. Tune `CACHE_TTL_SECONDS` based on camera frame rates

### Docker production deployment

```bash
docker compose up -d --build
```

The `docker-compose.yml` mounts `./data` for persistent state and exposes port 8000.

## Project structure

```
Pyrgos/
├── app/
│   ├── api/routes.py        # REST API endpoints
│   ├── config.py            # Pydantic settings
│   ├── logging.py           # Structured JSON logging
│   ├── main.py              # App wiring & exception handlers
│   ├── models/
│   │   ├── detector.py      # Detection backends & PPE engine
│   │   └── zones.py         # Danger zone geofences
│   ├── repositories/
│   │   └── memory.py        # Thread-safe in-memory stores
│   └── services/
│       ├── frame_processing.py  # Shared track → zone → incident path
│       ├── pipeline.py      # Frame processing pipeline
│       └── replay.py        # Deterministic replay and reports
├── tests/
│   ├── fixtures/replay/     # Replay fixture and generator
│   ├── unit/                # Unit tests (zones, pipeline, detector)
│   └── integration/         # API integration tests
├── dashboard/
│   └── index.html           # Web UI
├── .github/workflows/ci.yml # CI/CD pipeline
├── .pre-commit-config.yaml  # Pre-commit hooks
├── docker-compose.yml       # Docker deployment
├── Dockerfile               # Container image
├── pyproject.toml           # Ruff, mypy, pytest config
├── requirements.txt         # Runtime dependencies (pinned)
├── requirements.lock        # Fully pinned transitive dependencies
├── requirements-dev.txt     # Linting + type-checking deps
├── requirements-test.txt    # Test dependencies
├── .env.example             # Configuration template
└── README.md                # This file
```

## License

MIT License — see [LICENSE](LICENSE).
