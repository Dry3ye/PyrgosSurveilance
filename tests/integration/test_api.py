"""Integration tests for the Pyrgos REST API."""

from __future__ import annotations

import app.main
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
        assert data["service"] == "Pyrgos"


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


class TestApiKeyAuth:
    """Tests for API key authentication middleware (production mode)."""

    @pytest.fixture
    def prod_client(self, monkeypatch: pytest.MonkeyPatch) -> TestClient:
        """Create a TestClient with demo_mode=False and an API key set."""

        # Patch the module-level settings so production mode is active.
        monkeypatch.setattr(app.main.settings, "demo_mode", False)
        monkeypatch.setattr(app.main.settings, "api_key", "test-api-key-123")

        with TestClient(app.main.app) as test_client:
            yield test_client

    def test_production_without_api_key_returns_401(self, prod_client: TestClient) -> None:
        """Requests without X-API-Key header are rejected in production mode."""
        response = prod_client.get("/cameras")
        assert response.status_code == 401
        data = response.json()
        assert data["error"] == "unauthorized"

    def test_production_with_invalid_api_key_returns_401(self, prod_client: TestClient) -> None:
        """Requests with invalid X-API-Key header are rejected."""
        response = prod_client.get("/cameras", headers={"x-api-key": "wrong-key"})
        assert response.status_code == 401

    def test_production_with_valid_api_key_succeeds(self, prod_client: TestClient) -> None:
        """Requests with valid X-API-Key header are allowed."""
        response = prod_client.get("/cameras", headers={"x-api-key": "test-api-key-123"})
        assert response.status_code == 200

    def test_public_paths_accessible_without_api_key(self, prod_client: TestClient) -> None:
        """Health and docs endpoints are accessible without API key."""
        response = prod_client.get("/health")
        assert response.status_code == 200

        response = prod_client.get("/docs")
        assert response.status_code == 200

    def test_demo_mode_without_api_key_succeeds(self, client: TestClient) -> None:
        """Demo mode (default) does not require API key."""
        response = client.get("/cameras")
        assert response.status_code == 200


class TestZoneReferenceContract:
    """Reference dimensions are optional, but must be given together."""

    def _body(self, **extra: object) -> dict:
        body: dict = {
            "zone_id": "zone-ref",
            "name": "Reference zone",
            "polygon": [[80, 36], [256, 36], [256, 144], [80, 144]],
        }
        body.update(extra)
        return body

    def test_zone_with_reference_is_calibrated(self, client: TestClient) -> None:
        response = client.post("/zones", json=self._body(reference_width=640, reference_height=360))
        assert response.status_code == 201
        data = response.json()
        assert data["reference"] == {"width": 640, "height": 360}
        assert data["geometry_status"] == "calibrated"
        listed = client.get("/zones").json()[0]
        assert listed["reference"] == {"width": 640, "height": 360}

    def test_legacy_zone_is_uncalibrated(self, client: TestClient) -> None:
        data = client.post("/zones", json=self._body()).json()
        assert data["reference"] is None
        assert data["geometry_status"] == "uncalibrated"

    def test_width_without_height_rejected(self, client: TestClient) -> None:
        response = client.post("/zones", json=self._body(reference_width=640))
        assert response.status_code == 422

    def test_non_positive_reference_rejected(self, client: TestClient) -> None:
        response = client.post("/zones", json=self._body(reference_width=0, reference_height=360))
        assert response.status_code == 422

    def test_vertex_outside_reference_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/zones",
            json=self._body(
                polygon=[[80, 36], [700, 36], [256, 144]],
                reference_width=640,
                reference_height=360,
            ),
        )
        assert response.status_code == 422
        assert "outside" in response.json()["error"]
