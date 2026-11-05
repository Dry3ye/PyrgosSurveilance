"""Unit tests for pose estimation (MediaPipe backbone).

Tests the pure logic helpers that don't require a camera or MediaPipe model
downloads, plus graceful behaviour when no pose is detected in a frame.
"""

from __future__ import annotations

import numpy as np
from app.models.pose import (
    LEFT_HIP,
    LEFT_SHOULDER,
    RIGHT_HIP,
    RIGHT_SHOULDER,
    SKELETON_CONNECTIONS,
    PoseEstimator,
    PoseLandmark,
    PoseResult,
)
from app.models.pose_detector import PoseDetector


def _make_landmark(x: float, y: float, visibility: float = 1.0) -> PoseLandmark:
    return PoseLandmark(x=x, y=y, z=0.0, visibility=visibility)


def test_pose_result_skeleton_lines_empty() -> None:
    """No landmarks → no skeleton lines."""
    result = PoseResult(
        pose_landmarks=[None] * 33,
        face_landmarks=[None] * 5,
        left_hand_landmarks=[],
        right_hand_landmarks=[],
    )
    lines = result.skeleton_lines(width=640, height=480)
    assert lines == []


def test_pose_result_skeleton_lines_with_landmarks() -> None:
    """Visible landmarks produce skeleton line segments."""
    lm = [None] * 33
    lm[0] = _make_landmark(0.5, 0.2)  # nose
    lm[LEFT_SHOULDER] = _make_landmark(0.4, 0.3)
    lm[RIGHT_SHOULDER] = _make_landmark(0.6, 0.3)
    result = PoseResult(
        pose_landmarks=lm,
        face_landmarks=[None] * 5,
        left_hand_landmarks=[],
        right_hand_landmarks=[],
    )
    lines = result.skeleton_lines(width=640, height=480)
    # nose→left_shoulder and nose→right_shoulder should both be present
    assert len(lines) >= 2
    # Check pixel coordinates are within frame
    for (x1, y1), (x2, y2) in lines:
        assert 0 <= x1 <= 640 and 0 <= y1 <= 480
        assert 0 <= x2 <= 640 and 0 <= y2 <= 480


def test_pose_result_skeleton_lines_filters_low_visibility() -> None:
    """Landmarks below visibility threshold are excluded."""
    lm = [None] * 33
    lm[0] = _make_landmark(0.5, 0.2, visibility=0.9)  # nose - visible
    lm[LEFT_SHOULDER] = _make_landmark(0.4, 0.3, visibility=0.1)  # invisible
    lm[RIGHT_SHOULDER] = _make_landmark(0.6, 0.3, visibility=0.9)
    result = PoseResult(
        pose_landmarks=lm,
        face_landmarks=[None] * 5,
        left_hand_landmarks=[],
        right_hand_landmarks=[],
    )
    lines = result.skeleton_lines(width=640, height=480, min_visibility=0.3)
    # nose→left_shoulder excluded (low visibility), nose→right_shoulder included
    assert len(lines) == 1


def test_classify_posture_upright() -> None:
    estimator = PoseEstimator()
    assert estimator._classify_posture(5.0) == "upright"
    assert estimator._classify_posture(0.0) == "upright"


def test_classify_posture_slouching() -> None:
    estimator = PoseEstimator(posture_slouch_threshold=20.0)
    assert estimator._classify_posture(25.0) == "slouching"
    assert estimator._classify_posture(20.0) == "slouching"


def test_classify_posture_falling() -> None:
    estimator = PoseEstimator(fall_torso_angle_threshold=45.0)
    assert estimator._classify_posture(50.0) == "falling"
    assert estimator._classify_posture(45.0) == "falling"


def _make_hand_landmarks(wrist_y: float) -> list[PoseLandmark]:
    """21 hand landmarks with wrist at index 0."""
    return [_make_landmark(0.65, wrist_y, visibility=1.0)] + [
        _make_landmark(0.65, 0.5, visibility=1.0) for _ in range(20)
    ]


def test_detect_gestures_raised_hand() -> None:
    """Hand above shoulder → raised_hand gesture."""
    lm = [None] * 33
    # Right shoulder at y=0.4, right wrist at y=0.2 (above shoulder → raised)
    lm[RIGHT_SHOULDER] = _make_landmark(0.6, 0.4)

    left_hand: list = []
    right_hand = _make_hand_landmarks(0.1)  # wrist = index 0, above shoulder

    gestures = PoseEstimator._detect_gestures(
        left_hand,
        right_hand,
        lm,  # type: ignore[arg-type]
    )
    assert "raised_hand" in gestures


def test_detect_gestures_no_raise() -> None:
    """Hand below shoulder → no gesture."""
    lm = [None] * 33
    lm[RIGHT_SHOULDER] = _make_landmark(0.6, 0.4)
    # Wrist below shoulder (larger y = lower in image)
    right_hand = _make_hand_landmarks(0.6)

    gestures = PoseEstimator._detect_gestures([], right_hand, lm)  # type: ignore[arg-type]
    assert gestures == []


def test_bbox_from_landmarks() -> None:
    lm = [None] * 33
    lm[0] = _make_landmark(0.5, 0.3)
    lm[LEFT_SHOULDER] = _make_landmark(0.4, 0.4)
    lm[RIGHT_SHOULDER] = _make_landmark(0.6, 0.4)
    lm[LEFT_HIP] = _make_landmark(0.45, 0.6)
    lm[RIGHT_HIP] = _make_landmark(0.55, 0.6)

    bbox = PoseEstimator._bbox_from_landmarks(lm, 640, 480)  # type: ignore[arg-type]
    assert bbox is not None
    x1, y1, x2, y2 = bbox
    assert x1 >= 0 and y1 >= 0
    assert x2 <= 640 and y2 <= 480
    assert x2 > x1 and y2 > y1


def test_bbox_from_landmarks_empty() -> None:
    bbox = PoseEstimator._bbox_from_landmarks([None] * 33, 640, 480)  # type: ignore[arg-type]
    assert bbox is None


def test_pose_detector_blank_frame() -> None:
    """PoseDetector on a blank frame returns no detections and no crash."""
    detector = PoseDetector()
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    detections = detector.detect(frame)
    assert detections == []
    assert detector.last_result == []
    detector.close()


def test_pose_estimator_init_defaults() -> None:
    estimator = PoseEstimator()
    assert estimator.model_complexity == 1
    assert estimator.min_detection_confidence == 0.5
    assert estimator.enable_face_mesh is True
    assert estimator.enable_hands is True
    assert estimator.fall_torso_angle_threshold == 45.0
    assert estimator.posture_slouch_threshold == 20.0
    estimator.close()


def test_skeleton_connections_non_empty() -> None:
    assert len(SKELETON_CONNECTIONS) > 0
    # All connections reference valid landmark indices (0-32)
    for i, j in SKELETON_CONNECTIONS:
        assert 0 <= i <= 32
        assert 0 <= j <= 32


def test_pose_detector_create_from_settings() -> None:
    from app.config import settings

    detector = PoseDetector(
        model_complexity=settings.pose_model_complexity,
        min_detection_confidence=settings.pose_min_detection_confidence,
        min_tracking_confidence=settings.pose_min_tracking_confidence,
        enable_face_mesh=settings.pose_enable_face_mesh,
        enable_hands=settings.pose_enable_hands,
        fall_torso_angle_threshold=settings.fall_torso_angle_threshold,
        posture_slouch_threshold=settings.posture_slouch_threshold,
        confidence_threshold=settings.detection_confidence,
    )
    assert detector is not None
    detector.close()
