"""Data access repositories for ObsidianSurveilance.

Repositories encapsulate storage access and provide thread-safe,
testable abstractions over in-memory demo state.  In production these
can be swapped for database-backed implementations (SQLAlchemy, etc.)
without touching the API layer.
"""

from app.repositories.memory import (
    AlertRepository,
    CameraRepository,
    InMemoryAlertRepository,
    InMemoryCameraRepository,
    PipelineProvider,
)

__all__ = [
    "AlertRepository",
    "CameraRepository",
    "InMemoryAlertRepository",
    "InMemoryCameraRepository",
    "PipelineProvider",
]
