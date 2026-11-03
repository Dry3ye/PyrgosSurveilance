"""Shared pytest fixtures for ObsidianSurveilance tests."""

from __future__ import annotations

import os
from typing import Generator

# Tests run in environments where the YOLO model cannot be downloaded
# (no GitHub asset access).  Use the lightweight HOG backend for the test
# suite; production defaults to YOLO via .env.example / app/config.py.
os.environ.setdefault("DETECTOR_BACKEND", "hog")

import numpy as np
import pytest
from app.database import get_engine
from app.main import app
from app.models.db import DbBase
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _clean_db() -> Generator[None, None, None]:
    """Drop and recreate all tables before each test for full isolation."""
    engine = get_engine()
    DbBase.metadata.drop_all(engine)
    DbBase.metadata.create_all(engine)
    # Reset module-level caches so the new engine is used.
    import app.database as _db

    _db._engine = None
    _db._session_factory = None
    yield


@pytest.fixture
def blank_frame() -> np.ndarray:
    """Return a blank 480x640 BGR frame (no detectable objects)."""
    return np.zeros((480, 640, 3), dtype=np.uint8)


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    """Return a FastAPI TestClient with a fresh app state for each test."""
    with TestClient(app) as test_client:
        yield test_client
