"""Frame readers.  The worker depends on the ``FrameReader`` protocol, so tests inject fakes.

``OpenCVRTSPReader`` uses OpenCV's FFmpeg backend.  It sets bounded open and read
timeouts.  Errors are reduced to fixed reason codes.  Free text from the decoder is
never kept, because it can contain the stream URL.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Protocol

import numpy as np

from app.services.camera_config import ResolvedSource

logger = logging.getLogger("pyrgos.ingest")

# Reason codes a reader may raise.  Stored and reported; never free text.
READER_CODES = frozenset({"connect_failed", "open_timeout", "read_failed", "decode_error"})


class ReaderError(Exception):
    """A reader failure identified by a fixed reason code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code if code in READER_CODES else "read_failed"


class FrameReader(Protocol):
    def open(self) -> None:
        """Connect.  Raises ReaderError.  Must return within the configured open timeout."""

    def read(self) -> np.ndarray[Any, Any] | None:
        """Return the next BGR frame.  Raises ReaderError.  May return None on an empty read."""

    def close(self) -> None:
        """Release the stream.  Must not raise."""


def _configure_ffmpeg_environment() -> None:
    # TCP is the reliable transport for site networks.  Quiet FFmpeg logs stop it
    # printing the stream URL (with credentials) to stderr.
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
    os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")


class OpenCVRTSPReader:
    """Reader for one RTSP stream, built on OpenCV's FFmpeg backend."""

    def __init__(self, source: ResolvedSource, default_open_ms: int, default_read_ms: int) -> None:
        self._url = source.stream_url
        self._open_ms = int((source.open_timeout_seconds or default_open_ms / 1000) * 1000)
        self._read_ms = int((source.read_timeout_seconds or default_read_ms / 1000) * 1000)
        self._cap: Any = None

    def open(self) -> None:
        import cv2

        _configure_ffmpeg_environment()
        params = [
            cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
            self._open_ms,
            cv2.CAP_PROP_READ_TIMEOUT_MSEC,
            self._read_ms,
        ]
        try:
            cap = cv2.VideoCapture(self._url, cv2.CAP_FFMPEG, params)
        except Exception as exc:
            raise ReaderError("connect_failed") from exc
        if not cap.isOpened():
            cap.release()
            raise ReaderError("connect_failed")
        self._cap = cap

    def read(self) -> np.ndarray[Any, Any] | None:
        if self._cap is None:
            raise ReaderError("read_failed")
        ok, frame = self._cap.read()
        if not ok or frame is None:
            raise ReaderError("read_failed")
        return frame  # type: ignore[no-any-return]

    def close(self) -> None:
        cap, self._cap = self._cap, None
        if cap is not None:
            try:
                cap.release()
            except Exception:  # release must not raise into the worker
                logger.debug("capture release failed")
