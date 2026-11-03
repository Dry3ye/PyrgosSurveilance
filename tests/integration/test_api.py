"""Integration tests for the ObsidianSurveilance REST API."""

from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def person_image_bytes() -> bytes:
    """Return a small JPEG with a person-like dark rectangle on white background."""
    import cv2

    # White background.
    img = np.full((400, 400, 3), 255, dtype=np.uint8)
    # Draw a person-like vertical dark blob in the center.
    img[100:350, 180:220] = (50, 50, 50)
    _, encoded = cv2.imencode(".jpg", img)
    return encoded.tobytes()


class TestHealth:
    def test_health_returns_ok(self, client: TestClient) -> None:
        response = client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"
        assert data["service"] == "ObsidianSurveilance"


class TestRoot:
    def test_root_returns_service_info(self, client: TestClient) -> None:
        response = client.get("/")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"
        assert "demo_mode" in data


class TestCameras:
    def test_list_cameras_empty(self, client: TestClient) -> None:
        response = client.get("/cameras")
        assert response.status_code == 200
        assert response.json() == []

    def test_add_camera(self, client: TestClient) -> None:
        response = client.post(
            "/cameras",
            json={
                "name": "North crane",
                "source": "rtsp://cam01/stream",
                "enabled": True,
            },
        )
        assert response.status_code == 201
        data = response.json()
        assert data["camera_id"] == "cam_1"
        assert data["name"] == "North crane"

    def test_add_camera_then_list(self, client: TestClient) -> None:
        client.post(
            "/cameras",
            json={
                "name": "North crane",
                "source": "rtsp://cam01/stream",
                "enabled": True,
            },
        )
        response = client.get("/cameras")
        assert response.status_code == 200
        assert len(response.json()) == 1


class TestZones:
    def test_list_zones_empty(self, client: TestClient) -> None:
        response = client.get("/zones")
        assert response.status_code == 200
        assert response.json() == []

    def test_add_zone(self, client: TestClient) -> None:
        response = client.post(
            "/zones",
            json={
                "zone_id": "zone-excav-1",
                "name": "Open excavation",
                "polygon": [[100, 100], [400, 100], [400, 400], [100, 400]],
                "severity": "high",
                "active": True,
            },
        )
        assert response.status_code == 201
        data = response.json()
        assert data["zone_id"] == "zone-excav-1"
        assert data["name"] == "Open excavation"

    def test_add_zone_negative_coordinates_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/zones",
            json={
                "zone_id": "bad",
                "name": "bad",
                "polygon": [[-1, 0], [10, 0], [10, 10]],
                "severity": "high",
            },
        )
        assert response.status_code == 422

    def test_add_zone_too_few_points_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/zones",
            json={
                "zone_id": "bad",
                "name": "bad",
                "polygon": [[0, 0], [10, 10]],
                "severity": "high",
            },
        )
        assert response.status_code == 422

    def test_add_zone_then_list(self, client: TestClient) -> None:
        client.post(
            "/zones",
            json={
                "zone_id": "zone-1",
                "name": "Test zone",
                "polygon": [[0, 0], [100, 0], [100, 100], [0, 100]],
                "severity": "high",
            },
        )
        response = client.get("/zones")
        assert response.status_code == 200
        zones = response.json()
        assert len(zones) == 1
        assert zones[0]["zone_id"] == "zone-1"

    def test_delete_zone(self, client: TestClient) -> None:
        client.post(
            "/zones",
            json={
                "zone_id": "zone-1",
                "name": "Test zone",
                "polygon": [[0, 0], [100, 0], [100, 100], [0, 100]],
                "severity": "high",
            },
        )
        response = client.delete("/zones/zone-1")
        assert response.status_code == 200
        assert response.json()["zone_id"] == "zone-1"

    def test_delete_missing_zone_404(self, client: TestClient) -> None:
        response = client.delete("/zones/nonexistent")
        assert response.status_code == 404


class TestProcessFrame:
    def test_process_blank_frame(self, client: TestClient) -> None:
        img = np.zeros((480, 640, 3), dtype=np.uint8)
        encoded = cv2_encode_jpg(img)

        response = client.post(
            "/process",
            files={"file": ("test.jpg", encoded, "image/jpeg")},
        )
        assert response.status_code == 200
        data = response.json()
        assert "frame_id" in data
        assert "detections" in data
        assert "ppe_violations" in data
        assert "zone_violations" in data
        assert "processing_ms" in data
        assert isinstance(data["processing_ms"], float)

    def test_process_invalid_image_400(self, client: TestClient) -> None:
        response = client.post(
            "/process",
            files={"file": ("test.jpg", b"not an image", "image/jpeg")},
        )
        assert response.status_code == 400

    def test_process_accumulates_alerts(
        self, client: TestClient, person_image_bytes: bytes
    ) -> None:
        # Process a blank frame first (no violations expected).
        img = np.zeros((480, 640, 3), dtype=np.uint8)
        encoded = cv2_encode_jpg(img)
        client.post("/process", files={"file": ("test.jpg", encoded, "image/jpeg")})

        # Now process a person-like image.
        client.post(
            "/process",
            files={"file": ("person.jpg", person_image_bytes, "image/jpeg")},
        )

        response = client.get("/alerts")
        assert response.status_code == 200
        assert isinstance(response.json(), list)


def cv2_encode_jpg(img: np.ndarray) -> bytes:
    """Encode a numpy image as JPEG bytes."""
    import cv2

    _, buf = cv2.imencode(".jpg", img)
    return buf.tobytes()
