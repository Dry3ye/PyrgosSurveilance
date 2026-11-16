"""Pyrgos application entry point.

Configures structured logging, global exception handling, API routing,
application lifespan (startup/shutdown), and health checks.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.api.webcam import router as webcam_router
from app.config import settings
from app.database import get_session, init_db
from app.ingest.supervisor import IngestSupervisor
from app.logging import get_logger, setup_logging
from app.repositories.memory import (
    InMemoryAlertRepository,
    InMemoryCameraRepository,
    InMemoryPipelineProvider,
)
from app.services.camera_config import load_camera_config, sync_cameras
from app.services.database import ensure_default_camera
from app.services.routing import load_contractor_config, sync_contractors
from app.services.zones import reconcile_persisted_incidents

logger = get_logger("pyrgos")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Application lifespan: configure logging, initialize the database,
    ensure default site/camera exist, initialize repositories,
    and gracefully shut down resources on exit."""
    setup_logging(level="DEBUG" if settings.debug else "INFO")
    logger.info(
        "service_starting", extra={"service": settings.app_name, "demo_mode": settings.demo_mode}
    )
    # Initialize the persistent database and ensure a default site/camera exist.
    init_db()
    with get_session() as session:
        ensure_default_camera(session)
    _sync_routing()
    with get_session() as session:
        # No worker runs yet, so any incident still open belongs to a session that
        # ended with the previous process.  Close it as observation_unavailable.
        orphaned = reconcile_persisted_incidents(session)
    if orphaned:
        logger.warning("incidents_reconciled", extra={"count": len(orphaned)})
    # Initialize thread-safe demo repositories on app state.
    app.state.alert_repo = InMemoryAlertRepository()
    app.state.camera_repo = InMemoryCameraRepository()
    app.state.pipeline = InMemoryPipelineProvider()
    app.state.ingest = None
    supervisor = _start_ingest()
    app.state.ingest = supervisor
    try:
        yield
    finally:
        if supervisor is not None:
            report = supervisor.stop(settings.ingest_shutdown_seconds)
            logger.info("ingest_shutdown", extra=report)
        logger.info("service_stopping", extra={"service": settings.app_name})


def _sync_routing() -> None:
    """Write the camera and contractor files to the database before routes are read.

    Cameras are synced first, so contractor routes can refer to them.  Both syncs are
    idempotent.  Nothing is sent here.
    """
    if settings.camera_config_path:
        cameras = load_camera_config(Path(settings.camera_config_path))
        with get_session() as session:
            sync_cameras(session, cameras)
    if settings.contractor_config_path:
        contractors = load_contractor_config(Path(settings.contractor_config_path))
        with get_session() as session:
            report = sync_contractors(session, contractors)
        if report.pending_zones:
            logger.warning("routing_zones_pending", extra={"count": len(report.pending_zones)})


def _start_ingest() -> IngestSupervisor | None:
    """Start RTSP workers from the camera file.  Returns None when none are configured."""
    if not settings.camera_config_path:
        return None
    configs = load_camera_config(Path(settings.camera_config_path))
    with get_session() as session:
        sync_cameras(session, configs)
    import numpy as np

    from app.models.yolo import create_person_detector

    detector = create_person_detector()
    # Load the model before any camera starts.  A lazy load inside the first inference
    # would land in a live observation window and look like an observation gap.
    detector.detect(np.zeros((360, 640, 3), dtype=np.uint8))
    supervisor = IngestSupervisor(configs, detector=detector, settings=settings)
    supervisor.start()
    return supervisor


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)

app.include_router(router)
app.include_router(webcam_router)

# Mount the dashboard (served from app/dashboard).
try:
    app.mount("/dashboard", StaticFiles(directory="app/dashboard", html=True), name="dashboard")
except RuntimeError:
    # Directory may not exist yet in some layouts; dashboard is optional.
    pass


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Return structured JSON for HTTP exceptions instead of plain text."""
    logger.warning(
        "http_exception",
        extra={
            "status_code": exc.status_code,
            "detail": exc.detail,
            "path": request.url.path,
            "method": request.method,
        },
    )
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Return structured JSON for unhandled exceptions and log the traceback."""
    logger.exception(
        "unhandled_exception",
        extra={
            "path": request.url.path,
            "method": request.method,
            "exception_type": type(exc).__name__,
        },
    )
    return JSONResponse(
        status_code=500,
        content={"error": "internal_server_error", "message": "An unexpected error occurred"},
    )


# Public paths that do not require API key authentication.
# /ws/people has its own WebSocket-level API key auth (see app/api/webcam.py).
_PUBLIC_PATHS = {
    "/",
    "/health",
    "/webcam",
    "/ws/people",
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
    "/openapi.json",
}


@app.middleware("http")
async def api_key_middleware(request: Request, call_next: Any) -> Any:
    """Enforce API key authentication in production (demo_mode=false).

    Clients must send an ``X-API-Key`` header matching the configured
    ``api_key`` setting.  Demo mode and public paths (health, docs) are
    exempt.
    """
    if settings.demo_mode:
        return await call_next(request)

    path = request.url.path
    if path in _PUBLIC_PATHS or path.startswith("/dashboard"):
        return await call_next(request)

    expected_key = settings.api_key
    if not expected_key:
        # Production mode without a configured key: reject all non-public requests.
        return JSONResponse(
            status_code=503,
            content={
                "error": "service_unavailable",
                "message": "API key not configured for production mode",
            },
        )

    provided_key = request.headers.get("x-api-key")
    if not provided_key or provided_key != expected_key:
        logger.warning(
            "unauthorized_access_attempt",
            extra={"path": path, "method": request.method},
        )
        return JSONResponse(
            status_code=401,
            content={"error": "unauthorized", "message": "Invalid or missing API key"},
        )

    return await call_next(request)


@app.get("/health", tags=["health"])
async def health() -> dict[str, Any]:
    """Enhanced health check with dependency status.

    Returns the overall service status plus the health of critical
    dependencies (detection pipeline, alert repository, camera registry).
    """
    detector_ready = False
    repo_healthy = False
    camera_count = 0
    alert_count = 0

    try:
        pipeline: InMemoryPipelineProvider = app.state.pipeline
        zones = pipeline.list_zones()
        detector_ready = True
        repo_healthy = True
        camera_repo: InMemoryCameraRepository = app.state.camera_repo
        cameras = camera_repo.list()
        camera_count = len(cameras)
        alert_repo: InMemoryAlertRepository = app.state.alert_repo
        alerts = alert_repo.list(limit=10000)
        alert_count = len(alerts)
    except Exception as exc:  # report unhealthy, don't crash
        logger.warning("health_check_dependency_failed", extra={"error": str(exc)})

    status = "ok" if detector_ready and repo_healthy else "degraded"
    return {
        "status": status,
        "service": settings.app_name,
        "demo_mode": settings.demo_mode,
        "dependencies": {
            "detection_pipeline": "ok" if detector_ready else "unhealthy",
            "alert_repository": "ok" if repo_healthy else "unhealthy",
            "camera_registry": "ok" if repo_healthy else "unhealthy",
        },
        "counts": {
            "cameras": camera_count,
            "alerts": alert_count,
            "danger_zones": len(zones) if detector_ready else 0,
        },
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=settings.debug)
