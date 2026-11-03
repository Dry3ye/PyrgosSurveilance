"""Webcam transport tests with deterministic multi-person detections."""

import base64

import cv2
import numpy as np
import pytest
from app.api import webcam
from app.config import settings
from app.models.detector import Detection
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect


class FakeDetector:
    def detect(self, frame):
        return [
            Detection("person", 0.95, 10, 20, 100, 220),
            Detection("person", 0.87, 200, 30, 300, 240),
        ]


def image_frame():
    _, image = cv2.imencode(".jpg", np.zeros((480, 640, 3), dtype=np.uint8))
    return base64.b64encode(image).decode()


def test_webcam_page(client: TestClient):
    response = client.get("/webcam")
    assert response.status_code == 200
    assert "/ws/people" in response.text
    assert "getUserMedia" in response.text


def test_multiple_people_and_no_ppe_alerts(client: TestClient, monkeypatch):
    monkeypatch.setattr(webcam, "create_person_detector", FakeDetector)
    with client.websocket_connect("/ws/people") as socket:
        for _ in range(2):
            socket.send_json({"frame": image_frame()})
            result = socket.receive_json()
            assert result["person_count"] == 2
            assert result["detections"][1]["bbox"] == [200, 30, 300, 240]
            assert result["width"] == 640
            assert "ppe_violations" not in result
    assert client.get("/alerts").json() == []


@pytest.mark.parametrize("message", [[], {}, {"frame": "!bad-base64!"}, {"frame": "YWJj"}])
def test_invalid_frame_can_be_followed_by_valid_frame(client, monkeypatch, message):
    monkeypatch.setattr(webcam, "create_person_detector", FakeDetector)
    with client.websocket_connect("/ws/people") as socket:
        socket.send_json(message)
        assert "error" in socket.receive_json()
        socket.send_json({"frame": image_frame()})
        assert socket.receive_json()["person_count"] == 2


def test_production_websocket_requires_key(client, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "api_key", "test-key")
    with client.websocket_connect("/ws/people") as socket:
        socket.send_json({"frame": image_frame()})
        with pytest.raises(WebSocketDisconnect) as exc:
            socket.receive_json()
        assert exc.value.code == 1008


def test_production_websocket_valid_key(client, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "api_key", "test-key")
    monkeypatch.setattr(webcam, "create_person_detector", FakeDetector)
    with client.websocket_connect("/ws/people") as socket:
        socket.send_json({"frame": image_frame(), "api_key": "test-key"})
        assert socket.receive_json()["person_count"] == 2


def test_detector_failure_is_reported(client, monkeypatch):
    class BrokenDetector:
        def detect(self, frame):
            raise RuntimeError("Missing weights")  # noqa: TRY003 — test failure

    monkeypatch.setattr(webcam, "create_person_detector", BrokenDetector)
    with client.websocket_connect("/ws/people") as socket:
        socket.send_json({"frame": image_frame()})
        assert "Detector unavailable" in socket.receive_json()["error"]
