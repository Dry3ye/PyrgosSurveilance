"""Database connection and session management for Pyrgos.

Phase 0 Foundation: introduces a transactional relational database for
persistent configuration (sites, cameras, processing sessions) replacing
the volatile in-memory state.  SQLite is the default local store; the
DATABASE_URL setting selects the production backend.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Generator

from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.models.db import DbBase

Base = DbBase

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    """Return the SQLAlchemy engine, creating it on first use."""
    global _engine
    if _engine is None:
        connect_args = {}
        if settings.database_url.startswith("sqlite:"):
            # sqlite3 connections cannot be shared across threads by default.
            # CheckSameThread=False allows FastAPI's async endpoints to use
            # the engine from worker threads; the session is still single-use.
            connect_args["check_same_thread"] = False
        _engine = create_engine(settings.database_url, connect_args=connect_args)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return a configured sessionmaker, creating it on first use."""
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(),
            autoflush=False,
            expire_on_commit=False,
        )
    return _session_factory


@contextmanager
def get_session() -> Generator[Session, None, None]:
    """Yield a transactional SQLAlchemy session and close it afterward."""
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


REQUIRED_ZONE_COLUMNS = (
    "reference_width",
    "reference_height",
    "calibration_version",
    "incident_severity",
)
REQUIRED_INCIDENT_COLUMNS = (
    "last_observed_at",
    "interrupted_at",
    "interruption_reason",
    "routing_status",
    "contractor_id",
)


def init_db() -> None:
    """Create missing tables, then refuse to run against an out-of-date schema.

    ``create_all`` never adds columns to existing tables.  A database built before
    Phase 2A therefore lacks the zone reference columns, and the service must not
    start against it.  Run ``alembic upgrade head`` first (see docs/MIGRATIONS.md).
    """
    engine = get_engine()
    Base.metadata.create_all(engine)
    inspector = inspect(engine)
    for table, required in (
        ("zones", REQUIRED_ZONE_COLUMNS),
        ("incidents", REQUIRED_INCIDENT_COLUMNS),
    ):
        if table not in inspector.get_table_names():
            continue
        columns = {c["name"] for c in inspector.get_columns(table)}
        missing = [name for name in required if name not in columns]
        if missing:
            raise RuntimeError(  # noqa: TRY003
                f"Database schema is out of date: {table} is missing {', '.join(missing)}. "
                "Run `alembic upgrade head` before starting the service."
            )
