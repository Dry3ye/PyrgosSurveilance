"""Camera file loading, credential handling, and redaction."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.services.camera_config import (
    CameraConfigError,
    describe_config,
    load_camera_config,
    redact_url,
    resolve_source,
)

EXAMPLE = """
[[cameras]]
camera_id = "crane-north"
name = "North tower crane"
enabled = true
rtsp_url = "rtsp://cam-north.site.local:554/stream1"
username_env = "CAM_NORTH_USER"
password_env = "CAM_NORTH_PASSWORD"
calibration_version = "2026-11-01"

[[cameras]]
camera_id = "gate-east"
name = "East gate"
enabled = false
rtsp_url = "rtsp://cam-gate.site.local/live"
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "cameras.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_example_loads_and_resolves_credentials(tmp_path: Path) -> None:
    configs = load_camera_config(_write(tmp_path, EXAMPLE))
    assert [c.camera_id for c in configs] == ["crane-north", "gate-east"]
    source = resolve_source(
        configs[0],
        {"CAM_NORTH_USER": "op@site", "CAM_NORTH_PASSWORD": "p@ss/word"},
    )
    assert source.stream_url == "rtsp://op%40site:p%40ss%2Fword@cam-north.site.local:554/stream1"
    assert source.calibration_version == "2026-11-01"


def test_resolved_source_hides_url_in_repr_and_dict(tmp_path: Path) -> None:
    configs = load_camera_config(_write(tmp_path, EXAMPLE))
    source = resolve_source(
        configs[0], {"CAM_NORTH_USER": "u", "CAM_NORTH_PASSWORD": "hunter2-secret"}
    )
    text = repr(source)
    assert "hunter2-secret" not in text
    assert "cam-north" not in text
    assert "hunter2-secret" not in str(source)


def test_missing_credential_fails_fast_and_names_only_the_variable(tmp_path: Path) -> None:
    configs = load_camera_config(_write(tmp_path, EXAMPLE))
    with pytest.raises(CameraConfigError) as info:
        resolve_source(configs[0], {"CAM_NORTH_USER": "u"})
    message = str(info.value)
    assert "CAM_NORTH_PASSWORD" in message  # the unset variable is named
    assert "CAM_NORTH_USER" not in message  # the set one is not listed


def test_url_with_embedded_credentials_is_rejected_without_echoing_it(tmp_path: Path) -> None:
    bad = EXAMPLE.replace(
        'rtsp_url = "rtsp://cam-gate.site.local/live"',
        'rtsp_url = "rtsp://admin:TopSecret99@cam-gate.site.local/live"',
    )
    with pytest.raises(CameraConfigError) as info:
        load_camera_config(_write(tmp_path, bad))
    assert "TopSecret99" not in str(info.value)
    assert "credentials" in str(info.value)


def test_non_rtsp_scheme_is_rejected(tmp_path: Path) -> None:
    bad = EXAMPLE.replace("rtsp://cam-gate", "http://cam-gate")
    with pytest.raises(CameraConfigError):
        load_camera_config(_write(tmp_path, bad))


def test_username_without_password_is_rejected(tmp_path: Path) -> None:
    bad = EXAMPLE.replace('password_env = "CAM_NORTH_PASSWORD"\n', "")
    with pytest.raises(CameraConfigError, match="given together"):
        load_camera_config(_write(tmp_path, bad))


def test_duplicate_camera_id_is_rejected(tmp_path: Path) -> None:
    bad = EXAMPLE.replace('camera_id = "gate-east"', 'camera_id = "crane-north"')
    with pytest.raises(CameraConfigError, match="duplicate"):
        load_camera_config(_write(tmp_path, bad))


def test_bad_camera_id_is_rejected(tmp_path: Path) -> None:
    bad = EXAMPLE.replace('camera_id = "gate-east"', 'camera_id = "gate east!"')
    with pytest.raises(CameraConfigError):
        load_camera_config(_write(tmp_path, bad))


def test_missing_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(CameraConfigError):
        load_camera_config(tmp_path / "absent.toml")


def test_describe_and_redact_never_show_host_or_credentials(tmp_path: Path) -> None:
    configs = load_camera_config(_write(tmp_path, EXAMPLE))
    text = str(describe_config(configs))
    assert "cam-north" not in text and "rtsp://" not in text
    assert redact_url("rtsp://u:pw@host:554/path") == "rtsp://***/path"
    assert "pw" not in redact_url("rtsp://u:pw@host/x")
