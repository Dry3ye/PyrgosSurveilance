"""SQLAlchemy ORM models for persistent configuration.

Phase 0 Foundation: defines the core entities from Section 8 of the product
brief — Site, Camera, and ProcessingSession.  These replace the volatile
in-memory camera registry and provide the camera/session boundaries required
from the very first release.

Timestamps are timezone-aware UTC for persistence; display uses the site's
configured timezone.  Monotonic elapsed time is used for live timers.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum as PyEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class DbBase(DeclarativeBase):
    """Base class for all SQLAlchemy models."""


class CameraHealth(PyEnum):
    """Reported health state of a camera source."""

    unknown = "unknown"
    warming = "warming"
    healthy = "healthy"
    reconnecting = "reconnecting"
    stale = "stale"
    offline = "offline"


class Site(DbBase):
    """A physical site or deployment location."""

    __tablename__ = "sites"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    display_timezone: Mapped[str] = mapped_column(String(64), default="UTC", nullable=False)
    operational_status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    cameras: Mapped[list["Camera"]] = relationship(
        back_populates="site", cascade="all, delete-orphan"
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "display_timezone": self.display_timezone,
            "operational_status": self.operational_status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Camera(DbBase):
    """A configured camera source belonging to a site.

    Credentials are stored outside ordinary camera responses (see
    credentials_reference).  Dimensions and calibration version support
    normalized-coordinate zones and floor anchors.
    """

    __tablename__ = "cameras"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    site_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("sites.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    source: Mapped[str] = mapped_column(String(500), nullable=False)  # RTSP URL, /dev/video0, etc.
    credentials_reference: Mapped[str | None] = mapped_column(String(200), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    calibration_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    health: Mapped[str] = mapped_column(
        String(32), default=CameraHealth.unknown.value, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    site: Mapped["Site | None"] = relationship(back_populates="cameras")
    sessions: Mapped[list["ProcessingSession"]] = relationship(
        back_populates="camera", cascade="all, delete-orphan"
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "site_id": self.site_id,
            "name": self.name,
            "source": self.source,
            "credentials_reference": self.credentials_reference,
            "enabled": self.enabled,
            "width": self.width,
            "height": self.height,
            "calibration_version": self.calibration_version,
            "health": self.health,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class ProcessingSession(DbBase):
    """A processing session for one camera.

    Reconnects start a new session; old sessions never inherit new people.
    Session boundaries provide track identity scoping per camera.
    """

    __tablename__ = "processing_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    camera_id: Mapped[str] = mapped_column(String(64), ForeignKey("cameras.id"), nullable=False)
    start_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    end_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reconnect_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)

    camera: Mapped["Camera"] = relationship(back_populates="sessions")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "camera_id": self.camera_id,
            "start_time": self.start_time.isoformat() if self.start_time else None,
            "end_time": self.end_time.isoformat() if self.end_time else None,
            "reconnect_reason": self.reconnect_reason,
        }
