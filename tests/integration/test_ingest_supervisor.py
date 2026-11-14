"""Supervisor wiring, config-driven startup, and the health endpoint contract."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
from app.config import settings
from app.ingest.reader import ReaderError
from app.ingest.supervisor import IngestSupervisor
from app.services.camera_config import CameraConfigError, load_camera_config
from fastapi.testclient import TestClient

from tests.integration.test_ingest_threads import FakeFeed, NoPeopleDetector, wait_until

TOML = """
[[cameras]]
camera_id = "crane-north"
name = "North tower crane"
rtsp_url = "rtsp://cam-north.site.local:554/stream1"
username_env = "CAM_NORTH_USER"
password_env = "CAM_NORTH_PASSWORD"

[[cameras]]
camera_id = "gate-east"
name = "East gate"
enabled = false
rtsp_url = "rtsp://cam-gate.site.local/live"
"""

ENV = {"CAM_NORTH_USER": "operator", "CAM_NORTH_PASSWORD": "Sup3r-Secret"}


def _configs(tmp_path: Path) -> list:
    path = tmp_path / "cameras.toml"
    path.write_text(TOML, encoding="utf-8")
    return load_camera_config(path)


def test_supervisor_starts_enabled_cameras_and_lists_disabled_as_stopped(tmp_path: Path) -> None:
    feed = FakeFeed()
    pool = ThreadPoolExecutor(max_workers=2)
    supervisor = IngestSupervisor(
        _configs(tmp_path),
        detector=NoPeopleDetector(),  # type: ignore[arg-type]
        settings=settings,
        environ=ENV,
        reader_factory=lambda source: feed.reader_factory(source),
        executor=pool,
    )
    supervisor.start()
    try:
        assert supervisor.camera_ids == ["crane-north"]
        assert wait_until(lambda: supervisor.worker("crane-north").frames_processed >= 3)  # type: ignore[union-attr]
        health = supervisor.health()
    finally:
        report = supervisor.stop(3.0)
    assert report["clean"] is True
    by_id = {c["camera_id"]: c for c in health["cameras"]}
    assert by_id["gate-east"]["state"] == "stopped"
    assert by_id["gate-east"]["reason_code"] == "disabled"
    assert by_id["crane-north"]["state"] == "online"
    text = json.dumps(health)
    assert "Sup3r-Secret" not in text
    assert "rtsp://" not in text
    assert "cam-north" not in text


def test_missing_credentials_fail_startup_without_leaking(tmp_path: Path) -> None:
    with pytest.raises(CameraConfigError) as info:
        IngestSupervisor(
            _configs(tmp_path),
            detector=NoPeopleDetector(),  # type: ignore[arg-type]
            settings=settings,
            environ={"CAM_NORTH_USER": "operator"},
        )
    assert "CAM_NORTH_PASSWORD" in str(info.value)
    assert "operator" not in str(info.value)


def test_stop_is_idempotent_and_reports_budget(tmp_path: Path) -> None:
    supervisor = IngestSupervisor(
        _configs(tmp_path),
        detector=NoPeopleDetector(),  # type: ignore[arg-type]
        settings=settings,
        environ=ENV,
        reader_factory=lambda source: _NeverOpens(),
    )
    supervisor.start()
    started = time.monotonic()
    first = supervisor.stop(2.0)
    assert time.monotonic() - started < 2.5
    assert first["clean"] is True
    assert supervisor.stop(2.0)["clean"] is True


class _NeverOpens:
    def open(self) -> None:
        raise ReaderError("connect_failed")

    def read(self) -> np.ndarray[object, object]:  # pragma: no cover - never reached
        raise ReaderError("read_failed")

    def close(self) -> None:
        return None


def test_ingest_health_is_empty_without_a_camera_file(client: TestClient) -> None:
    response = client.get("/ingest/health")
    assert response.status_code == 200
    assert response.json()["cameras"] == []


def test_ingest_health_requires_api_key_in_production(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "demo_mode", False)
    monkeypatch.setattr(settings, "api_key", "test-key-123456")
    assert client.get("/ingest/health").status_code == 401
    ok = client.get("/ingest/health", headers={"x-api-key": "test-key-123456"})
    assert ok.status_code == 200


def test_cameras_api_never_returns_a_stream_url(client: TestClient) -> None:
    body = {
        "name": "Gate",
        "source": "rtsp://admin:Api-Secret-9@10.1.2.3/stream",
        "enabled": True,
    }
    created = client.post("/cameras", json=body)
    assert created.status_code == 201
    text = created.text + client.get("/cameras").text
    assert "Api-Secret-9" not in text
    assert "10.1.2.3" not in text
    assert "rtsp://" not in text
    assert created.json()["source_kind"] == "rtsp"
    assert "source" not in created.json()
