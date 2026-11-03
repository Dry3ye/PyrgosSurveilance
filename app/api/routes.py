"""REST API routes for ObsidianSurveilance.

Endpoints
---------
GET    /                     health check
GET    /cameras              list configured cameras
POST   /cameras              register a new camera
POST   /process              upload a frame and run the safety pipeline
GET    /alerts               recent PPE / zone violations
GET    /zones                list danger zones
POST   /zones                create a danger zone
DELETE /zones/{zone_id}      delete a danger zone
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, cast

import cachetools  # type: ignore[import-untyped]
import cv2
import numpy as np
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.models.zones import Zone
from app.repositories.memory import AlertRepository, CameraRepository, PipelineProvider

router = APIRouter()

# ---------------------------------------------------------------------------
# Response cache for identical frames.
#
# Site cameras often send near-identical frames (static scenes, minimal
# movement).  Hashing the frame bytes and caching the detection result
# avoids redundant CPU work.  The cache is TTL-based (default 30s) so
# results are refreshed periodically, and size-capped (default 1000)
# to bound memory usage.
# ---------------------------------------------------------------------------
_frame_result_cache = cachetools.TTLCache(
    maxsize=settings.cache_max_size,
    ttl=settings.cache_ttl_seconds,
)

# ---------------------------------------------------------------------------
# Thread pool for CPU-bound computer vision detection.
#
# OpenCV HOG detection is CPU-bound and must not block the async event loop.
# The pool is sized to the number of CPU cores so that concurrent detection
# requests run in parallel without oversubscribing the CPU.  Override with
# the DETECTION_WORKERS environment variable if needed.
# ---------------------------------------------------------------------------
_detection_executor = ThreadPoolExecutor(
    max_workers=settings.detection_workers,
    thread_name_prefix="cv-detect",
)


# ---------------------------------------------------------------------------
# Dependency injection
# ---------------------------------------------------------------------------
def get_pipeline(request: Request) -> PipelineProvider:
    """Return the pipeline provider from app state."""
    return cast(PipelineProvider, request.app.state.pipeline)


def get_alert_repo(request: Request) -> AlertRepository:
    """Return the alert repository from app state."""
    return cast(AlertRepository, request.app.state.alert_repo)


def get_camera_repo(request: Request) -> CameraRepository:
    """Return the camera repository from app state."""
    return cast(CameraRepository, request.app.state.camera_repo)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class CameraIn(BaseModel):
    name: str = Field(..., examples=["North tower crane"])
    source: str = Field(..., examples=["rtsp://cam01.site.local/stream1"])
    enabled: bool = True


class CameraOut(CameraIn):
    camera_id: str


class ZoneIn(BaseModel):
    zone_id: str = Field(..., examples=["zone-excavation-1"])
    name: str = Field(..., examples=["Open excavation"])
    polygon: List[List[int]] = Field(
        ..., examples=[[[100, 100], [400, 100], [400, 400], [100, 400]]]
    )
    severity: str = Field("high", examples=["high"])
    active: bool = True


# ---------------------------------------------------------------------------
# Live webcam demo page (HTML served inline, no frontend build needed)
# ---------------------------------------------------------------------------
_WEBCAM_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>ObsidianSurveilance - Webcam CV Demo</title>
<style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
        font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
        background: #0b0c10;
        color: #c5c6c7;
        padding: 20px;
    }
    h1 { color: #66fcf1; margin-bottom: 20px; }
    .container { max-width: 900px; margin: 0 auto; }
    .video-wrapper {
        position: relative;
        display: inline-block;
        background: #1f2833;
        border-radius: 8px;
        overflow: hidden;
        box-shadow: 0 4px 6px rgba(0,0,0,0.3);
    }
    video, canvas {
        display: block;
        width: 100%;
        max-width: 640px;
        height: auto;
    }
    canvas { position: absolute; top: 0; left: 0; pointer-events: none; }
    .controls { margin: 20px 0; display: flex; gap: 10px; flex-wrap: wrap; }
    button {
        padding: 12px 24px;
        font-size: 16px;
        cursor: pointer;
        border: none;
        border-radius: 6px;
        background: #66fcf1;
        color: #0b0c10;
        font-weight: 600;
    }
    button:disabled { background: #45a29e; color: #888; cursor: not-allowed; }
    button.secondary { background: #45a29e; color: white; }
    .status { margin: 10px 0; padding: 10px; background: #1f2833; border-radius: 6px; font-family: monospace; border-left: 4px solid #888; }
    .stats { display: flex; gap: 20px; margin-top: 15px; font-family: monospace; }
    .stat { background: #1f2833; padding: 10px 20px; border-radius: 6px; }
    .stat-value { color: #66fcf1; font-weight: bold; }
    .hint { margin-top: 15px; color: #888; font-size: 14px; }
</style>
</head>
<body>
<div class="container">
    <h1>👁️ ObsidianSurveilance</h1>
    <p style="margin-bottom:20px; color:#888;">Live computer vision demo — person detection + PPE monitoring via your webcam.</p>

    <div class="video-wrapper">
        <video id="webcam" autoplay playsinline muted></video>
        <canvas id="overlay"></canvas>
    </div>

    <div class="controls">
        <button id="startBtn">Start Webcam</button>
        <button id="stopBtn" class="secondary" disabled>Stop</button>
    </div>

    <div id="status" class="status">Click "Start Webcam" to begin</div>

    <div class="stats">
        <div class="stat">Persons: <span id="detCount" class="stat-value">0</span></div>
        <div class="stat">PPE Violations: <span id="ppeCount" class="stat-value">0</span></div>
        <div class="stat">Processing: <span id="procMs" class="stat-value">0</span>ms</div>
    </div>

    <div class="hint">Demo mode: PPE violations are simulated. In production, connect a trained PPE model.</div>
</div>

<script>
const video = document.getElementById('webcam');
const canvas = document.getElementById('overlay');
const ctx = canvas.getContext('2d');
const startBtn = document.getElementById('startBtn');
const stopBtn = document.getElementById('stopBtn');
const statusEl = document.getElementById('status');

let ws = null;
let streaming = false;
let lastSend = 0;
const MIN_INTERVAL = 100;

async function start() {
    try {
        const stream = await navigator.mediaDevices.getUserMedia({ video: true });
        video.srcObject = stream;
        await new Promise(resolve => { video.onloadedmetadata = resolve; });
        canvas.width = video.videoWidth;
        canvas.height = video.videoHeight;

        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        ws = new WebSocket(`${protocol}//${window.location.host}/ws/process`);

        ws.onopen = () => {
            streaming = true;
            statusEl.textContent = 'Connected — CV active';
            statusEl.style.borderLeftColor = '#66fcf1';
            startBtn.disabled = true;
            stopBtn.disabled = false;
            requestAnimationFrame(tick);
        };

        ws.onmessage = (event) => {
            const result = JSON.parse(event.data);
            render(result);
        };

        ws.onclose = () => {
            streaming = false;
            statusEl.textContent = 'Disconnected';
            statusEl.style.borderLeftColor = '#ff6b6b';
            startBtn.disabled = false;
            stopBtn.disabled = true;
        };

        ws.onerror = () => {
            statusEl.textContent = 'WebSocket error — check console';
            statusEl.style.borderLeftColor = '#ff6b6b';
        };
    } catch (err) {
        statusEl.textContent = 'Camera access denied or unavailable';
        statusEl.style.borderLeftColor = '#ff6b6b';
        console.error(err);
    }
}

function stop() {
    streaming = false;
    if (ws) { ws.close(); ws = null; }
    const stream = video.srcObject;
    if (stream) stream.getTracks().forEach(t => t.stop());
    video.srcObject = null;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    startBtn.disabled = false;
    stopBtn.disabled = true;
    statusEl.textContent = 'Stopped';
    statusEl.style.borderLeftColor = '#888';
    document.getElementById('detCount').textContent = '0';
    document.getElementById('ppeCount').textContent = '0';
    document.getElementById('procMs').textContent = '0';
}

function tick() {
    if (!streaming) return;
    const now = Date.now();
    if (now - lastSend >= MIN_INTERVAL) {
        lastSend = now;
        ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
        const dataUrl = canvas.toDataURL('image/jpeg', 0.7);
        const base64 = dataUrl.split(',')[1];
        if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ frame: base64 }));
        }
    }
    requestAnimationFrame(tick);
}

function render(result) {
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);

    const detections = result.detections || [];
    const persons = detections.filter(d => d.label === 'person');

    ctx.lineWidth = 3;
    ctx.font = 'bold 16px monospace';

    persons.forEach(det => {
        const [x1, y1, x2, y2] = det.bbox;
        ctx.strokeStyle = '#00ff88';
        ctx.strokeRect(x1, y1, x2 - x1, y2 - y1);
        ctx.fillStyle = '#00ff88';
        ctx.fillText(`person ${Math.round(det.confidence * 100)}%`, x1, Math.max(y1 - 8, 14));
    });

    const violations = result.ppe_violations || [];
    violations.forEach((v, i) => {
        ctx.fillStyle = '#ff6b6b';
        ctx.fillText(`⚠ PPE: ${v.missing_ppe.join(', ')}`, 10, 30 + i * 26);
    });

    document.getElementById('detCount').textContent = persons.length;
    document.getElementById('ppeCount').textContent = violations.length;
    document.getElementById('procMs').textContent = result.processing_ms || 0;

    if (violations.length > 0) {
        statusEl.textContent = '⚠ PPE violation detected (simulated)';
        statusEl.style.color = '#ff6b6b';
    } else if (persons.length > 0) {
        statusEl.textContent = 'Person detected — CV active';
        statusEl.style.color = '#00ff88';
    }
}

startBtn.addEventListener('click', start);
stopBtn.addEventListener('click', stop);
</script>
</body>
</html>"""


@router.get(
    "/webcam",
    tags=["webcam"],
    summary="Live webcam demo",
    response_class=HTMLResponse,
)
def webcam_demo() -> HTMLResponse:
    """Serve a simple live webcam demo page that streams frames to /ws/process."""
    return HTMLResponse(content=_WEBCAM_HTML)


@router.websocket("/ws/process")
async def websocket_process(websocket: WebSocket) -> None:
    """WebSocket endpoint: receive base64 JPEG frames, run pipeline, return detections."""
    await websocket.accept()
    pipeline = cast(PipelineProvider, websocket.app.state.pipeline)
    try:
        while True:
            raw = await websocket.receive_text()
            msg = json.loads(raw)
            frame_b64 = msg.get("frame", "")
            if not frame_b64:
                await websocket.send_json({"error": "missing frame"})
                continue

            img_bytes = base64.b64decode(frame_b64)
            nparr = np.frombuffer(img_bytes, np.uint8)
            frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
            if frame is None:
                await websocket.send_json({"error": "unable to decode frame"})
                continue

            # Run CPU-bound pipeline in the detection thread pool.
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(_detection_executor, pipeline.process_frame, frame)
            await websocket.send_json(result.to_dict())
    except WebSocketDisconnect:
        pass


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@router.get(
    "/",
    tags=["health"],
    summary="Service health check",
    description="Returns service status, name, and demo mode flag.",
)
def health() -> Dict[str, Any]:
    return {
        "service": settings.app_name,
        "status": "ok",
        "demo_mode": settings.demo_mode,
        "version": "0.1.0",
    }


@router.get(
    "/cameras",
    response_model=List[CameraOut],
    tags=["cameras"],
    summary="List cameras",
    description="Return all registered site cameras.",
)
def list_cameras(
    camera_repo: CameraRepository = Depends(get_camera_repo),
) -> List[Dict[str, Any]]:
    return camera_repo.list()


@router.post(
    "/cameras",
    response_model=CameraOut,
    tags=["cameras"],
    status_code=status.HTTP_201_CREATED,
    summary="Register a camera",
    description="Register a new site camera (e.g. RTSP stream).",
)
def add_camera(
    camera: CameraIn,
    camera_repo: CameraRepository = Depends(get_camera_repo),
) -> Dict[str, Any]:
    cameras_list = camera_repo.list()
    camera_id = f"cam_{len(cameras_list) + 1}"
    camera_repo.add(camera_id, camera.model_dump())
    return {"camera_id": camera_id, **camera.model_dump()}


@router.post(
    "/process",
    tags=["processing"],
    summary="Analyze a frame for safety violations",
    description=(
        "Upload a single image frame (JPEG/PNG) and run the safety-monitoring "
        "pipeline: person detection, PPE violation checks, and danger-zone "
        "violation checks.  Identical frames are served from a TTL cache to "
        "avoid redundant CPU work on static camera scenes."
    ),
    responses={
        200: {
            "description": "Analysis result with detections and violations",
            "content": {
                "application/json": {
                    "example": {
                        "frame_id": "frame_000001",
                        "timestamp": 1793621425.79,
                        "detections": [
                            {
                                "label": "person",
                                "confidence": 0.91,
                                "bbox": [100, 100, 200, 300],
                                "center": [150, 200],
                            }
                        ],
                        "ppe_violations": [
                            {
                                "type": "ppe_violation",
                                "person_bbox": [100, 100, 200, 300],
                                "person_center": [150, 200],
                                "person_confidence": 0.91,
                                "missing_ppe": ["hard_hat", "safety_vest"],
                                "severity": "high",
                            }
                        ],
                        "zone_violations": [],
                        "processing_ms": 84.5,
                    }
                }
            },
        },
        400: {
            "description": "Unable to decode the uploaded image",
        },
    },
)
async def process_frame(
    file: UploadFile = File(
        ..., description="Image file (JPEG/PNG) to analyze for safety violations"
    ),
    pipeline: PipelineProvider = Depends(get_pipeline),
    alert_repo: AlertRepository = Depends(get_alert_repo),
) -> Dict[str, Any]:
    """Upload a single image frame and run the safety-monitoring pipeline."""

    contents = await file.read()
    nparr = np.frombuffer(contents, np.uint8)
    frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    if frame is None:
        raise HTTPException(status_code=400, detail="Unable to decode image")

    # Check cache for an identical frame (avoids redundant CPU work on
    # static camera scenes).  The cache key is a SHA-256 of the raw bytes.
    frame_hash = hashlib.sha256(contents).hexdigest()
    cached = _frame_result_cache.get(frame_hash)
    if cached is not None:
        return cast(Dict[str, Any], cached)

    # CPU-bound detection runs in a sized thread pool so the async event
    # loop stays responsive under concurrent load.  Pool size is tuned to
    # CPU cores via settings.detection_workers.
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(_detection_executor, pipeline.process_frame, frame)

    result_dict = result.to_dict()

    # Persist any violations as alerts.
    for violation in result.ppe_violations + result.zone_violations:
        alert: Dict[str, Any] = {
            "id": len(alert_repo.list(limit=500)) + 1,
            "frame_id": result.frame_id,
            "timestamp": result.timestamp,
            **violation,
        }
        alert_repo.add(alert)

    # Store result in cache for subsequent identical frames.
    _frame_result_cache[frame_hash] = result_dict
    return result_dict


@router.get(
    "/alerts",
    response_model=List[Dict[str, Any]],
    tags=["alerts"],
    summary="List recent violations",
    description="Return the most recent PPE and danger-zone violations.",
)
def list_alerts(
    limit: int = 50,
    alert_repo: AlertRepository = Depends(get_alert_repo),
) -> List[Dict[str, Any]]:
    return alert_repo.list(limit=limit)


@router.get(
    "/zones",
    response_model=List[Dict[str, Any]],
    tags=["zones"],
    summary="List danger zones",
    description="Return all configured danger zones.",
)
def list_zones(pipeline: PipelineProvider = Depends(get_pipeline)) -> List[Dict[str, Any]]:
    return pipeline.list_zones()


@router.post(
    "/zones",
    response_model=Dict[str, Any],
    tags=["zones"],
    status_code=status.HTTP_201_CREATED,
    summary="Create a danger zone",
    description=(
        "Register a polygonal danger zone on the image plane.  Persons whose "
        "centroid falls inside an active zone trigger a danger-zone violation."
    ),
)
def add_zone(
    zone: ZoneIn,
    pipeline: PipelineProvider = Depends(get_pipeline),
) -> Dict[str, Any]:
    try:
        zone_obj = Zone(
            zone_id=zone.zone_id,
            name=zone.name,
            polygon=[(int(x), int(y)) for x, y in zone.polygon],
            severity=zone.severity,
            active=zone.active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    pipeline.add_zone(zone_obj)
    return zone_obj.to_dict()


@router.delete(
    "/zones/{zone_id}",
    tags=["zones"],
    summary="Delete a danger zone",
    description="Remove a danger zone by its zone_id.  Returns 404 if not found.",
)
def delete_zone(
    zone_id: str,
    pipeline: PipelineProvider = Depends(get_pipeline),
) -> Dict[str, str]:
    if not pipeline.remove_zone(zone_id):
        raise HTTPException(status_code=404, detail="Zone not found")
    return {"status": "deleted", "zone_id": zone_id}
