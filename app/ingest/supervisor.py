"""Owns every camera worker and the shared inference pool.

Built at application startup from the camera TOML file.  Cameras that are not
enabled, and cameras whose credentials are missing, are not started.  Missing
credentials fail startup, so a misconfigured site does not run silently.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

from app.ingest.clock import Clock, SystemClock
from app.ingest.frames import Backoff
from app.ingest.reader import FrameReader, OpenCVRTSPReader
from app.ingest.worker import CameraWorker, ReaderFactory, ScopeFactory, WorkerSettings
from app.models.detector import BaseDetector
from app.services.camera_config import CameraSourceConfig, ResolvedSource, resolve_source

logger = logging.getLogger("pyrgos.ingest")


class IngestSupervisor:
    def __init__(
        self,
        configs: list[CameraSourceConfig],
        *,
        detector: BaseDetector,
        settings: Any,
        environ: Mapping[str, str] | None = None,
        reader_factory: ReaderFactory | None = None,
        clock: Clock | None = None,
        scope: ScopeFactory | None = None,
        executor: ThreadPoolExecutor | None = None,
    ) -> None:
        self._clock = clock or SystemClock()
        self._settings = settings
        self._configs = {c.camera_id: c for c in configs}
        self._executor = executor or ThreadPoolExecutor(
            max_workers=settings.inference_workers, thread_name_prefix="infer"
        )
        self._owns_executor = executor is None
        self._workers: dict[str, CameraWorker] = {}
        self._disabled: list[str] = []
        self._started = False
        self._stopped = False

        worker_settings = WorkerSettings(
            max_gap_seconds=settings.observation_max_gap_seconds,
            offline_seconds=settings.camera_offline_seconds,
            stale_frame_seconds=settings.stale_frame_seconds,
            inference_timeout_seconds=settings.inference_timeout_seconds,
            read_timeout_seconds=settings.rtsp_read_timeout_seconds,
            zone_refresh_seconds=settings.zone_refresh_seconds,
            confirmation_seconds=settings.zone_confirmation_seconds,
            exit_confirmation_seconds=settings.zone_exit_confirmation_seconds,
            track_confirmation=settings.track_confirmation,
            track_gap_seconds=settings.track_gap_seconds,
            track_iou_threshold=settings.track_iou_threshold,
        )
        factory = reader_factory or _default_reader_factory(settings)
        for config in configs:
            if not config.enabled:
                self._disabled.append(config.camera_id)
                continue
            # Raises CameraConfigError (message names the variable, never the value).
            source: ResolvedSource = resolve_source(config, environ)
            self._workers[config.camera_id] = CameraWorker(
                source,
                reader_factory=factory,
                detector=detector,
                executor=self._executor,
                clock=self._clock,
                settings=worker_settings,
                backoff=Backoff(
                    settings.rtsp_backoff_initial_seconds,
                    settings.rtsp_backoff_max_seconds,
                    settings.rtsp_backoff_jitter,
                ),
                **({"scope": scope} if scope is not None else {}),
            )

    @property
    def camera_ids(self) -> list[str]:
        return sorted(self._workers)

    def worker(self, camera_id: str) -> CameraWorker | None:
        return self._workers.get(camera_id)

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        for worker in self._workers.values():
            worker.start()
        logger.info("ingest_started", extra={"cameras": len(self._workers)})

    def stop(self, budget_seconds: float) -> dict[str, Any]:
        """Stop every worker within ``budget_seconds`` in total.  Returns a shutdown report."""
        if self._stopped:
            return {"clean": True, "abandoned_threads": 0}
        self._stopped = True
        started = time.monotonic()
        clean = True
        for worker in self._workers.values():
            remaining = max(0.0, budget_seconds - (time.monotonic() - started))
            clean = worker.stop(remaining) and clean
        if self._owns_executor:
            self._executor.shutdown(wait=False, cancel_futures=True)
        abandoned = sum(w.threads_abandoned for w in self._workers.values())
        report = {
            "clean": clean,
            "abandoned_threads": abandoned,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
        logger.info("ingest_stopped", extra=report)
        return report

    def health(self) -> dict[str, Any]:
        now = self._clock.monotonic()
        cameras = [w.snapshot(now) for w in self._workers.values()]
        cameras.extend(
            {
                "camera_id": cid,
                "name": self._configs[cid].name,
                "state": "stopped",
                "reason_code": "disabled",
            }
            for cid in self._disabled
        )
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "inference_workers": self._settings.inference_workers,
            "cameras": sorted(cameras, key=lambda c: c["camera_id"]),
        }


def _default_reader_factory(settings: Any) -> ReaderFactory:
    def factory(source: ResolvedSource) -> FrameReader:
        return OpenCVRTSPReader(
            source,
            default_open_ms=int(settings.rtsp_open_timeout_seconds * 1000),
            default_read_ms=int(settings.rtsp_read_timeout_seconds * 1000),
        )

    return factory
