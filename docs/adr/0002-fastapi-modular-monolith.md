# ADR 0002: FastAPI modular monolith architecture

## Status

Accepted

## Context

ObsidianSurveilance is a single deployment unit running on site edge devices. The team needs to iterate quickly on detection logic, API endpoints, and zone rules without the operational complexity of distributed services.

## Decision

Structure the application as a modular monolith using FastAPI, with clear layer separation:

* API layer (`app/api/routes.py`)
* Service layer (`app/services/pipeline.py`)
* Model layer (`app/models/`)
* Repository layer (`app/repositories/`)

## Rationale

* **Simple deployment** — single process, single container, no service discovery or inter-service networking
* **Fast iteration** — no API contracts between services to negotiate; refactor across layers freely
* **Clear boundaries** — modules have distinct responsibilities, making the codebase navigable
* **Path to extraction** — if a module (e.g. detection) needs to scale independently, its interface is already defined and can be extracted to a service later

## Consequences

* All modules share memory and process limits — a memory leak in detection affects the API
* In-memory state is lost on restart (mitigated by repository pattern for future DB extraction)
* Horizontal scaling requires running multiple independent instances behind a load balancer
