"""Database connection and session management for ObsidianSurveilance.

Phase 0 Foundation: introduces a transactional relational database for
persistent configuration (sites, cameras, processing sessions) replacing
the volatile in-memory state.  SQLite is the default local store; the
DATABASE_URL setting selects the production backend.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Generator

from sqlalchemy import create_engine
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


def init_db() -> None:
    """Create all tables defined on Base.  In production, prefer Alembic
    migrations over create_all; this is a convenience for local development."""
    Base.metadata.create_all(get_engine())
