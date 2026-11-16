"""Application configuration for Pyrgos."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_name: str = "Pyrgos"
    debug: bool = False
    demo_mode: bool = True
    detection_confidence: float = 0.25
    detector_backend: Literal["hog", "yolo"] = "yolo"
    yolo_model: str = "yolo26n.pt"
    yolo_device: str = "cpu"
    yolo_image_size: int = Field(default=640, ge=128, le=1920)
    max_cameras: int = 16
    host: str = "0.0.0.0"  # noqa: S104 — intentional: service binds to all interfaces for site camera access  # nosec
    port: int = 8000
    secret_key: str = ""
    detection_workers: int = 4  # thread pool size for CPU-bound CV detection
    cache_ttl_seconds: int = 30  # TTL for frame-result cache (seconds)
    cache_max_size: int = 1000  # max entries in frame-result cache
    api_key: str = ""  # required for production (DEMO_MODE=false)
    rate_limit_per_minute: int = 60  # requests per minute per client IP
    database_url: str = "sqlite:///./pyrgos.db"  # persistent configuration store
    # Tracking settings (C01 Multi-person tracking)
    track_confirmation: int = 3  # valid observations to confirm a track
    track_gap_seconds: float = 1.0  # gap before expiring a lost track
    track_iou_threshold: float = 0.3  # IoU threshold for detection-to-track matching

    # Zone / dwell settings (C02 Restricted areas and intrusion detection)
    zone_confirmation_seconds: float = 2.0  # dwell duration before incident
    zone_exit_confirmation_seconds: float = 1.0  # dwell duration to clear
    # Longest allowed gap between usable observations before the coverage is
    # interrupted.  Dwell and clearance never span a longer gap.
    observation_max_gap_seconds: float = 1.0

    # Live RTSP ingestion (Phase 2B).  Empty path means no RTSP cameras.
    camera_config_path: str = ""  # TOML file: cameras, stream URLs without credentials
    inference_workers: int = Field(default=2, ge=1, le=8)  # shared inference pool size
    rtsp_open_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    rtsp_read_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    rtsp_backoff_initial_seconds: float = Field(default=1.0, gt=0)
    rtsp_backoff_max_seconds: float = Field(default=30.0, gt=0)
    rtsp_backoff_jitter: float = Field(default=0.2, ge=0, le=1)
    # No frame for this long: the camera is offline.
    camera_offline_seconds: float = Field(default=5.0, gt=0)
    # A frame older than this when its turn comes is dropped, not processed.
    stale_frame_seconds: float = Field(default=1.0, gt=0)
    # An inference call longer than this is reported as a stall.
    inference_timeout_seconds: float = Field(default=10.0, gt=0)
    zone_refresh_seconds: float = Field(default=2.0, gt=0)
    ingest_shutdown_seconds: float = Field(default=10.0, gt=0)

    # Incident routing and contractor notifications (Phase 3).  Empty path means no
    # routes, so every new live incident is recorded as unrouted.
    contractor_config_path: str = ""  # TOML file: contractors, routes, zone severities
    # Master switch.  While False, initial alerts are created but held, so nothing is
    # sent until contractor routes and recipients are configured and checked.
    notifications_send_enabled: bool = False
    # RTSP-origin alerts stay held until the RTSP health and dwell checks are verified
    # on real hardware (docs/NOTIFICATIONS.md).
    notifications_rtsp_enabled: bool = False
    # Delivery worker (Phase 3B).  The lease must outlast the send timeout.
    # "none" disables sending entirely.  "fake" is for tests and the local demonstration.
    # A real provider is added behind app/notifications/provider.py at deployment.
    email_provider: str = "none"
    notification_lease_seconds: float = Field(default=120.0, gt=0)
    notification_send_timeout_seconds: float = Field(default=20.0, gt=0)
    notification_max_attempts: int = Field(default=6, ge=1)
    notification_backoff_base_seconds: float = Field(default=30.0, gt=0)
    notification_backoff_cap_seconds: float = Field(default=3600.0, gt=0)
    notification_poll_seconds: float = Field(default=5.0, gt=0)
    # Local time for messages and report periods (Phase 3C).
    reporting_timezone: str = "Africa/Johannesburg"
    # Contractor reports (Phase 3C).  An empty rollout date means no reports at all.
    report_rollout_date: str = ""  # ISO date, local; periods starting before it are skipped
    report_delivery_hour: int = Field(default=8, ge=0, le=23)
    report_dir: str = "./reports"  # restricted storage; not served over HTTP
    report_max_batch: int = Field(default=10, ge=1)
    # How often the worker checks for due reports.  Each check is cheap when nothing is due.
    report_catchup_interval_seconds: float = Field(default=300.0, gt=0)

    # Pose estimation settings (C03 Pose estimation: skeleton, head movement, gestures, falls)
    pose_enabled: bool = True
    pose_model_complexity: int = 1  # 0=lite, 1=full, 2=heavy
    pose_min_detection_confidence: float = 0.5
    pose_min_tracking_confidence: float = 0.5
    pose_enable_face_mesh: bool = True  # head pose / gaze
    pose_enable_hands: bool = True  # gestures
    fall_torso_angle_threshold: float = 45.0  # degrees from vertical = fall risk
    posture_slouch_threshold: float = 20.0  # degrees from vertical = slouching

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        """Ensure required settings are present when not in demo mode."""
        if not self.demo_mode and not self.secret_key:
            raise ValueError(  # noqa: TRY003 — validation message for configuration error
                "SECRET_KEY is required when demo_mode=false. "
                "Set SECRET_KEY in .env or environment for production deployments."
            )
        if not 0.0 < self.detection_confidence <= 1.0:
            raise ValueError(  # noqa: TRY003 — validation message for configuration error
                "DETECTION_CONFIDENCE must be between 0 and 1"
            )
        if self.max_cameras < 1:
            raise ValueError(  # noqa: TRY003 — validation message for configuration error
                "MAX_CAMERAS must be at least 1"
            )
        if self.yolo_image_size < 128 or self.yolo_image_size > 1920:
            raise ValueError(  # noqa: TRY003 — validation message for configuration error
                "YOLO_IMAGE_SIZE must be between 128 and 1920"
            )
        valid_devices = {"cpu", "cuda", "mps", "0", "1", "2", "3"}
        if self.yolo_device not in valid_devices:
            raise ValueError(  # noqa: TRY003 — validation message for configuration error
                f"YOLO_DEVICE must be one of {sorted(valid_devices)}"
            )
        if self.track_confirmation < 1:
            raise ValueError(  # noqa: TRY003 — validation message for configuration error
                "TRACK_CONFIRMATION must be at least 1"
            )
        if self.track_gap_seconds < 0:
            raise ValueError(  # noqa: TRY003 — validation message for configuration error
                "TRACK_GAP_SECONDS must not be negative"
            )
        if not 0.0 < self.track_iou_threshold <= 1.0:
            raise ValueError(  # noqa: TRY003 — validation message for configuration error
                "TRACK_IOU_THRESHOLD must be between 0 and 1"
            )
        if self.zone_confirmation_seconds < 0:
            raise ValueError(  # noqa: TRY003 — validation message for configuration error
                "ZONE_CONFIRMATION_SECONDS must not be negative"
            )
        if self.notification_lease_seconds <= self.notification_send_timeout_seconds * 2:
            raise ValueError(  # noqa: TRY003 — validation message for configuration error
                "NOTIFICATION_LEASE_SECONDS must be more than twice NOTIFICATION_SEND_TIMEOUT_SECONDS"
            )
        if self.observation_max_gap_seconds <= 0:
            raise ValueError(  # noqa: TRY003 — validation message for configuration error
                "OBSERVATION_MAX_GAP_SECONDS must be positive"
            )
        if self.rtsp_backoff_max_seconds < self.rtsp_backoff_initial_seconds:
            raise ValueError(  # noqa: TRY003 — validation message for configuration error
                "RTSP_BACKOFF_MAX_SECONDS must be at least RTSP_BACKOFF_INITIAL_SECONDS"
            )
        if self.zone_exit_confirmation_seconds < 0:
            raise ValueError(  # noqa: TRY003 — validation message for configuration error
                "ZONE_EXIT_CONFIRMATION_SECONDS must not be negative"
            )
        return self


settings = Settings()
