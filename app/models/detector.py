"""Person and PPE detection backbone.

ObsidianSurveilance plugs into any object-detection backend.  This module
provides:

* :class:`BaseDetector` - the abstract detection interface
* :class:`OpenCVPersonDetector` - a built-in, dependency-free person detector
  using OpenCV's HOG descriptor (no model download required)
* :class:`PPERuleEngine` - layers PPE / safety-rule logic on top of person
  detections.  In ``demo_mode`` it synthesises plausible PPE observations so the
  whole pipeline can be demonstrated without a trained PPE model or a camera.

A production deployment should replace ``PPERuleEngine`` with a real PPE
detection model (e.g. YOLOv8 trained on hard-hat / safety-vest classes).
"""

from __future__ import annotations

import random
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import cv2
import numpy as np


@dataclass
class Detection:
    """A single detected object."""

    label: str
    confidence: float
    x1: int
    y1: int
    x2: int
    y2: int

    @property
    def center(self) -> tuple[int, int]:
        return ((self.x1 + self.x2) // 2, (self.y1 + self.y2) // 2)

    @property
    def bbox(self) -> tuple[int, int, int, int]:
        return (self.x1, self.y1, self.x2, self.y2)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "label": self.label,
            "confidence": round(float(self.confidence), 3),
            "bbox": self.bbox,
            "center": self.center,
        }


class BaseDetector(ABC):
    """Abstract detector interface (strategy pattern).

    Concrete detectors (e.g. :class:`OpenCVPersonDetector`, or a future
    YOLO-based implementation) implement :meth:`detect`.  The
    :class:`PPERuleEngine` depends on this interface rather than a concrete
    class, so the detection backend can be swapped without changing the PPE
    reasoning layer.

    To plug in a new detector, subclass ``BaseDetector`` and implement
    :meth:`detect`.
    """

    @abstractmethod
    def detect(self, frame: np.ndarray[Any, Any]) -> List[Detection]:
        """Run detection on a single BGR frame.

        Args:
            frame: BGR image array.

        Returns:
            A list of :class:`Detection` objects.
        """


class OpenCVPersonDetector(BaseDetector):
    """Person detector built on OpenCV's HOG + SVM people detector.

    Requires no external model file and works on CPU, which makes it ideal for
    site edge devices and for demonstrating the service end-to-end.
    """

    def __init__(self, confidence_threshold: float = 0.5) -> None:
        self.confidence_threshold = confidence_threshold
        self._hog = cv2.HOGDescriptor()
        self._hog.setSVMDetector(
            cv2.HOGDescriptor_getDefaultPeopleDetector()  # type: ignore[attr-defined]
        )

    def detect(self, frame: np.ndarray[Any, Any]) -> List[Detection]:
        if frame is None or frame.size == 0:
            return []

        # Work on a scaled copy so large site-camera frames stay fast.
        scale = 1.0
        max_dim = 960
        h, w = frame.shape[:2]
        if max(h, w) > max_dim:
            scale = max_dim / float(max(h, w))
            frame = cv2.resize(frame, (int(w * scale), int(h * scale)))

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        boxes, weights = self._hog.detectMultiScale(
            gray,
            winStride=(8, 8),
            padding=(16, 16),
            scale=1.05,
        )

        detections: List[Detection] = []
        for (x, y, bw, bh), weight in zip(boxes, weights, strict=False):
            conf = float(weight)
            if conf < self.confidence_threshold:
                continue
            # Scale coordinates back to the original frame resolution.
            x1 = int(x / scale)
            y1 = int(y / scale)
            x2 = int((x + bw) / scale)
            y2 = int((y + bh) / scale)
            detections.append(Detection("person", conf, x1, y1, x2, y2))
        return detections


class PPERuleEngine:
    """Layers PPE and safety-rule logic on top of raw detections.

    Uses the strategy pattern: the underlying :class:`BaseDetector` is
    injected via the constructor, so the detection backend can be swapped
    (e.g. from OpenCV HOG to a YOLO model) without changing PPE reasoning.

    Parameters
    ----------
    detector:
        Underlying object detector (must surface ``person`` detections).
    demo_mode:
        When True, synthesises PPE observations around detected persons so the
        service can be demonstrated without a trained PPE model.  When False,
        only detector output is returned and callers must wire a real PPE model.
    seed:
        Optional RNG seed for deterministic demo output.
    """

    def __init__(
        self,
        detector: BaseDetector,
        demo_mode: bool = True,
        seed: Optional[int] = None,
    ) -> None:
        self.detector = detector
        self.demo_mode = demo_mode
        self._rng = random.Random(seed)  # noqa: S311 — demo-mode RNG, not used for cryptography  # nosec

    def detect(self, frame: np.ndarray[Any, Any]) -> List[Detection]:
        """Run detection on a single BGR frame.

        Delegates to the underlying detector, then (in demo mode) augments
        the result with synthesised PPE observations via
        :meth:`_synthesize_demo_ppe`.

        Args:
            frame: BGR image array.

        Returns:
            A list of detections.  In demo mode, includes synthesised PPE
            items in addition to raw person detections.
        """
        persons = self.detector.detect(frame)
        detections: List[Detection] = list(persons)

        if self.demo_mode:
            detections.extend(self._synthesize_demo_ppe(persons))

        return detections

    def _synthesize_demo_ppe(self, persons: List[Detection]) -> List[Detection]:
        """Synthesise plausible PPE observations around detected persons.

        This is a demo-only helper.  The data is randomly generated and must
        never be interpreted as real safety observations.  In production,
        replace this with inference from a trained PPE detection model.

        Synthesis probabilities and geometry
        ------------------------------------
        * Hard hat:   75% chance, centred on the head (above the person box).
        * Safety vest: 70% chance, centred on the torso (middle of the box).
        * Safety boot: 65% chance, centred on the feet (bottom of the box).
        * Confidence scores are randomly drawn from Uniform(0.60, 0.98).

        Bounding box geometry (relative to person box of width ``pw``,
        height ``ph``, centre ``(cx, cy)``):
        * Hard hat:   width 0.70*pw, height 0.20*ph, at y = py1 - 0.12*ph
        * Safety vest: width 0.80*pw, height 0.50*ph, at y = cy - 0.15*ph
        * Safety boot: width 0.40*pw, height 0.12*ph, at y = py2 - 0.12*ph

        Args:
            persons: List of person detections to augment with PPE.

        Returns:
            A list of synthesised PPE detections (never persons).
        """
        synthesised: List[Detection] = []

        for person in persons:
            px1, py1, px2, py2 = person.bbox
            pw = max(px2 - px1, 1)
            ph = max(py2 - py1, 1)
            cx, cy = person.center

            # Hard hat sits on top of the head (75% probability).
            if self._rng.random() < 0.75:
                synthesised.append(
                    Detection(
                        "hard_hat",
                        round(self._rng.uniform(0.6, 0.98), 3),
                        cx - int(pw * 0.35),
                        py1 - int(ph * 0.12),
                        cx + int(pw * 0.35),
                        py1 + int(ph * 0.08),
                    )
                )

            # Safety vest covers the torso (70% probability).
            if self._rng.random() < 0.7:
                synthesised.append(
                    Detection(
                        "safety_vest",
                        round(self._rng.uniform(0.6, 0.98), 3),
                        cx - int(pw * 0.4),
                        cy - int(ph * 0.15),
                        cx + int(pw * 0.4),
                        cy + int(ph * 0.35),
                    )
                )

            # Safety boots at the feet (65% probability).
            if self._rng.random() < 0.65:
                synthesised.append(
                    Detection(
                        "safety_boot",
                        round(self._rng.uniform(0.6, 0.98), 3),
                        cx - int(pw * 0.2),
                        py2 - int(ph * 0.12),
                        cx + int(pw * 0.2),
                        py2,
                    )
                )

        return synthesised
