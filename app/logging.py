"""Structured JSON logging for ObsidianSurveilance.

All application logs are emitted as JSON objects, which makes them
straightforward to ingest with log collectors (Fluent Bit, Vector, CloudWatch,
Datadog, etc.) and to correlate safety events across distributed site nodes.
"""

from __future__ import annotations

import logging
import sys

from pythonjsonlogger import jsonlogger


def setup_logging(level: str = "INFO") -> None:
    """Configure the root logger to emit structured JSON to stdout."""

    handler = logging.StreamHandler(sys.stdout)
    formatter = jsonlogger.JsonFormatter(  # type: ignore[no-untyped-call]
        fmt="%(asctime)s %(name)s %(levelname)s %(message)s",
        rename_fields={"levelname": "level", "asctime": "timestamp"},
    )
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(level)
    # Avoid duplicate handlers if setup_logging is called more than once
    # (e.g. during uvicorn reload or tests).
    if not root.handlers:
        root.addHandler(handler)

    # Silence noisy third-party loggers unless explicitly requested.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.error").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """Return a logger for the given module name."""
    return logging.getLogger(name)
