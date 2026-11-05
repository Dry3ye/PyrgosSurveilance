"""Pose estimation with MediaPipe.

Provides :class:`PoseEstimator` which wraps MediaPipe Pose, Face Mesh and
Hands to produce per-person pose data:

* 33 pose landmarks for stickman / skeleton drawing
* Head pose (yaw / pitch / roll) for head-movement detection
* Hand landmarks for gesture recognition
* Torso angle for posture and fall-risk assessment

All coordinates are normalized to the 0-1 range relative to frame dimensions,
consistent with zone polygon coordinates elsewhere in the codebase.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

import cv2
import mediapipe as mp  # type: ignore[import-untyped]
import numpy as np

# ---------------------------------------------------------------------------
# MediaPipe Pose landmark indices (33 total)
# ---------------------------------------------------------------------------
# 0: nose
# 1-10: eyes, ears, mouth
# 11: left_shoulder, 12: right_shoulder
# 13: left_elbow, 14: right_elbow
# 15: left_wrist, 16: right_wrist
# 23: left_hip, 24: right_hip
# 25: left_knee, 26: right_knee
# 27: left_ankle, 28: right_ankle
NOSE = 0
LEFT_SHOULDER = 11
RIGHT_SHOULDER = 12
LEFT_ELBOW = 13
RIGHT_ELBOW = 14
LEFT_WRIST = 15
RIGHT_WRIST = 16
LEFT_HIP = 23
RIGHT_HIP = 24
LEFT_KNEE = 25
RIGHT_KNEE = 26
LEFT_ANKLE = 27
RIGHT_ANKLE = 28

# Pairs of pose landmark indices to connect for stickman drawing.
SKELETON_CONNECTIONS: list[tuple[int, int]] = [
    # Head to shoulders
    (NOSE, LEFT_SHOULDER),
    (NOSE, RIGHT_SHOULDER),
    # Torso
    (LEFT_SHOULDER, RIGHT_SHOULDER),
    (LEFT_SHOULDER, LEFT_HIP),
    (RIGHT_SHOULDER, RIGHT_HIP),
    (LEFT_HIP, RIGHT_HIP),
    # Left arm
    (LEFT_SHOULDER, LEFT_ELBOW),
    (LEFT_ELBOW, LEFT_WRIST),
    # Right arm
    (RIGHT_SHOULDER, RIGHT_ELBOW),
    (RIGHT_ELBOW, RIGHT_WRIST),
    # Left leg
    (LEFT_HIP, LEFT_KNEE),
    (LEFT_KNEE, LEFT_ANKLE),
    # Right leg
    (RIGHT_HIP, RIGHT_KNEE),
    (RIGHT_KNEE, RIGHT_ANKLE),
]


@dataclass
class PoseLandmark:
    """A single normalized pose landmark."""

    x: float
    y: float
    z: float
    visibility: float


@dataclass
class PoseResult:
    """Pose estimation result for one person in a frame.

    Attributes
    ----------
    pose_landmarks:
        33 pose landmarks (index per MediaPipe Pose), or None per landmark
        if not detected.
    face_landmarks:
        Key face landmarks [nose, left_eye, right_eye, mouth_left,
        mouth_right] for head-pose estimation, or None per landmark.
    left_hand_landmarks / right_hand_landmarks:
        21 hand landmarks each, or None if no hand detected.
    head_yaw / head_pitch / head_roll:
        Head orientation in degrees.  Yaw: negative = left, positive = right.
        Pitch: negative = looking down, positive = looking up.
        Roll: negative = head tilted left, positive = tilted right.
    torso_angle:
        Degrees of the torso axis from vertical.  0 = perfectly upright,
        larger = more leaned over.
    fall_risk:
        True if the torso is near-horizontal (likely fall).
    posture:
        ``"upright"``, ``"slouching"`` or ``"bending"``.
    gestures:
        Detected gesture labels, e.g. ``["raised_hand"]``.
    person_bbox:
        Bounding box in pixels derived from pose landmarks, or None.
    """

    pose_landmarks: list[PoseLandmark]
    face_landmarks: list[PoseLandmark | None]
    left_hand_landmarks: list[PoseLandmark]
    right_hand_landmarks: list[PoseLandmark]
    head_yaw: float = 0.0
    head_pitch: float = 0.0
    head_roll: float = 0.0
    torso_angle: float = 0.0
    fall_risk: bool = False
    posture: str = "upright"
    gestures: list[str] = field(default_factory=list)
    person_bbox: tuple[int, int, int, int] | None = None

    def skeleton_lines(
        self,
        width: int,
        height: int,
        min_visibility: float = 0.3,
    ) -> list[tuple[tuple[int, int], tuple[int, int]]]:
        """Return line segments for stickman drawing in pixel coordinates.

        Only includes connections where both landmarks are visible enough.
        """
        lines: list[tuple[tuple[int, int], tuple[int, int]]] = []
        lm = self.pose_landmarks
        for i, j in SKELETON_CONNECTIONS:
            a = lm[i]
            b = lm[j]
            if a is None or b is None:
                continue
            if a.visibility < min_visibility or b.visibility < min_visibility:
                continue
            lines.append(
                (
                    (int(a.x * width), int(a.y * height)),
                    (int(b.x * width), int(b.y * height)),
                )
            )
        return lines


class PoseEstimator:
    """Estimate human pose from a BGR frame using MediaPipe.

    Runs Pose, Face Mesh and Hands solutions.  Face Mesh is used only for a
    small subset of landmarks needed for head-pose estimation (nose, eyes,
    mouth corners), keeping the per-frame cost low.
    """

    def __init__(
        self,
        model_complexity: int = 1,
        min_detection_confidence: float = 0.5,
        min_tracking_confidence: float = 0.5,
        enable_face_mesh: bool = True,
        enable_hands: bool = True,
        fall_torso_angle_threshold: float = 45.0,
        posture_slouch_threshold: float = 20.0,
    ) -> None:
        self.model_complexity = model_complexity
        self.min_detection_confidence = min_detection_confidence
        self.min_tracking_confidence = min_tracking_confidence
        self.enable_face_mesh = enable_face_mesh
        self.enable_hands = enable_hands
        self.fall_torso_angle_threshold = fall_torso_angle_threshold
        self.posture_slouch_threshold = posture_slouch_threshold

        self._pose = mp.solutions.pose.Pose(
            static_image_mode=False,
            model_complexity=model_complexity,
            smooth_landmarks=True,
            enable_segmentation=False,
            smooth_segmentation=True,
            min_detection_confidence=min_detection_confidence,
            min_tracking_confidence=min_tracking_confidence,
        )
        if enable_face_mesh:
            self._face_mesh = mp.solutions.face_mesh.FaceMesh(
                static_image_mode=False,
                max_num_faces=1,
                refine_landmarks=True,
                min_detection_confidence=min_detection_confidence,
                min_tracking_confidence=min_tracking_confidence,
            )
        else:
            self._face_mesh = None
        if enable_hands:
            self._hands = mp.solutions.hands.Hands(
                static_image_mode=False,
                max_num_hands=2,
                min_detection_confidence=min_detection_confidence,
                min_tracking_confidence=min_tracking_confidence,
            )
        else:
            self._hands = None

        self._prev_torso_angle: float | None = None
        self._prev_torso_time: float | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def estimate(self, frame: np.ndarray[Any, Any]) -> list[PoseResult]:
        """Estimate pose for all people in a BGR frame.

        Returns a list of :class:`PoseResult`, one per detected person.
        Currently MediaPipe Pose returns a single pose per frame, so the
        list typically has 0 or 1 entries.
        """
        if frame is None or frame.size == 0:
            return []

        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        height, width = frame.shape[:2]

        pose_results = self._pose.process(rgb)
        if not pose_results.pose_landmarks:
            return []

        lm = pose_results.pose_landmarks.landmark
        pose_landmarks = [PoseLandmark(p.x, p.y, p.z, p.visibility) for p in lm]

        # Face mesh for head pose (optional).
        face_landmarks: list[PoseLandmark | None] = [None] * 5
        head_yaw = head_pitch = head_roll = 0.0
        if self._face_mesh is not None:
            face_results = self._face_mesh.process(rgb)
            if face_results.multi_face_landmarks:
                flm = face_results.multi_face_landmarks[0].landmark
                # Key indices: 1=nose, 33=left_eye, 263=right_eye,
                # 61=mouth_left, 291=mouth_right
                key_indices = [1, 33, 263, 61, 291]
                face_landmarks = [
                    PoseLandmark(flm[i].x, flm[i].y, flm[i].z, 1.0) for i in key_indices
                ]
                head_yaw, head_pitch, head_roll = self._head_pose_from_face(flm, width, height)

        # Hands for gestures.
        left_hand: list[PoseLandmark] = []
        right_hand: list[PoseLandmark] = []
        gestures: list[str] = []
        if self._hands is not None:
            hand_results = self._hands.process(rgb)
            if hand_results.multi_hand_landmarks and hand_results.multi_handedness:
                for hand_lm, handedness in zip(
                    hand_results.multi_hand_landmarks,
                    hand_results.multi_handedness,
                    strict=False,
                ):
                    hand_label = handedness.classification[0].label  # "Left" / "Right"
                    landmarks = [PoseLandmark(p.x, p.y, p.z, 1.0) for p in hand_lm.landmark]
                    if hand_label == "Left":
                        left_hand = landmarks
                    else:
                        right_hand = landmarks
                gestures = self._detect_gestures(left_hand, right_hand, pose_landmarks)

        # Torso angle, posture, fall risk.
        torso_angle = self._torso_angle(pose_landmarks)
        posture = self._classify_posture(torso_angle)
        fall_risk = torso_angle >= self.fall_torso_angle_threshold

        # Person bounding box from pose landmarks.
        person_bbox = self._bbox_from_landmarks(pose_landmarks, width, height)

        return [
            PoseResult(
                pose_landmarks=pose_landmarks,
                face_landmarks=face_landmarks,
                left_hand_landmarks=left_hand,
                right_hand_landmarks=right_hand,
                head_yaw=head_yaw,
                head_pitch=head_pitch,
                head_roll=head_roll,
                torso_angle=torso_angle,
                fall_risk=fall_risk,
                posture=posture,
                gestures=gestures,
                person_bbox=person_bbox,
            )
        ]

    def close(self) -> None:
        """Release MediaPipe resources."""
        self._pose.close()
        if self._face_mesh is not None:
            self._face_mesh.close()
        if self._hands is not None:
            self._hands.close()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _landmark_point(
        lm: Sequence[PoseLandmark | None], index: int
    ) -> tuple[float, float] | None:
        p = lm[index] if index < len(lm) else None
        if p is None or p.visibility < 0.1:
            return None
        return (p.x, p.y)

    def _torso_angle(self, lm: Sequence[PoseLandmark | None]) -> float:
        """Angle of the torso axis from vertical, in degrees.

        Uses the midpoint of shoulders to midpoint of hips.  0 = upright.
        """
        sh_l = self._landmark_point(lm, LEFT_SHOULDER)
        sh_r = self._landmark_point(lm, RIGHT_SHOULDER)
        hp_l = self._landmark_point(lm, LEFT_HIP)
        hp_r = self._landmark_point(lm, RIGHT_HIP)
        if sh_l is None or sh_r is None or hp_l is None or hp_r is None:
            return 0.0
        sh_mid = ((sh_l[0] + sh_r[0]) / 2, (sh_l[1] + sh_r[1]) / 2)
        hp_mid = ((hp_l[0] + hp_r[0]) / 2, (hp_l[1] + hp_r[1]) / 2)
        # In image coords, y increases downward.  Vertical axis points up
        # (negative y).  Angle from vertical = atan2(dx, -dy).
        dx = hp_mid[0] - sh_mid[0]
        dy = -(hp_mid[1] - sh_mid[1])  # invert so up is positive
        angle = abs(np.degrees(np.arctan2(dx, dy)))
        return float(angle)

    def _classify_posture(self, torso_angle: float) -> str:
        if torso_angle >= self.fall_torso_angle_threshold:
            return "falling"
        if torso_angle >= self.posture_slouch_threshold:
            return "slouching"
        return "upright"

    def _head_pose_from_face(
        self,
        face_lm: Any,
        width: int,
        height: int,
    ) -> tuple[float, float, float]:
        """Estimate head yaw/pitch/roll from face-mesh landmarks.

        Uses simple 2D heuristics rather than full solvePnP to avoid
        maintaining a 3D face model.  Good enough for directional cues.
        """
        # Key landmarks
        nose = face_lm[1]
        left_eye = face_lm[33]
        right_eye = face_lm[263]
        mouth_left = face_lm[61]
        mouth_right = face_lm[291]

        # Yaw: nose x relative to eye-midpoint x
        eye_mid_x = (left_eye.x + right_eye.x) / 2
        # Normalize by face width (eye distance) for scale invariance
        face_width = abs(right_eye.x - left_eye.x) or 0.01
        yaw = (nose.x - eye_mid_x) / face_width * 90.0
        yaw = max(-90.0, min(90.0, yaw))

        # Pitch: nose y relative to eye-midpoint y (nose lower = looking down)
        eye_mid_y = (left_eye.y + right_eye.y) / 2
        face_height = abs((mouth_left.y + mouth_right.y) / 2 - eye_mid_y) or 0.01
        pitch = (nose.y - eye_mid_y) / face_height * 60.0
        pitch = max(-60.0, min(60.0, pitch))

        # Roll: eye line angle
        dx = right_eye.x - left_eye.x
        dy = right_eye.y - left_eye.y
        roll = np.degrees(np.arctan2(dy, dx))
        roll = max(-45.0, min(45.0, float(roll)))

        return float(yaw), float(pitch), float(roll)

    @staticmethod
    def _detect_gestures(
        left_hand: Sequence[PoseLandmark | None],
        right_hand: Sequence[PoseLandmark | None],
        pose_landmarks: Sequence[PoseLandmark | None],
    ) -> list[str]:
        """Detect simple gestures from hand landmarks relative to pose."""
        gestures: list[str] = []

        # Raised hand: wrist above shoulder (smaller y = higher in image)
        for hand, shoulder_idx in (
            (left_hand, LEFT_SHOULDER),
            (right_hand, RIGHT_SHOULDER),
        ):
            if hand is None or len(hand) <= 15:
                continue
            wrist = hand[15] if hand == left_hand else hand[15]  # wrist index in MediaPipe Hands
            # MediaPipe Hands landmark 0 = wrist
            wrist = hand[0]
            shoulder = pose_landmarks[shoulder_idx]
            if wrist is None or shoulder is None:
                continue
            if wrist.visibility < 0.3 or shoulder.visibility < 0.3:
                continue
            if wrist.y < shoulder.y - 0.05:  # hand clearly above shoulder
                gestures.append("raised_hand")

        return gestures

    @staticmethod
    def _bbox_from_landmarks(
        lm: Sequence[PoseLandmark | None], width: int, height: int
    ) -> tuple[int, int, int, int] | None:
        pts = [(p.x * width, p.y * height) for p in lm if p is not None and p.visibility > 0.3]
        if not pts:
            return None
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return (int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys)))
