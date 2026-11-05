"""Unit tests for application configuration and production settings validation.

Covers the standing constraint: authentication and safe secret handling are
required whenever remote access is introduced (demo_mode=false), not postponed.
"""

from __future__ import annotations

import pytest
from app.config import Settings

# ---------------------------------------------------------------------------
# Production secret validation
# ---------------------------------------------------------------------------


def test_secret_key_required_when_not_demo_mode() -> None:
    """SECRET_KEY must be set when demo_mode=false (production)."""
    with pytest.raises(ValueError, match="SECRET_KEY is required"):
        Settings(demo_mode=False, secret_key="")


def test_secret_key_must_be_non_empty_in_production() -> None:
    """SECRET_KEY must be non-empty when demo_mode=false."""
    with pytest.raises(ValueError, match="SECRET_KEY is required"):
        Settings(demo_mode=False, secret_key="")


def test_secret_key_not_required_in_demo_mode() -> None:
    """SECRET_KEY is optional in demo_mode (default)."""
    settings = Settings(demo_mode=True, secret_key="")
    assert settings.demo_mode is True
    assert settings.secret_key == ""


def test_secret_key_present_in_production() -> None:
    """Valid production config with SECRET_KEY set should not raise."""
    test_secret = "strong-secret-key-12345"  # noqa: S105
    settings = Settings(demo_mode=False, secret_key=test_secret)
    assert settings.demo_mode is False
    assert settings.secret_key == test_secret


# ---------------------------------------------------------------------------
# Detection confidence validation
# ---------------------------------------------------------------------------


def test_detection_confidence_must_be_between_0_and_1() -> None:
    with pytest.raises(ValueError, match="DETECTION_CONFIDENCE must be between 0 and 1"):
        Settings(detection_confidence=0.0)

    with pytest.raises(ValueError, match="DETECTION_CONFIDENCE must be between 0 and 1"):
        Settings(detection_confidence=1.5)

    # Valid values should not raise
    Settings(detection_confidence=0.5)
    Settings(detection_confidence=1.0)


# ---------------------------------------------------------------------------
# Camera / tracking validation
# ---------------------------------------------------------------------------


def test_max_cameras_must_be_at_least_1() -> None:
    with pytest.raises(ValueError, match="MAX_CAMERAS must be at least 1"):
        Settings(max_cameras=0)

    Settings(max_cameras=1)


def test_track_confirmation_must_be_at_least_1() -> None:
    with pytest.raises(ValueError, match="TRACK_CONFIRMATION must be at least 1"):
        Settings(track_confirmation=0)

    Settings(track_confirmation=1)


def test_track_gap_seconds_must_not_be_negative() -> None:
    with pytest.raises(ValueError, match="TRACK_GAP_SECONDS must not be negative"):
        Settings(track_gap_seconds=-0.5)

    Settings(track_gap_seconds=0.0)


def test_track_iou_threshold_must_be_between_0_and_1() -> None:
    with pytest.raises(ValueError, match="TRACK_IOU_THRESHOLD must be between 0 and 1"):
        Settings(track_iou_threshold=0.0)

    with pytest.raises(ValueError, match="TRACK_IOU_THRESHOLD must be between 0 and 1"):
        Settings(track_iou_threshold=1.5)

    Settings(track_iou_threshold=0.3)


# ---------------------------------------------------------------------------
# Zone validation
# ---------------------------------------------------------------------------


def test_zone_confirmation_seconds_must_not_be_negative() -> None:
    with pytest.raises(ValueError, match="ZONE_CONFIRMATION_SECONDS must not be negative"):
        Settings(zone_confirmation_seconds=-1.0)

    Settings(zone_confirmation_seconds=0.0)


def test_zone_exit_confirmation_seconds_must_not_be_negative() -> None:
    with pytest.raises(ValueError, match="ZONE_EXIT_CONFIRMATION_SECONDS must not be negative"):
        Settings(zone_exit_confirmation_seconds=-1.0)

    Settings(zone_exit_confirmation_seconds=0.0)


# ---------------------------------------------------------------------------
# YOLO device validation
# ---------------------------------------------------------------------------


def test_yolo_device_must_be_valid() -> None:
    with pytest.raises(ValueError, match="YOLO_DEVICE must be one of"):
        Settings(yolo_device="invalid")

    for valid in ("cpu", "cuda", "mps", "0", "1"):
        Settings(yolo_device=valid)


# ---------------------------------------------------------------------------
# YOLO image size validation
# ---------------------------------------------------------------------------


def test_yolo_image_size_must_be_in_range() -> None:
    with pytest.raises(ValueError):
        Settings(yolo_image_size=100)

    with pytest.raises(ValueError):
        Settings(yolo_image_size=2000)

    Settings(yolo_image_size=640)
