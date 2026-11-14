"""Camera-to-source configuration for live RTSP ingestion (Phase 2B).

The TOML file names the cameras and their stream URLs.  It never contains
credentials.  Usernames and passwords are read from environment variables named
in the file, so secrets stay in deployment configuration.

    [[cameras]]
    camera_id = "cam_north"
    name = "North gate"
    rtsp_url = "rtsp://cam-north.site.local:554/stream1"
    username_env = "PYRGOS_CAM_NORTH_USER"
    password_env = "PYRGOS_CAM_NORTH_PASSWORD"
    calibration_version = "2026-11-01"

Secrets and stream URLs must not reach browser payloads, logs, or health
responses.  ``ResolvedSource`` keeps the authenticated URL in a field excluded
from ``repr``.  Errors name environment variables, never their values.
"""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from sqlalchemy.orm import Session

from app.models.db import Camera

CAMERA_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
ENV_NAME_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]{0,127}$")
CONFIGURED_SOURCE_LABEL = "rtsp (configured)"


class CameraConfigError(ValueError):
    """Raised for invalid camera configuration.  Messages never include secrets."""


class CameraSourceConfig(BaseModel):
    """One camera entry as written in the configuration file."""

    camera_id: str
    name: str = Field(min_length=1, max_length=200)
    enabled: bool = True
    rtsp_url: str = Field(min_length=8, max_length=500)
    username_env: str | None = None
    password_env: str | None = None
    calibration_version: str | None = Field(default=None, min_length=1, max_length=64)
    open_timeout_seconds: float | None = Field(default=None, gt=0, le=60)
    read_timeout_seconds: float | None = Field(default=None, gt=0, le=60)

    @field_validator("camera_id")
    @classmethod
    def _camera_id(cls, value: str) -> str:
        if not CAMERA_ID_PATTERN.match(value):
            raise ValueError("camera_id must be 1-64 letters, digits, '_' or '-'")  # noqa: TRY003
        return value

    @field_validator("rtsp_url")
    @classmethod
    def _rtsp_url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme != "rtsp" or not parts.hostname:
            raise ValueError("rtsp_url must be rtsp://host[:port]/path")  # noqa: TRY003
        if parts.username is not None or parts.password is not None:
            # Keep credentials out of the file.  Use username_env and password_env.
            raise ValueError(  # noqa: TRY003
                "rtsp_url must not contain credentials; use username_env and password_env"
            )
        return value

    @field_validator("username_env", "password_env")
    @classmethod
    def _env_name(cls, value: str | None) -> str | None:
        if value is not None and not ENV_NAME_PATTERN.match(value):
            raise ValueError("credential variable names must be upper-case identifiers")  # noqa: TRY003
        return value

    @model_validator(mode="after")
    def _credentials_paired(self) -> CameraSourceConfig:
        if (self.username_env is None) != (self.password_env is None):
            raise ValueError("username_env and password_env must be given together")  # noqa: TRY003
        return self


@dataclass(frozen=True)
class ResolvedSource:
    """A camera source with credentials applied.  Never serialise this object."""

    camera_id: str
    name: str
    enabled: bool
    calibration_version: str | None
    open_timeout_seconds: float | None
    read_timeout_seconds: float | None
    _url: str = field(repr=False)

    @property
    def stream_url(self) -> str:
        """The authenticated stream URL.  Pass it to the reader only."""
        return self._url


def load_camera_config(path: Path) -> list[CameraSourceConfig]:
    """Parse and validate the camera file.  Raises CameraConfigError."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise CameraConfigError(f"cannot read camera config {path}: {exc}") from exc  # noqa: TRY003
    entries = data.get("cameras", [])
    if not isinstance(entries, list):
        raise CameraConfigError("camera config must use [[cameras]] tables")  # noqa: TRY003
    configs: list[CameraSourceConfig] = []
    seen: set[str] = set()
    for index, raw in enumerate(entries):
        try:
            config = CameraSourceConfig.model_validate(raw)
        except ValidationError as exc:
            # Report field names and messages only.  str(exc) would echo input values,
            # which can include a URL with credentials.
            details = "; ".join(
                f"{'.'.join(str(p) for p in err['loc']) or 'entry'}: {err['msg']}"
                for err in exc.errors()
            )
            raise CameraConfigError(f"cameras[{index}]: {details}") from None  # noqa: TRY003
        if config.camera_id in seen:
            raise CameraConfigError(f"duplicate camera_id {config.camera_id!r}")  # noqa: TRY003
        seen.add(config.camera_id)
        configs.append(config)
    return configs


def resolve_source(
    config: CameraSourceConfig,
    environ: Mapping[str, str] | None = None,
) -> ResolvedSource:
    """Apply credentials from the environment.  Fails fast if a variable is missing."""
    env = os.environ if environ is None else environ
    url = config.rtsp_url
    if config.username_env is not None and config.password_env is not None:
        user = env.get(config.username_env, "")
        password = env.get(config.password_env, "")
        if not user or not password:
            missing = [n for n in (config.username_env, config.password_env) if not env.get(n)]
            raise CameraConfigError(  # noqa: TRY003
                f"camera {config.camera_id}: environment variable(s) not set: {', '.join(missing)}"
            )
        parts = urlsplit(url)
        netloc = f"{quote(user, safe='')}:{quote(password, safe='')}@{parts.netloc}"
        url = urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    return ResolvedSource(
        camera_id=config.camera_id,
        name=config.name,
        enabled=config.enabled,
        calibration_version=config.calibration_version,
        open_timeout_seconds=config.open_timeout_seconds,
        read_timeout_seconds=config.read_timeout_seconds,
        _url=url,
    )


def redact_url(url: str) -> str:
    """Return the URL with any credentials and the host removed, for diagnostics only."""
    parts = urlsplit(url)
    return f"{parts.scheme}://***{parts.path}" if parts.scheme else "***"


def sync_cameras(session: Session, configs: list[CameraSourceConfig]) -> list[Camera]:
    """Create or update the camera rows for configured sources.

    The stream URL is not stored.  ``source`` holds a fixed label.  Cameras absent
    from the file are left alone.
    """
    from app.services.database import create_camera, ensure_default_site, get_camera

    site = ensure_default_site(session)
    rows: list[Camera] = []
    for config in configs:
        camera = get_camera(session, config.camera_id)
        if camera is None:
            camera = create_camera(
                session,
                camera_id=config.camera_id,
                name=config.name,
                source=CONFIGURED_SOURCE_LABEL,
                site_id=site.id,
                enabled=config.enabled,
                calibration_version=config.calibration_version,
            )
        else:
            camera.name = config.name
            camera.source = CONFIGURED_SOURCE_LABEL
            camera.enabled = config.enabled
            camera.calibration_version = config.calibration_version
            session.flush()
        rows.append(camera)
    return rows


def describe_config(configs: list[CameraSourceConfig]) -> dict[str, Any]:
    """Return a secret-free summary for logs and tests."""
    return {
        "cameras": [
            {
                "camera_id": c.camera_id,
                "enabled": c.enabled,
                "credentials": c.username_env is not None,
            }
            for c in configs
        ]
    }
