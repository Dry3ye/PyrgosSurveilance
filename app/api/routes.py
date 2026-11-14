"""REST API routes for Pyrgos.

Endpoints
---------
GET    /                     health check
GET    /cameras              list registered cameras (source redacted)
GET    /ingest/health        live camera capture health (authenticated)
POST   /cameras              register a new camera
POST   /process              upload a frame and run the safety pipeline
GET    /alerts               recent PPE / zone violations
GET    /zones                list danger zones
POST   /zones                create a danger zone
DELETE /zones/{zone_id}      delete a danger zone
GET    /incidents            list incidents
PATCH  /incidents/{id}/review update incident review state

Webcam endpoints are in app.api.webcam:
GET    /webcam               live person-detection demo page
WS     /ws/people            person detection + zone dwell over WebSocket
"""

from __future__ import annotations

import asyncio
import hashlib
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, cast
from urllib.parse import urlsplit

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
    status,
)
from pydantic import BaseModel, Field, field_validator

from app.config import settings
from app.database import get_session
from app.models.db import IncidentReviewState
from app.repositories.memory import AlertRepository, CameraRepository, PipelineProvider
from app.services.zones import (
    create_zone,
    delete_zone,
    list_incidents,
    list_zones,
    update_incident_review,
)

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
    """Register a camera.  The source is accepted but never stored or returned in full.

    Live RTSP sources are configured in the camera TOML file (see docs/RTSP.md), so
    stream URLs and credentials never pass through this API.  Registering here does
    not start ingestion.
    """

    name: str = Field(..., examples=["North tower crane"])
    source: str = Field(
        ...,
        examples=["0"],
        description="Device index or label.  Only the scheme is kept; RTSP URLs are "
        "redacted.  Ingestion uses the camera config file.",
    )
    enabled: bool = True


class CameraOut(BaseModel):
    camera_id: str
    name: str
    enabled: bool
    source_kind: str = Field(..., examples=["rtsp", "device"])


class ZoneIn(BaseModel):
    zone_id: str = Field(..., examples=["zone-excav-1"], min_length=1)
    name: str = Field(..., examples=["Open excavation"])
    polygon: list[list[float]] = Field(
        ...,
        examples=[[[80, 36], [256, 36], [256, 144], [80, 144]]],
        description=(
            "Polygon vertices in pixels of the reference frame given by "
            "reference_width x reference_height.  Must lie inside that frame."
        ),
    )
    reference_width: int | None = Field(
        None,
        examples=[640],
        description="Width in pixels of the frame the polygon was drawn on.  Give with reference_height.",
    )
    reference_height: int | None = Field(
        None,
        examples=[360],
        description="Height in pixels of the frame the polygon was drawn on.  Give with reference_width.",
    )
    severity: str = Field("high", examples=["high"])
    active: bool = True
    confirmation_duration_seconds: float | None = Field(
        None, examples=[2.0], description="Dwell seconds before incident (default from settings)"
    )
    camera_id: str | None = Field(
        None,
        examples=["crane-north"],
        description=(
            "Camera the zone belongs to: a camera id from the camera file.  Omit for the "
            "default webcam.  An RTSP zone is not evaluated until reference_width and "
            "reference_height are given."
        ),
    )
    calibration_version: str | None = Field(
        None,
        examples=["2026-11-01"],
        description=(
            "Calibration the operator confirmed for this zone.  Must match the camera's "
            "calibration_version in the camera file, or the zone is suspended."
        ),
    )

    @field_validator("polygon")
    @classmethod
    def _validate_polygon(cls, v: list[list[float]]) -> list[list[float]]:
        if len(v) < 3:
            raise ValueError("polygon: need >= 3 points")  # noqa: TRY003
        for point in v:
            if len(point) != 2:
                raise ValueError("polygon: point needs 2 coords")  # noqa: TRY003
            if any(c < 0 for c in point):
                raise ValueError("polygon: coords must be >= 0")  # noqa: TRY003
        return v


class ZoneOut(BaseModel):
    id: str
    zone_id: str
    camera_id: str
    name: str
    polygon: list[list[float]]
    reference: dict[str, int] | None = None
    geometry_status: str
    severity: str
    confirmation_duration_seconds: float
    active: bool
    version: int
    calibration_version: str | None = None


class IncidentReview(BaseModel):
    review_state: str = Field(..., examples=["acknowledged"])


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
    kind = _source_kind(camera.source)
    # Store only the kind, never the URL or any part of it.
    camera_repo.add(
        camera_id, {"name": camera.name, "enabled": camera.enabled, "source_kind": kind}
    )
    return {
        "camera_id": camera_id,
        "name": camera.name,
        "enabled": camera.enabled,
        "source_kind": kind,
    }


def _source_kind(source: str) -> str:
    scheme = urlsplit(source).scheme.lower()
    return "rtsp" if scheme in ("rtsp", "rtsps") else "device"


@router.get(
    "/ingest/health",
    tags=["cameras"],
    summary="Camera ingestion health",
    description=(
        "Capture health per camera: state (connecting/online/stale/offline/stopped), frame "
        "and processing times, retry and drop counters, and a fixed reason code.  Zones that "
        "are not evaluated are listed under 'geometry', separately from capture state.  "
        "Never includes stream URLs or credentials."
    ),
)
def ingest_health(request: Request) -> Dict[str, Any]:
    supervisor = getattr(request.app.state, "ingest", None)
    if supervisor is None:
        return {"generated_at": None, "inference_workers": 0, "cameras": []}
    return cast(Dict[str, Any], supervisor.health())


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


# ---------------------------------------------------------------------------
# Zone endpoints (database-backed)
# ---------------------------------------------------------------------------
@router.get(
    "/zones",
    response_model=List[ZoneOut],
    tags=["zones"],
    summary="List danger zones",
    description="Return all configured danger zones, optionally filtered by camera.",
)
def list_zones_api(
    camera_id: str | None = None,
) -> List[Dict[str, Any]]:
    with get_session() as db_session:
        zones = list_zones(db_session, camera_id=camera_id)
        return [z.to_dict() for z in zones]


@router.post(
    "/zones",
    response_model=ZoneOut,
    tags=["zones"],
    status_code=status.HTTP_201_CREATED,
    summary="Create a danger zone",
    description=(
        "Register a polygonal danger zone.  Polygon vertices are pixels of the "
        "reference frame (reference_width x reference_height).  Send both reference "
        "dimensions or neither; without them the zone is uncalibrated.  Webcam "
        "evaluation compares legacy zones with raw frame pixels.  RTSP and replay "
        "need reference dimensions, and an uncalibrated zone produces no decisions. "
        "Zones are suspended when the frame aspect ratio changes.  Moving the camera "
        "or changing its crop or rotation requires revalidating the zone.  Persons "
        "whose bottom-centre enters an active zone trigger a dwell-based incident "
        "after the configured duration."
    ),
)
def add_zone_api(
    zone: ZoneIn,
) -> Dict[str, Any]:
    with get_session() as db_session:
        # Use the default webcam camera (Phase 0 ensures it exists).
        from app.services.database import ensure_default_camera

        if zone.camera_id is None:
            camera_id = ensure_default_camera(db_session).id
        else:
            from app.services.database import get_camera

            if get_camera(db_session, zone.camera_id) is None:
                raise HTTPException(status_code=404, detail="Camera not found")
            camera_id = zone.camera_id
        try:
            db_zone = create_zone(
                db_session,
                camera_id=camera_id,
                zone_id=zone.zone_id,
                name=zone.name,
                polygon=zone.polygon,
                severity=zone.severity,
                confirmation_duration_seconds=zone.confirmation_duration_seconds,
                active=zone.active,
                reference_width=zone.reference_width,
                reference_height=zone.reference_height,
                calibration_version=zone.calibration_version,
            )
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return db_zone.to_dict()


@router.delete(
    "/zones/{zone_id}",
    tags=["zones"],
    summary="Delete a danger zone",
    description="Remove a danger zone by its zone_id.  Returns 404 if not found.",
)
def delete_zone_api(zone_id: str) -> Dict[str, str]:
    with get_session() as db_session:
        if not delete_zone(db_session, zone_id):
            raise HTTPException(status_code=404, detail="Zone not found")
        return {"status": "deleted", "zone_id": zone_id}


# ---------------------------------------------------------------------------
# Incident endpoints
# ---------------------------------------------------------------------------
@router.get(
    "/incidents",
    response_model=List[Dict[str, Any]],
    tags=["incidents"],
    summary="List incidents",
    description="Return incidents, optionally filtered by camera, zone, condition, or review state.",
)
def list_incidents_api(
    camera_id: str | None = None,
    zone_id: str | None = None,
    condition_state: str | None = None,
    review_state: str | None = None,
) -> List[Dict[str, Any]]:
    with get_session() as db_session:
        incidents = list_incidents(
            db_session,
            camera_id=camera_id,
            zone_id=zone_id,
            condition_state=condition_state,
            review_state=review_state,
        )
        return [inc.to_dict() for inc in incidents]


@router.patch(
    "/incidents/{incident_id}/review",
    response_model=Dict[str, Any],
    tags=["incidents"],
    summary="Update incident review state",
    description="Transition an incident through the human workflow: new → acknowledged → reviewed → closed.",
)
def review_incident(
    incident_id: str,
    review: IncidentReview,
) -> Dict[str, Any]:
    valid_states = {s.value for s in IncidentReviewState}
    if review.review_state not in valid_states:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid review state. Must be one of {sorted(valid_states)}",
        )
    with get_session() as db_session:
        incident = update_incident_review(db_session, incident_id, review.review_state)
        if incident is None:
            raise HTTPException(status_code=404, detail="Incident not found")
        return incident.to_dict()
