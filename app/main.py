"""ObsidianSurveilance application entry point.

Configures structured logging, global exception handling, and API routing.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.config import settings
from app.logging import get_logger, setup_logging
from app.repositories.memory import (
    InMemoryAlertRepository,
    InMemoryCameraRepository,
    InMemoryPipelineProvider,
)

logger = get_logger("obsidiansurveilance")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Application lifespan: configure logging and initialize demo state repositories."""
    setup_logging(level="DEBUG" if settings.debug else "INFO")
    logger.info(
        "service_starting", extra={"service": settings.app_name, "demo_mode": settings.demo_mode}
    )
    # Initialize thread-safe demo repositories on app state.
    app.state.alert_repo = InMemoryAlertRepository()
    app.state.camera_repo = InMemoryCameraRepository()
    app.state.pipeline = InMemoryPipelineProvider()
    yield
    logger.info("service_stopping", extra={"service": settings.app_name})


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)

app.include_router(router)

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


@app.get("/health", tags=["health"])
def health() -> dict[str, Any]:
    return {"status": "ok", "service": settings.app_name}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=settings.debug)
