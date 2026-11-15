"""Alembic migration tests against SQLite databases in each starting state.

The pre-Phase-2A database is built by running the real initial migration and
then adding the zones and incidents tables as they were created by ``create_all``
before this revision existed.  Rows are inserted, migrated, and checked.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import app.database as database
import pytest
from sqlalchemy import create_engine

REPO = Path(__file__).resolve().parents[2]
INITIAL = "260e28fe4244"
HEAD = "6a2d8e4f1c35"
PHASE_2B_HEAD = "5b1e7c9d2a80"

PRE_2A_DDL = """
CREATE TABLE zones (
    id VARCHAR(64) NOT NULL PRIMARY KEY,
    zone_id VARCHAR(64) NOT NULL UNIQUE,
    camera_id VARCHAR(64) NOT NULL REFERENCES cameras(id),
    name VARCHAR(200) NOT NULL,
    polygon_json TEXT NOT NULL,
    severity VARCHAR(16) NOT NULL,
    confirmation_duration_seconds FLOAT NOT NULL,
    active BOOLEAN NOT NULL,
    version INTEGER NOT NULL,
    created_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
    updated_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL
);
CREATE INDEX ix_zones_zone_id ON zones (zone_id);
CREATE TABLE incidents (
    id VARCHAR(64) NOT NULL PRIMARY KEY,
    camera_id VARCHAR(64) NOT NULL REFERENCES cameras(id),
    track_id VARCHAR(128) NOT NULL,
    zone_id VARCHAR(64) NOT NULL REFERENCES zones(id),
    condition_state VARCHAR(32) NOT NULL,
    review_state VARCHAR(32) NOT NULL,
    started_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
    confirmed_at DATETIME,
    ended_at DATETIME,
    duration_seconds INTEGER,
    coverage_gaps TEXT
);
"""

ZONE_ROWS = [
    ("zone_pk_1", "zone-excav-1", "Open excavation", [[10, 10], [200, 10], [200, 120], [10, 120]]),
    ("zone_pk_2", "zone-plant", "Plant edge", [[300, 40], [420, 40], [420, 300]]),
]
INCIDENT_ROWS = [
    (
        "inc_1",
        "track-7",
        "zone-excav-1",  # incidents store the zone business key, as the app writes them
        "observation_unavailable",
        "new",
        "2026-11-10 08:00:00",
        "2026-11-10 08:00:03",
        "2026-11-10 08:00:09",
        json.dumps([{"start": 5.0, "end": 9.0, "reason": "observation_gap"}]),
    ),
    (
        "inc_2",
        "track-9",
        "zone-plant",
        "ended",
        "reviewed",
        "2026-11-10 09:00:00",
        None,
        None,
        None,
    ),
]


def _url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def _alembic(url: str, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": url}
    result = subprocess.run(  # noqa: S603 - fixed argv, test-controlled
        [sys.executable, "-m", "alembic", *args],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def _pre_2a_database(path: Path) -> str:
    """Create a database as it existed before Phase 2A, with data."""
    url = _url(path)
    _alembic(url, "upgrade", INITIAL)
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "INSERT INTO cameras (id, site_id, name, source, enabled, health, created_at, updated_at) "
            "VALUES ('cam-1', NULL, 'Yard', 'rtsp://example.invalid/stream', 1, 'healthy', "
            "'2026-11-10 07:00:00', '2026-11-10 07:00:00')"
        )
        conn.executescript(PRE_2A_DDL)
        for pk, zone_id, name, polygon in ZONE_ROWS:
            conn.execute(
                "INSERT INTO zones (id, zone_id, camera_id, name, polygon_json, severity, "
                "confirmation_duration_seconds, active, version) "
                "VALUES (?, ?, 'cam-1', ?, ?, 'high', 2.0, 1, 3)",
                (pk, zone_id, name, json.dumps(polygon)),
            )
        for row in INCIDENT_ROWS:
            conn.execute(
                "INSERT INTO incidents (id, camera_id, track_id, zone_id, condition_state, "
                "review_state, started_at, confirmed_at, ended_at, coverage_gaps) "
                "VALUES (?, 'cam-1', ?, ?, ?, ?, ?, ?, ?, ?)",
                (row[0], row[1], row[2], row[3], row[4], row[5], row[6], row[7], row[8]),
            )
        conn.commit()
    finally:
        conn.close()
    return url


def _rows(path: Path, sql: str) -> list[tuple[Any, ...]]:
    conn = sqlite3.connect(path)
    try:
        return list(conn.execute(sql))
    finally:
        conn.close()


def _columns(path: Path, table: str) -> set[str]:
    return {row[1] for row in _rows(path, f"PRAGMA table_info({table})")}


def _version(path: Path) -> list[tuple[Any, ...]]:
    return _rows(path, "SELECT version_num FROM alembic_version")


def test_existing_database_upgrades_without_losing_zones_or_incidents(tmp_path: Path) -> None:
    db = tmp_path / "pre2a.db"
    url = _pre_2a_database(db)
    before_zones = _rows(
        db,
        "SELECT id, zone_id, name, polygon_json, severity, active, version FROM zones ORDER BY id",
    )
    before_incidents = _rows(
        db,
        "SELECT id, camera_id, track_id, zone_id, condition_state, review_state, started_at, "
        "confirmed_at, ended_at, coverage_gaps FROM incidents ORDER BY id",
    )
    assert "reference_width" not in _columns(db, "zones")

    _alembic(url, "upgrade", "head")

    assert _version(db) == [(HEAD,)]
    assert {"reference_width", "reference_height"} <= _columns(db, "zones")
    after_zones = _rows(
        db,
        "SELECT id, zone_id, name, polygon_json, severity, active, version FROM zones ORDER BY id",
    )
    assert after_zones == before_zones
    after_incidents = _rows(
        db,
        "SELECT id, camera_id, track_id, zone_id, condition_state, review_state, started_at, "
        "confirmed_at, ended_at, coverage_gaps FROM incidents ORDER BY id",
    )
    assert after_incidents == before_incidents


def test_migrated_legacy_zones_are_uncalibrated(tmp_path: Path) -> None:
    db = tmp_path / "legacy.db"
    url = _pre_2a_database(db)
    _alembic(url, "upgrade", "head")
    refs = _rows(
        db, "SELECT zone_id, reference_width, reference_height FROM zones ORDER BY zone_id"
    )
    assert refs == [("zone-excav-1", None, None), ("zone-plant", None, None)]


def test_upgrade_is_repeatable(tmp_path: Path) -> None:
    db = tmp_path / "again.db"
    url = _pre_2a_database(db)
    _alembic(url, "upgrade", "head")
    _alembic(url, "upgrade", "head")  # no-op, must not fail
    assert _version(db) == [(HEAD,)]


def test_fresh_database_gets_full_schema(tmp_path: Path) -> None:
    db = tmp_path / "fresh.db"
    _alembic(_url(db), "upgrade", "head")
    assert {"zones", "incidents", "sites", "cameras", "processing_sessions"} <= {
        row[0] for row in _rows(db, "SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {"reference_width", "reference_height"} <= _columns(db, "zones")
    assert {"coverage_gaps", "condition_state", "review_state"} <= _columns(db, "incidents")


def test_fresh_database_initial_migration_is_idempotent_with_create_all(tmp_path: Path) -> None:
    """A database built by create_all with the current models must upgrade cleanly."""
    from app.models.db import DbBase

    db = tmp_path / "create_all.db"
    engine = create_engine(_url(db))
    DbBase.metadata.create_all(engine)
    engine.dispose()
    _alembic(_url(db), "upgrade", "head")
    assert _version(db) == [(HEAD,)]


def test_downgrade_keeps_zone_and_incident_rows(tmp_path: Path) -> None:
    db = tmp_path / "down.db"
    url = _pre_2a_database(db)
    _alembic(url, "upgrade", "head")
    _alembic(url, "downgrade", INITIAL)
    assert "reference_width" not in _columns(db, "zones")
    assert len(_rows(db, "SELECT id FROM zones")) == len(ZONE_ROWS)
    assert len(_rows(db, "SELECT id FROM incidents")) == len(INCIDENT_ROWS)


def test_service_refuses_pre_2a_database_until_migrated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "refuse.db"
    _pre_2a_database(db)
    engine = create_engine(_url(db))
    monkeypatch.setattr(database, "_engine", engine)
    try:
        with pytest.raises(RuntimeError, match="alembic upgrade head"):
            database.init_db()
    finally:
        engine.dispose()
        monkeypatch.setattr(database, "_engine", None)


PHASE_2A_HEAD = "3f9c2a7b1d4e"


def test_phase_2a_database_upgrades_to_interruption_schema(tmp_path: Path) -> None:
    """A database at the 2A head (before interruption tracking) upgrades without data loss."""
    db = tmp_path / "pre2b.db"
    url = _pre_2a_database(db)
    _alembic(url, "upgrade", PHASE_2A_HEAD)
    assert _version(db) == [(PHASE_2A_HEAD,)]
    assert "interrupted_at" not in _columns(db, "incidents")
    before = _rows(
        db,
        "SELECT id, condition_state, started_at, coverage_gaps FROM incidents ORDER BY id",
    )

    _alembic(url, "upgrade", "head")

    assert _version(db) == [(HEAD,)]
    assert {"last_observed_at", "interrupted_at", "interruption_reason"} <= _columns(
        db, "incidents"
    )
    assert "calibration_version" in _columns(db, "zones")
    after = _rows(
        db,
        "SELECT id, condition_state, started_at, coverage_gaps FROM incidents ORDER BY id",
    )
    assert after == before
    nulls = _rows(
        db,
        "SELECT last_observed_at, interrupted_at, interruption_reason FROM incidents",
    )
    assert all(row == (None, None, None) for row in nulls)  # no invented interruptions

    _alembic(url, "downgrade", PHASE_2A_HEAD)
    assert "interrupted_at" not in _columns(db, "incidents")
    assert "calibration_version" not in _columns(db, "zones")
    assert (
        _rows(
            db,
            "SELECT id, condition_state, started_at, coverage_gaps FROM incidents ORDER BY id",
        )
        == before
    )


def test_service_refuses_2a_schema_missing_interruption_columns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "pre2b_refuse.db"
    _alembic(_pre_2a_database(db), "upgrade", PHASE_2A_HEAD)
    engine = create_engine(_url(db))
    monkeypatch.setattr(database, "_engine", engine)
    try:
        # The 2B revision adds zones.calibration_version and the incident interruption
        # columns; the first missing column is reported.
        with pytest.raises(RuntimeError, match="out of date.*calibration_version"):
            database.init_db()
    finally:
        engine.dispose()
        monkeypatch.setattr(database, "_engine", None)
    _alembic(_url(db), "upgrade", "head")
    engine = create_engine(_url(db))
    monkeypatch.setattr(database, "_engine", engine)
    try:
        database.init_db()  # now accepted
    finally:
        engine.dispose()
        monkeypatch.setattr(database, "_engine", None)


def test_phase_2b_database_upgrades_to_routing_without_retroactive_alerts(tmp_path: Path) -> None:
    """A 2B database with a confirmed incident gains routing columns, marked legacy.

    The upgrade must not create notification jobs, so no alert is sent for old incidents.
    """
    db = tmp_path / "pre3a.db"
    url = _pre_2a_database(db)
    _alembic(url, "upgrade", PHASE_2B_HEAD)
    import sqlite3

    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO sites (id, name, display_timezone, operational_status, created_at) "
        "VALUES ('site_1', 'Site', 'UTC', 'active', '2026-11-01 00:00:00')"
    )
    conn.execute(
        "INSERT INTO cameras (id, site_id, name, source, enabled, health, created_at, updated_at) "
        "VALUES ('cam_1', 'site_1', 'Cam', 'rtsp (configured)', 1, 'unknown', "
        "'2026-11-01 00:00:00', '2026-11-01 00:00:00')"
    )
    conn.execute(
        "INSERT INTO zones (id, zone_id, camera_id, name, polygon_json, severity, "
        "confirmation_duration_seconds, active, version, created_at, updated_at) "
        "VALUES ('zpk_1', 'zone-a', 'cam_1', 'Zone A', '[]', 'high', 2.0, 1, 1, "
        "'2026-11-01 00:00:00', '2026-11-01 00:00:00')"
    )
    conn.execute(
        "INSERT INTO incidents (id, camera_id, track_id, zone_id, condition_state, review_state, "
        "started_at, confirmed_at, ended_at) VALUES ('inc_old', 'cam_1', 't1', 'zone-a', "
        "'ended', 'new', '2026-11-02 10:00:00', '2026-11-02 10:00:02', '2026-11-02 10:01:00')"
    )
    conn.commit()
    conn.close()

    before = _rows(db, "SELECT id, condition_state FROM incidents ORDER BY id")
    assert ("inc_old", "ended") in before

    _alembic(url, "upgrade", "head")

    assert _version(db) == [(HEAD,)]
    assert _rows(db, "SELECT id, condition_state FROM incidents ORDER BY id") == before
    # Every incident that existed before the upgrade is legacy: none is ever alerted.
    assert _rows(db, "SELECT DISTINCT routing_status, severity, contractor_id FROM incidents") == [
        ("legacy", None, None)
    ]
    assert _rows(db, "SELECT COUNT(*) FROM notification_jobs") == [(0,)]
    assert "incident_severity" in _columns(db, "zones")

    _alembic(url, "downgrade", PHASE_2B_HEAD)
    assert _version(db) == [(PHASE_2B_HEAD,)]
    assert _rows(db, "SELECT id, condition_state FROM incidents ORDER BY id") == before
    assert "routing_status" not in _columns(db, "incidents")
    assert "incident_severity" not in _columns(db, "zones")
