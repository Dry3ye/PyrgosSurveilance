"""Service layer for persistent camera and session configuration.

Phase 0 Foundation: provides CRUD operations for Site, Camera, and
ProcessingSession backed by the SQLAlchemy database.  All timestamps are
timezone-aware UTC.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db import Camera, CameraHealth, ProcessingSession, Site


def generate_id(prefix: str = "") -> str:
    """Generate a stable unique ID with an optional prefix."""
    return f"{prefix}{uuid.uuid4().hex}" if prefix else uuid.uuid4().hex


# ---------------------------------------------------------------------------
# Site operations
# ---------------------------------------------------------------------------
def create_site(
    session: Session,
    site_id: str,
    name: str,
    display_timezone: str = "UTC",
    operational_status: str = "active",
) -> Site:
    site = Site(
        id=site_id,
        name=name,
        display_timezone=display_timezone,
        operational_status=operational_status,
    )
    session.add(site)
    session.flush()
    return site


def get_site(session: Session, site_id: str) -> Site | None:
    return session.execute(select(Site).where(Site.id == site_id)).scalar_one_or_none()


def list_sites(session: Session) -> list[Site]:
    return list(session.execute(select(Site)).scalars().all())


# ---------------------------------------------------------------------------
# Camera operations
# ---------------------------------------------------------------------------
def create_camera(
    session: Session,
    camera_id: str,
    name: str,
    source: str,
    site_id: str | None = None,
    credentials_reference: str | None = None,
    enabled: bool = True,
    width: int | None = None,
    height: int | None = None,
    calibration_version: str | None = None,
) -> Camera:
    camera = Camera(
        id=camera_id,
        site_id=site_id,
        name=name,
        source=source,
        credentials_reference=credentials_reference,
        enabled=enabled,
        width=width,
        height=height,
        calibration_version=calibration_version,
        health=CameraHealth.unknown.value,
    )
    session.add(camera)
    session.flush()
    return camera


def get_camera(session: Session, camera_id: str) -> Camera | None:
    return session.execute(select(Camera).where(Camera.id == camera_id)).scalar_one_or_none()


def list_cameras(session: Session, enabled_only: bool = False) -> list[Camera]:
    stmt = select(Camera)
    if enabled_only:
        stmt = stmt.where(Camera.enabled == True)  # noqa: E712
    return list(session.execute(stmt).scalars().all())


def update_camera_health(session: Session, camera_id: str, health: str) -> Camera | None:
    camera = get_camera(session, camera_id)
    if camera is None:
        return None
    camera.health = health
    session.flush()
    return camera


# ---------------------------------------------------------------------------
# Processing session operations
# ---------------------------------------------------------------------------
def create_processing_session(
    session: Session,
    camera_id: str,
    reconnect_reason: str | None = None,
) -> ProcessingSession:
    session_id = generate_id("sess_")
    processing_session = ProcessingSession(
        id=session_id,
        camera_id=camera_id,
        start_time=datetime.now(timezone.utc),
        reconnect_reason=reconnect_reason,
    )
    session.add(processing_session)
    session.flush()
    return processing_session


def end_processing_session(session: Session, session_id: str) -> ProcessingSession | None:
    processing_session = session.execute(
        select(ProcessingSession).where(ProcessingSession.id == session_id)
    ).scalar_one_or_none()
    if processing_session is None or processing_session.end_time is not None:
        return processing_session
    processing_session.end_time = datetime.now(timezone.utc)
    session.flush()
    return processing_session


def get_active_session_for_camera(session: Session, camera_id: str) -> ProcessingSession | None:
    """Return the most recent session without an end_time for a camera."""
    return session.execute(
        select(ProcessingSession)
        .where(ProcessingSession.camera_id == camera_id)
        .where(ProcessingSession.end_time.is_(None))
        .order_by(ProcessingSession.start_time.desc())
        .limit(1)
    ).scalar_one_or_none()


def list_sessions_for_camera(
    session: Session, camera_id: str, limit: int = 50
) -> list[ProcessingSession]:
    return list(
        session.execute(
            select(ProcessingSession)
            .where(ProcessingSession.camera_id == camera_id)
            .order_by(ProcessingSession.start_time.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )


# ---------------------------------------------------------------------------
# Convenience: ensure default site and camera exist
# ---------------------------------------------------------------------------
def ensure_default_site(session: Session) -> Site:
    """Create a default 'local' site if none exists."""
    site = session.execute(select(Site).limit(1)).scalar_one_or_none()
    if site is None:
        site = create_site(
            session,
            site_id="site_local",
            name="Local Site",
            display_timezone="UTC",
            operational_status="active",
        )
    return site


def ensure_default_camera(session: Session) -> Camera:
    """Create a default webcam camera if none exists."""
    site = ensure_default_site(session)
    camera = get_camera(session, "cam_webcam")
    if camera is None:
        camera = create_camera(
            session,
            camera_id="cam_webcam",
            name="Webcam",
            source="0",  # default laptop camera
            site_id=site.id,
            enabled=True,
        )
    return camera
