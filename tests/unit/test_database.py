"""Unit tests for the persistent database service layer (Phase 0 Foundation).

Tests Site, Camera, and ProcessingSession CRUD operations using an
in-memory SQLite database so tests are hermetic and fast.
"""

from __future__ import annotations

import pytest
from app.database import Base, init_db
from app.models.db import CameraHealth
from app.services.database import (
    create_camera,
    create_processing_session,
    create_site,
    end_processing_session,
    ensure_default_camera,
    get_active_session_for_camera,
    get_camera,
    get_site,
    list_cameras,
    list_sessions_for_camera,
    list_sites,
    update_camera_health,
)
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker


@pytest.fixture
def db_session() -> Session:
    """Return a SQLAlchemy session bound to an in-memory SQLite database."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()


def test_create_and_get_site(db_session: Session) -> None:
    site = create_site(
        db_session, site_id="site_1", name="Test Site", display_timezone="America/New_York"
    )
    assert site.id == "site_1"
    assert site.name == "Test Site"

    fetched = get_site(db_session, "site_1")
    assert fetched is not None
    assert fetched.name == "Test Site"
    assert fetched.display_timezone == "America/New_York"

    assert get_site(db_session, "nonexistent") is None


def test_list_sites(db_session: Session) -> None:
    assert list_sites(db_session) == []
    create_site(db_session, site_id="site_1", name="Site 1")
    create_site(db_session, site_id="site_2", name="Site 2")
    sites = list_sites(db_session)
    assert len(sites) == 2


def test_create_and_get_camera(db_session: Session) -> None:
    site = create_site(db_session, site_id="site_1", name="Test Site")
    camera = create_camera(
        db_session,
        camera_id="cam_1",
        name="North Camera",
        source="rtsp://cam1.local/stream",
        site_id=site.id,
        width=1920,
        height=1080,
    )
    assert camera.id == "cam_1"
    assert camera.site_id == "site_1"
    assert camera.health == CameraHealth.unknown.value

    fetched = get_camera(db_session, "cam_1")
    assert fetched is not None
    assert fetched.name == "North Camera"
    assert fetched.width == 1920
    assert fetched.height == 1080

    assert get_camera(db_session, "nonexistent") is None


def test_list_cameras(db_session: Session) -> None:
    site = create_site(db_session, site_id="site_1", name="Test Site")
    create_camera(
        db_session, camera_id="cam_1", name="Cam 1", source="0", site_id=site.id, enabled=True
    )
    create_camera(
        db_session, camera_id="cam_2", name="Cam 2", source="1", site_id=site.id, enabled=False
    )

    all_cameras = list_cameras(db_session)
    assert len(all_cameras) == 2

    enabled = list_cameras(db_session, enabled_only=True)
    assert len(enabled) == 1
    assert enabled[0].id == "cam_1"


def test_update_camera_health(db_session: Session) -> None:
    create_site(db_session, site_id="site_1", name="Test Site")
    create_camera(db_session, camera_id="cam_1", name="Cam 1", source="0", site_id="site_1")

    updated = update_camera_health(db_session, "cam_1", CameraHealth.healthy.value)
    assert updated is not None
    assert updated.health == CameraHealth.healthy.value

    assert update_camera_health(db_session, "nonexistent", "healthy") is None


def test_create_and_end_processing_session(db_session: Session) -> None:
    create_site(db_session, site_id="site_1", name="Test Site")
    create_camera(db_session, camera_id="cam_1", name="Cam 1", source="0", site_id="site_1")

    session_obj = create_processing_session(db_session, camera_id="cam_1")
    assert session_obj.camera_id == "cam_1"
    assert session_obj.end_time is None
    assert session_obj.start_time is not None

    ended = end_processing_session(db_session, session_obj.id)
    assert ended is not None
    assert ended.end_time is not None

    # Ending again is idempotent.
    ended_again = end_processing_session(db_session, session_obj.id)
    assert ended_again is not None
    assert ended_again.end_time == ended.end_time


def test_get_active_session_for_camera(db_session: Session) -> None:
    create_site(db_session, site_id="site_1", name="Test Site")
    create_camera(db_session, camera_id="cam_1", name="Cam 1", source="0", site_id="site_1")

    assert get_active_session_for_camera(db_session, "cam_1") is None

    session1 = create_processing_session(db_session, camera_id="cam_1")
    active = get_active_session_for_camera(db_session, "cam_1")
    assert active is not None
    assert active.id == session1.id

    end_processing_session(db_session, session1.id)
    assert get_active_session_for_camera(db_session, "cam_1") is None


def test_ensure_default_camera_creates_site_and_camera(db_session: Session) -> None:
    assert list_sites(db_session) == []

    camera = ensure_default_camera(db_session)
    assert camera.id == "cam_webcam"
    assert camera.name == "Webcam"
    assert camera.source == "0"

    sites = list_sites(db_session)
    assert len(sites) == 1
    assert sites[0].id == "site_local"

    # Second call is idempotent.
    camera2 = ensure_default_camera(db_session)
    assert camera2.id == camera.id
    assert len(list_sites(db_session)) == 1


def test_list_sessions_for_camera(db_session: Session) -> None:
    create_site(db_session, site_id="site_1", name="Test Site")
    create_camera(db_session, camera_id="cam_1", name="Cam 1", source="0", site_id="site_1")

    assert list_sessions_for_camera(db_session, "cam_1") == []

    s1 = create_processing_session(db_session, camera_id="cam_1")
    s2 = create_processing_session(db_session, camera_id="cam_1")

    sessions = list_sessions_for_camera(db_session, "cam_1")
    assert len(sessions) == 2
    # Most recent first.
    assert sessions[0].id == s2.id
    assert sessions[1].id == s1.id


def test_init_db_creates_tables() -> None:
    """init_db should create all tables without error."""
    init_db()  # create_all is idempotent; should not raise
