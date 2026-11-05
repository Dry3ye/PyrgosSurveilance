"""Optional Ultralytics person detector with lazy model loading."""

from __future__ import annotations

import importlib
from importlib.metadata import version
from pathlib import Path
from threading import Lock
from typing import Any

import numpy as np

from app.models.detector import BaseDetector, Detection


class YOLOPersonDetector(BaseDetector):
    """Detect COCO persons; serialize access to the mutable predictor."""

    def __init__(
        self,
        model_path: str = "yolo26n.pt",
        confidence_threshold: float = 0.25,
        device: str = "cpu",
        image_size: int = 640,
    ) -> None:
        self.model_path = model_path
        self.confidence_threshold = confidence_threshold
        self.device = device
        self.image_size = image_size
        self._model: Any = None
        self._lock = Lock()

    def detect(self, frame: np.ndarray[Any, Any]) -> list[Detection]:
        if frame is None or frame.size == 0:
            return []
        with self._lock:
            if self._model is None:
                try:
                    yolo_class = importlib.import_module("ultralytics").YOLO
                except ImportError as exc:
                    raise RuntimeError(  # noqa: TRY003 — actionable dependency error
                        "YOLO dependencies are missing. Install ultralytics "
                        "(pip install -r requirements.txt) and download the YOLO model "
                        "(see YOLO_MODEL in .env.example for the download URL), "
                        "or set DETECTOR_BACKEND=hog to use the lightweight detector."
                    ) from exc
                if Path(self.model_path).name.startswith("yolo26"):
                    installed_version = version("ultralytics")
                    major, minor = (int(part) for part in installed_version.split(".")[:2])
                    if (major, minor) < (8, 4):
                        raise RuntimeError(  # noqa: TRY003 — actionable dependency error
                            "YOLO26 requires Ultralytics 8.4 or newer. "
                            "Run: pip install -r requirements.txt"
                        )
                self._model = yolo_class(self.model_path)
            results = self._model.predict(
                source=frame,
                classes=[0],
                conf=self.confidence_threshold,
                imgsz=self.image_size,
                device=self.device,
                verbose=False,
            )
            detections = []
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
    """Select a backend explicitly; do not silently downgrade failed YOLO loads."""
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
