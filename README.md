# ObsidianSurveilance

Computer vision safety-monitoring service for construction sites.

ObsidianSurveilance watches site cameras and flags:

* **PPE violations** — workers missing hard hats, safety vests, or safety boots
* **Danger-zone violations** — persons inside cordoned-off areas (open excavations, crane swing radii, active plant zones)

## What's in the box

* **FastAPI** service — REST API for frame analysis, camera registration, alerts, and danger zones
* **OpenCV HOG person detector** — runs on CPU with no model download, ideal for site edge devices
* **PPE rule engine** — layers hard-hat / vest / boot reasoning on top of detections
* **Zone monitor** — polygon geofences with point-in-polygon violation checks
* **Web dashboard** — live violation feed, zone management, and frame upload (`/dashboard`)
* **Demo mode** — synthesises PPE observations so you can demo the full pipeline without a trained model or cameras

## Quick start

```bash
# Clone
git clone https://github.com/Dry3ye/ObsidianSurveilance.git
cd ObsidianSurveilance

# Create a virtualenv and install dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Copy config and review
cp .env.example .env

# Run the service
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open http://localhost:8000/dashboard for the web UI, or POST an image to
`http://localhost:8000/process` to run the safety pipeline on a single frame.

### Docker

```bash
docker compose up --build
```

## API

| Endpoint | Method | Description |
|---|---|---|
| `/` | GET | Health check |
| `/process` | POST | Upload an image frame; returns detections + violations |
| `/cameras` | GET/POST | List / register site cameras |
| `/alerts` | GET | Recent PPE / danger-zone violations |
| `/zones` | GET/POST | List / create danger zones |
| `/zones/{zone_id}` | DELETE | Remove a danger zone |
| `/dashboard` | GET | Web UI |

## Production notes

Demo mode is on by default and synthesises PPE observations. For a real site
deployment:

1. Replace `app/models/detector.py`'s `PPERuleEngine` demo branch with inference
   from a trained PPE detection model (e.g. YOLOv8 on hard-hat / vest / boot
   classes).
2. Replace the in-memory `cameras` / `alerts` stores with a database (PostgreSQL
   or TimescaleDB recommended for time-series alerts).
3. Wire RTSP camera ingestion into `app/services/pipeline.py` instead of the
   single-frame upload endpoint.
4. Set `DEMO_MODE=false` and `DEBUG=false` in `.env`.

## License

MIT License — see [LICENSE](LICENSE).
