"""Shared pytest fixtures for ObsidianSurveilance tests."""

from __future__ import annotations

from typing import Generator

import numpy as np
import pytest
from app.main import app
from fastapi.testclient import TestClient


@pytest.fixture
def blank_frame() -> np.ndarray:
    """Return a blank 480x640 BGR frame (no detectable objects)."""
    return np.zeros((480, 640, 3), dtype=np.uint8)


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    """Return a FastAPI TestClient with a fresh app state for each test."""
    with TestClient(app) as test_client:
        yield test_client
