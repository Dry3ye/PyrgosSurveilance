"""Thread-safe in-memory repository implementations.

These are demo/development stores.  For production, replace with
database-backed repositories implementing the same protocols.
"""

from __future__ import annotations

from threading import Lock
from typing import Any, Dict, List, Protocol, runtime_checkable

from app.services.pipeline import FrameResult


@runtime_checkable
class AlertRepository(Protocol):
    """Protocol for alert storage."""

    def add(self, alert: Dict[str, Any]) -> None: ...
    def list(self, limit: int = 50) -> List[Dict[str, Any]]: ...


@runtime_checkable
class CameraRepository(Protocol):
    """Protocol for camera storage."""

    def add(self, camera_id: str, camera: Dict[str, Any]) -> None: ...
    def list(self) -> List[Dict[str, Any]]: ...


@runtime_checkable
class PipelineProvider(Protocol):
    """Protocol for pipeline access."""

    def process_frame(self, frame: Any) -> FrameResult: ...
    def add_zone(self, zone: Any) -> None: ...
    def remove_zone(self, zone_id: str) -> bool: ...
    def list_zones(self) -> List[Dict[str, Any]]: ...


class InMemoryAlertRepository:
    """Thread-safe in-memory alert store (capped at 500 entries)."""

    def __init__(self) -> None:
        self._alerts: List[Dict[str, Any]] = []
        self._lock = Lock()

    def add(self, alert: Dict[str, Any]) -> None:
        with self._lock:
            self._alerts.append(alert)
            # Keep only the most recent 500 alerts.
            del self._alerts[:-500]

    def list(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            return list(reversed(self._alerts))[:limit]


class InMemoryCameraRepository:
    """Thread-safe in-memory camera store."""

    def __init__(self) -> None:
        self._cameras: Dict[str, Dict[str, Any]] = {}
        self._lock = Lock()

    def add(self, camera_id: str, camera: Dict[str, Any]) -> None:
        with self._lock:
            self._cameras[camera_id] = camera

    def list(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [{"camera_id": cid, **cam} for cid, cam in self._cameras.items()]


class InMemoryPipelineProvider:
    """Thread-safe wrapper around the Pipeline service."""

    def __init__(self) -> None:
        from app.services.pipeline import Pipeline

        self._pipeline = Pipeline()
        self._lock = Lock()

    def process_frame(self, frame: Any) -> Any:
        # Pipeline.process_frame is CPU-bound; the caller (route handler)
        # is responsible for offloading to a thread pool.
        return self._pipeline.process_frame(frame)

    def add_zone(self, zone: Any) -> None:
        with self._lock:
            self._pipeline.add_zone(zone)

    def remove_zone(self, zone_id: str) -> bool:
        with self._lock:
            return self._pipeline.remove_zone(zone_id)

    def list_zones(self) -> List[Dict[str, Any]]:
        with self._lock:
            return self._pipeline.list_zones()
