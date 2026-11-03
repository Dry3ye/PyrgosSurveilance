# ADR 0003: Repository pattern with in-memory stores

## Status

Accepted

## Context

The API needs to persist cameras, alerts, and pipeline state across requests. A full database (PostgreSQL, TimescaleDB) adds operational complexity not needed for the initial edge-device deployment.

## Decision

Define repository protocols (`AlertRepository`, `CameraRepository`, `PipelineProvider`) in `app/repositories/memory.py` with thread-safe in-memory implementations. State is initialized on `app.state` during FastAPI lifespan and injected into route handlers via `Depends()`.

## Rationale

* **Testable** — repositories can be unit-tested without FastAPI or a database
* **Swappable** — production can replace `InMemory*` with SQLAlchemy/asyncpg implementations without changing routes
* **Thread-safe** — `threading.Lock` guards concurrent access for multi-worker deployments
* **No operational overhead** — no database to run, backup, or migrate on edge devices

## Consequences

* State is volatile — lost on service restart
* Single-instance only — multiple workers get independent copies
* Future database migration is straightforward via the repository protocol

## Related

* ADR 0002 — modular monolith (keeps extraction simple)
