"""Pose-based detector wrapping :class:`PoseEstimator`.

Produces :class:`Detection` objects for pose-derived events so they can flow
through the existing tracking / zone / incident pipeline alongside regular
person detections:

* ``person`` — one detection per estimated person (from pose landmarks)
* ``gesture_raised_hand`` — one or both hands raised above shoulder
* ``fall_risk`` — torso near-horizontal (likely fall)
* ``posture_slouching`` / ``posture_bending`` — poor torso alignment

Pose keypoints and derived metrics are also exposed via
:attr:`PoseDetector.last_result` for the WebSocket frontend to draw
skeletons and head-pose indicators.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from app.config import settings
from app.models.detector import BaseDetector, Detection
from app.models.pose import PoseEstimator, PoseResult


class PoseDetector(BaseDetector):
    """MediaPipe pose detector conforming to :class:`BaseDetector`."""

    def __init__(
        self,
        model_complexity: int = 1,
        min_detection_confidence: float = 0.5,
        min_tracking_confidence: float = 0.5,
        enable_face_mesh: bool = True,
        enable_hands: bool = True,
        fall_torso_angle_threshold: float = 45.0,
        posture_slouch_threshold: float = 20.0,
        confidence_threshold: float = 0.5,
    ) -> None:
        self.confidence_threshold = confidence_threshold
        self.estimator = PoseEstimator(
            model_complexity=model_complexity,
            min_detection_confidence=min_detection_confidence,
            min_tracking_confidence=min_tracking_confidence,
            enable_face_mesh=enable_face_mesh,
            enable_hands=enable_hands,
            fall_torso_angle_threshold=fall_torso_angle_threshold,
            posture_slouch_threshold=posture_slouch_threshold,
        )
        self.last_result: list[PoseResult] = []

    def detect(self, frame: np.ndarray[Any, Any]) -> list[Detection]:
        """Run pose estimation and return event detections.

        Also populates :attr:`last_result` with the full :class:`PoseResult`
        list for frontend rendering.
        """
        self.last_result = self.estimator.estimate(frame)
        detections: list[Detection] = []

        for result in self.last_result:
            # Person detection from pose landmarks.
            if result.person_bbox is not None:
                x1, y1, x2, y2 = result.person_bbox
                detections.append(
                    Detection(
                        "person",
                        min(1.0, max(lm.visibility for lm in result.pose_landmarks if lm)),
                        x1,
                        y1,
                        x2,
                        y2,
                    )
                )

            # Pose-derived event detections.
            if result.fall_risk and result.person_bbox is not None:
                x1, y1, x2, y2 = result.person_bbox
                detections.append(Detection("fall_risk", 0.9, x1, y1, x2, y2))
            if result.posture == "slouching" and result.person_bbox is not None:
                x1, y1, x2, y2 = result.person_bbox
                detections.append(Detection("posture_slouching", 0.8, x1, y1, x2, y2))
            elif result.posture == "bending" and result.person_bbox is not None:
                x1, y1, x2, y2 = result.person_bbox
                detections.append(Detection("posture_bending", 0.8, x1, y1, x2, y2))

            # Gesture detections.
            if "raised_hand" in result.gestures and result.person_bbox is not None:
                x1, y1, x2, y2 = result.person_bbox
                detections.append(Detection("gesture_raised_hand", 0.85, x1, y1, x2, y2))

        return detections

    def close(self) -> None:
        """Release MediaPipe resources."""
        self.estimator.close()


def create_pose_detector() -> PoseDetector:
    """Build a :class:`PoseDetector` from application settings."""
    return PoseDetector(
        model_complexity=settings.pose_model_complexity,
        min_detection_confidence=settings.pose_min_detection_confidence,
        min_tracking_confidence=settings.pose_min_tracking_confidence,
        enable_face_mesh=settings.pose_enable_face_mesh,
        enable_hands=settings.pose_enable_hands,
        fall_torso_angle_threshold=settings.fall_torso_angle_threshold,
        posture_slouch_threshold=settings.posture_slouch_threshold,
        confidence_threshold=settings.detection_confidence,
    )
