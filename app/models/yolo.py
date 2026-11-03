"""Optional Ultralytics YOLO person detector with lazy model loading.

This module provides a YOLO-based person detector that can be swapped in
for the default OpenCV HOG detector.  It requires the ``ultralytics``
package and a model weight file (e.g. ``yolo26n.pt``).

The model is loaded lazily on first detection so the service starts
quickly even when the model file is not yet present.
"""

from __future__ import annotations

import importlib
import os
from threading import Lock
from typing import Any

import numpy as np

from app.models.detector import BaseDetector, Detection

# Recommended model weights.  Not bundled in the repository; download
# manually from the Ultralytics release page if you want to use the YOLO
# backend:
#   https://github.com/ultralytics/assets/releases
YOLO_MODEL_URL = "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo26n.pt"


class YOLOPersonDetector(BaseDetector):
    """Detect COCO persons using Ultralytics YOLO; serialize predictor access.

    The underlying YOLO predictor is mutable and not thread-safe, so all
    inference is guarded by a lock.  The model is loaded lazily on the
    first call to :meth:`detect`.

    Parameters
    ----------
    model_path:
        Path to a ``.pt`` model weight file.  Defaults to ``yolo26n.pt``
        in the working directory.
    confidence_threshold:
        Minimum confidence for a detection to be returned.
    device:
        Inference device (``cpu``, ``cuda``, ``mps``, or a GPU index).
    image_size:
        Inference image size (128-1920).
    """

    def __init__(
        self,
        model_path: str = "yolo26n.pt",
        confidence_threshold: float = 0.5,
        device: str = "cpu",
        image_size: int = 640,
    ) -> None:
        self.model_path = model_path
        self.confidence_threshold = confidence_threshold
        self.device = device
        self.image_size = image_size
        self._model: Any = None
        self._lock = Lock()

    def _ensure_loaded(self) -> None:
        """Lazy-load the YOLO model on first use."""
        if self._model is not None:
            return
        try:
            yolo_class = importlib.import_module("ultralytics").YOLO
        except ImportError as exc:
            raise RuntimeError(  # noqa: TRY003 — actionable dependency error
                "YOLO dependencies are missing. Install requirements.txt "
                "(which includes ultralytics) or set DETECTOR_BACKEND=hog."
            ) from exc
        if not os.path.exists(self.model_path):
            raise RuntimeError(  # noqa: TRY003 — actionable model error
                f"YOLO model file not found: {self.model_path}. "
                f"Download it from {YOLO_MODEL_URL} or set "
                "DETECTOR_BACKEND=hog."
            )
        self._model = yolo_class(self.model_path)

    def detect(self, frame: np.ndarray[Any, Any]) -> list[Detection]:
        """Run person detection on a single BGR frame.

        Returns only COCO class 0 (person) detections.  No PPE items are
        synthesized — PPE reasoning is handled separately by the pipeline.
        """
        if frame is None or frame.size == 0:
            return []

        with self._lock:
            self._ensure_loaded()
            results = self._model.predict(
                source=frame,
                classes=[0],
                conf=self.confidence_threshold,
                imgsz=self.image_size,
                device=self.device,
                verbose=False,
            )
            detections: list[Detection] = []
            for result in results:
                if result.boxes is None:
                    continue
                for box, confidence, class_id in zip(
                    result.boxes.xyxy.cpu().tolist(),
                    result.boxes.conf.cpu().tolist(),
                    result.boxes.cls.cpu().tolist(),
                    strict=True,
                ):
                    if int(class_id) != 0:
                        continue
                    x1, y1, x2, y2 = (int(v) for v in box)
                    detections.append(Detection("person", float(confidence), x1, y1, x2, y2))
            return detections


def create_person_detector() -> BaseDetector:
    """Select a detection backend based on settings.

    Falls back to OpenCV HOG when YOLO is not configured or its
    dependencies/model are unavailable.
    """
    from app.config import settings
    from app.models.detector import OpenCVPersonDetector

    if settings.detector_backend == "yolo":
        return YOLOPersonDetector(
            settings.yolo_model,
            settings.detection_confidence,
            settings.yolo_device,
            settings.yolo_image_size,
        )
    return OpenCVPersonDetector(settings.detection_confidence)
