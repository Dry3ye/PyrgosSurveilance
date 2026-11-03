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

from typing import List

import cv2
import numpy as np
from fastapi import APIRouter, File, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.models.zones import Zone
from app.services.pipeline import Pipeline

router = APIRouter()

# ---------------------------------------------------------------------------
# In-memory demo state (replace with a database in production).
# ---------------------------------------------------------------------------
pipeline = Pipeline()
cameras: dict = {}
alerts: List[dict] = []


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class CameraIn(BaseModel):
    name: str = Field(..., example="North tower crane")
    source: str = Field(..., example="rtsp://cam01.site.local/stream1")
    enabled: bool = True


class CameraOut(CameraIn):
    camera_id: str


class ZoneIn(BaseModel):
    zone_id: str = Field(..., example="zone-excavation-1")
    name: str = Field(..., example="Open excavation")
    polygon: List[List[int]] = Field(
        ..., example=[[100, 100], [400, 100], [400, 400], [100, 400]]
    )
    severity: str = Field("high", example="high")
    active: bool = True


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@router.get("/", tags=["health"])
def health():
    return {
        "service": settings.app_name,
        "status": "ok",
        "demo_mode": settings.demo_mode,
        "version": "0.1.0",
    }


@router.get("/cameras", response_model=List[CameraOut], tags=["cameras"])
def list_cameras():
    return [{"camera_id": cid, **cam} for cid, cam in cameras.items()]


@router.post(
    "/cameras",
    response_model=CameraOut,
    tags=["cameras"],
    status_code=status.HTTP_201_CREATED,
)
def add_camera(camera: CameraIn):
    camera_id = f"cam_{len(cameras) + 1}"
    cameras[camera_id] = camera.model_dump()
    return {"camera_id": camera_id, **cameras[camera_id]}


@router.post("/process", tags=["processing"])
async def process_frame(file: UploadFile = File(...)):
    """Upload a single image frame and run the safety-monitoring pipeline."""

    contents = await file.read()
    nparr = np.frombuffer(contents, np.uint8)
    frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    if frame is None:
        raise HTTPException(status_code=400, detail="Unable to decode image")

    # CPU-bound detection runs in a thread pool so the async event loop
    # stays responsive under concurrent load.
    result = await run_in_threadpool(pipeline.process_frame, frame)

    # Persist any violations as alerts.
    for violation in result.ppe_violations + result.zone_violations:
        alert = {
            "id": len(alerts) + 1,
            "frame_id": result.frame_id,
            "timestamp": result.timestamp,
            **violation,
        }
        alerts.append(alert)
    # Keep only the most recent 500 alerts in the demo store.
    del alerts[:-500]

    return result.to_dict()


@router.get("/alerts", response_model=List[dict], tags=["alerts"])
def list_alerts(limit: int = 50):
    return list(reversed(alerts))[:limit]


@router.get("/zones", response_model=List[dict], tags=["zones"])
def list_zones():
    return pipeline.list_zones()


@router.post("/zones", response_model=dict, tags=["zones"], status_code=status.HTTP_201_CREATED)
def add_zone(zone: ZoneIn):
    try:
        zone_obj = Zone(
            zone_id=zone.zone_id,
            name=zone.name,
            polygon=[tuple(p) for p in zone.polygon],
            severity=zone.severity,
            active=zone.active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    pipeline.add_zone(zone_obj)
    return zone_obj.to_dict()


@router.delete("/zones/{zone_id}", tags=["zones"])
def delete_zone(zone_id: str):
    if not pipeline.remove_zone(zone_id):
        raise HTTPException(status_code=404, detail="Zone not found")
    return {"status": "deleted", "zone_id": zone_id}
