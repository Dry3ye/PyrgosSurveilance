"""Live person-detection webcam testing over a request/response WebSocket.

This module serves a simple HTML demo page at ``/webcam`` and a WebSocket
endpoint at ``/ws/people`` that receives base64-encoded JPEG frames, runs
person detection, and returns bounding boxes.  PPE reasoning is intentionally
out of scope for this endpoint — person detection only.
"""

from __future__ import annotations

# ruff: noqa: TRY003
import asyncio
import base64
import binascii
import hmac
import json
import logging
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from app.config import settings
from app.models.detector import BaseDetector
from app.models.yolo import create_person_detector

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_FRAME_BYTES = 2 * 1024 * 1024
MAX_IMAGE_DIMENSION = 1920
MIN_IMAGE_DIMENSION = 128


@router.get("/webcam", response_class=FileResponse, tags=["webcam"])
def webcam_page() -> FileResponse:
    """Serve the browser webcam test page (person detection only)."""
    return FileResponse(Path(__file__).resolve().parents[1] / "dashboard" / "webcam.html")


def detect_people(detector: BaseDetector, encoded: str) -> dict[str, Any]:
    """Decode a base64 JPEG frame and run person detection.

    Runs in a worker thread so the async event loop stays responsive.
    Never synthesizes PPE observations — person detections only.
    """
    if len(encoded) > ((MAX_FRAME_BYTES + 2) // 3) * 4:
        raise ValueError("Frame is too large")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Invalid base64 image") from exc
    if not data or len(data) > MAX_FRAME_BYTES:
        raise ValueError("Frame is empty or too large")
    frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError("Unable to decode image")
    height, width = frame.shape[:2]
    if min(height, width) < MIN_IMAGE_DIMENSION or max(height, width) > MAX_IMAGE_DIMENSION:
        raise ValueError(
            f"Use image dimensions between {MIN_IMAGE_DIMENSION} and {MAX_IMAGE_DIMENSION} pixels"
        )
    started = time.perf_counter()
    detections = detector.detect(frame)
    return {
        "detections": [d.to_dict() for d in detections],
        "person_count": len(detections),
        "processing_ms": round((time.perf_counter() - started) * 1000, 2),
        "width": width,
        "height": height,
        "backend": settings.detector_backend,
    }


@router.websocket("/ws/people")
async def webcam_people(websocket: WebSocket) -> None:
    """Process one frame at a time using a shared detector instance.

    In production mode (demo_mode=false), the client must send an
    ``api_key`` field in the first JSON message.  The key is compared
    using :func:`hmac.compare_digest` to avoid timing attacks.
    """
    await websocket.accept()
    # Import lazily to reuse the existing bounded detection thread pool.
    from app.api.routes import _detection_executor

    detector = None
    authenticated = settings.demo_mode
    try:
        while True:
            raw = await websocket.receive_text()
            if len(raw) > 3 * MAX_FRAME_BYTES:
                await websocket.close(code=1009, reason="Frame is too large")
                return
            try:
                message = json.loads(raw)
                if not isinstance(message, dict):
                    await websocket.send_json({"error": "Expected a JSON object"})
                    continue
                if not authenticated:
                    key = message.get("api_key", "")
                    if (
                        not settings.api_key
                        or not isinstance(key, str)
                        or not hmac.compare_digest(key.encode(), settings.api_key.encode())
                    ):
                        await websocket.close(code=1008, reason="Invalid or missing API key")
                        return
                    authenticated = True
                encoded = message.get("frame")
                if not isinstance(encoded, str) or not encoded:
                    await websocket.send_json({"error": "Missing image frame"})
                    continue
                if detector is None:
                    detector = create_person_detector()
                result = await asyncio.get_running_loop().run_in_executor(
                    _detection_executor, detect_people, detector, encoded
                )
                await websocket.send_json(result)
            except (ValueError, cv2.error) as exc:
                await websocket.send_json({"error": str(exc)})
            except (RuntimeError, OSError, ImportError):
                logger.exception("webcam_detector_unavailable")
                await websocket.send_json(
                    {
                        "error": "Detector unavailable. Check server logs, install "
                        "ultralytics and download the YOLO model before starting, "
                        "or set DETECTOR_BACKEND=hog."
                    }
                )
                await websocket.close(code=1011, reason="Detector unavailable")
                return
    except WebSocketDisconnect:
        return
