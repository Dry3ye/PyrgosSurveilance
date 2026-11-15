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
    Text,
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
    zones: Mapped[list["Zone"]] = relationship(
        back_populates="camera", cascade="all, delete-orphan"
    )
    incidents: Mapped[list["Incident"]] = relationship(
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


class ZoneCondition(PyEnum):
    """Condition lifecycle states for zone incidents (Section 6)."""

    clear = "clear"
    pending_confirmation = "pending_confirmation"
    active = "active"
    pending_clearance = "pending_clearance"
    ended = "ended"
    observation_unavailable = "observation_unavailable"


class IncidentReviewState(PyEnum):
    """Human workflow states for incident review (Section 6)."""

    new = "new"
    acknowledged = "acknowledged"
    reviewed = "reviewed"
    closed = "closed"


class Zone(DbBase):
    """A polygonal danger zone belonging to a camera.

    Polygon vertices are in pixels of the *reference frame* given by
    ``reference_width`` x ``reference_height``.  Zones without reference
    dimensions are legacy: webcam evaluation compares them with raw frame
    pixels, while RTSP and replay treat them as uncalibrated.  See
    ``app/services/geometry.py``.  Floor contact uses the bottom-centre of a
    person's bounding box.
    """

    __tablename__ = "zones"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    zone_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    camera_id: Mapped[str] = mapped_column(String(64), ForeignKey("cameras.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # Pixel polygon in the reference frame: list of [x, y] pairs.
    polygon_json: Mapped[str] = mapped_column(Text, nullable=False)
    # Reference frame the polygon was drawn on.  Both are NULL for legacy zones.
    reference_width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reference_height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Camera calibration version this zone was last validated under (None = never).
    calibration_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    severity: Mapped[str] = mapped_column(String(16), default="high", nullable=False)
    confirmation_duration_seconds: Mapped[float] = mapped_column(default=2.0, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    camera: Mapped["Camera"] = relationship(back_populates="zones")
    incidents: Mapped[list["Incident"]] = relationship(
        back_populates="zone", cascade="all, delete-orphan"
    )

    def to_dict(self) -> dict[str, Any]:
        import json

        return {
            "id": self.id,
            "zone_id": self.zone_id,
            "camera_id": self.camera_id,
            "name": self.name,
            "polygon": json.loads(self.polygon_json),
            "reference": (
                {"width": self.reference_width, "height": self.reference_height}
                if self.reference_width is not None and self.reference_height is not None
                else None
            ),
            "geometry_status": (
                "calibrated"
                if self.reference_width is not None and self.reference_height is not None
                else "uncalibrated"
            ),
            "calibration_version": self.calibration_version,
            "severity": self.severity,
            "confirmation_duration_seconds": self.confirmation_duration_seconds,
            "active": self.active,
            "version": self.version,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class Incident(DbBase):
    """A safety incident tied to a camera, track, and zone/rule.

    Condition lifecycle: clear → pending_confirmation → active →
    pending_clearance → ended (or observation_unavailable).
    Human workflow: new → acknowledged → reviewed → closed.
    """

    __tablename__ = "incidents"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    camera_id: Mapped[str] = mapped_column(String(64), ForeignKey("cameras.id"), nullable=False)
    track_id: Mapped[str] = mapped_column(String(128), nullable=False)
    zone_id: Mapped[str] = mapped_column(String(64), ForeignKey("zones.id"), nullable=False)
    condition_state: Mapped[str] = mapped_column(
        String(32), default=ZoneCondition.clear.value, nullable=False
    )
    review_state: Mapped[str] = mapped_column(
        String(32), default=IncidentReviewState.new.value, nullable=False
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Integer, nullable=True)
    coverage_gaps: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Last time a usable observation updated this incident (reconciliation uses it).
    last_observed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Most recent observation interruption.  Distinct from a confirmed exit.
    interrupted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    interruption_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)

    camera: Mapped["Camera"] = relationship(back_populates="incidents")
    zone: Mapped["Zone"] = relationship(back_populates="incidents")

    def to_dict(self) -> dict[str, Any]:
        import json

        return {
            "id": self.id,
            "camera_id": self.camera_id,
            "track_id": self.track_id,
            "zone_id": self.zone_id,
            "condition_state": self.condition_state,
            "review_state": self.review_state,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "confirmed_at": self.confirmed_at.isoformat() if self.confirmed_at else None,
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
            "duration_seconds": self.duration_seconds,
            "coverage_gaps": json.loads(self.coverage_gaps) if self.coverage_gaps else None,
            "interrupted": self.interrupted_at is not None
            or bool(self.coverage_gaps and json.loads(self.coverage_gaps)),
            "interrupted_at": self.interrupted_at.isoformat() if self.interrupted_at else None,
            "interruption_reason": self.interruption_reason,
            "last_observed_at": (
                self.last_observed_at.isoformat() if self.last_observed_at else None
            ),
        }
