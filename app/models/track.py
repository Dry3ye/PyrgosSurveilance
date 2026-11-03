"""Track identity and state for per-camera person tracking (C01).

A Track represents a temporary identity for a visible person within one
camera session.  Track IDs include the camera ID and processing session
ID so that tracks from different cameras or sessions never collide.

Lifecycle
---------
* ``tentative`` — detected but not yet confirmed (needs N observations).
* ``confirmed`` — track is stable and eligible for rule evaluation.
* ``lost`` — detection missing for a configurable gap; track may expire.

Track identity must include camera ID and processing-session ID, not just
a small integer.  Reconnects start a new session, so old sessions never
inherit new people.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Literal


@dataclass
class Track:
    """A tracked person within a single camera session.

    Attributes
    ----------
    camera_id:
        ID of the camera this track belongs to.
    session_id:
        ID of the processing session this track belongs to.
    local_track_id:
        Per-camera sequential integer.  Combined with camera_id and
        session_id to form the full track_id.
    track_id:
        Composite identifier ``{camera_id}:{session_id}:{local_track_id}``.
    lifecycle:
        ``tentative``, ``confirmed``, or ``lost``.
    bbox:
        Current bounding box ``(x1, y1, x2, y2)`` in source image coords.
    center:
        Current center point ``(x, y)``.
    confidence:
        Latest detection confidence.
    first_seen:
        Monotonic time when the track was first created.
    last_seen:
        Monotonic time when the track was last updated with a detection.
    observation_count:
        Total number of detections associated with this track.
    lost_count:
        Consecutive frames without a matching detection.
    history:
        Recent center points for motion prediction (max 10 entries).
    """

    camera_id: str
    session_id: str
    local_track_id: int
    lifecycle: Literal["tentative", "confirmed", "lost", "expired"] = "tentative"
    bbox: tuple[int, int, int, int] = (0, 0, 0, 0)
    center: tuple[int, int] = (0, 0)
    confidence: float = 0.0
    first_seen: float = 0.0
    last_seen: float = 0.0
    observation_count: int = 0
    lost_count: int = 0
    history: Deque[tuple[int, int]] = field(default_factory=deque)

    @property
    def track_id(self) -> str:
        """Composite track identifier."""
        return f"{self.camera_id}:{self.session_id}:{self.local_track_id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "track_id": self.track_id,
            "camera_id": self.camera_id,
            "session_id": self.session_id,
            "local_track_id": self.local_track_id,
            "lifecycle": self.lifecycle,
            "bbox": self.bbox,
            "center": self.center,
            "confidence": round(float(self.confidence), 3),
            "observation_count": self.observation_count,
            "lost_count": self.lost_count,
        }
