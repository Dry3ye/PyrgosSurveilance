"""YOLO adapter contract tests without downloading weights."""

from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from app.models.yolo import YOLOPersonDetector


def tensor(values):
    return SimpleNamespace(cpu=lambda: SimpleNamespace(tolist=lambda: values))


def test_yolo_maps_boxes_and_filters_non_people():
    boxes = SimpleNamespace(
        xyxy=tensor([[10.5, 20, 100, 220], [200, 30, 300, 240], [1, 2, 3, 4]]),
        conf=tensor([0.95, 0.87, 0.8]),
        cls=tensor([0, 0, 2]),
    )
    model = Mock()
    model.predict.return_value = [SimpleNamespace(boxes=boxes)]
    detector = YOLOPersonDetector()
    detector._model = model
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    detections = detector.detect(frame)
    assert len(detections) == 2
    assert detections[0].bbox == (10, 20, 100, 220)
    assert detections[1].label == "person"
    assert model.predict.call_args.kwargs["classes"] == [0]
    assert model.predict.call_args.kwargs["device"] == "cpu"


def test_yolo_empty_frame_does_not_load_model():
    detector = YOLOPersonDetector()
    assert detector.detect(np.empty((0, 0, 3), dtype=np.uint8)) == []
    assert detector._model is None
