"""Zone coordinate contract.

Zone polygon vertices are stored in **pixels** of a *reference frame* of
``reference_width`` x ``reference_height``.  The reference frame is the image
size the operator used when drawing the zone.  At evaluation time the polygon
is scaled to the decoded frame's pixel size, so a person's bottom-centre (taken
from the decoded image) is compared against it in the same space.  Scaling a
polygon by the frame-to-reference ratio is equivalent to mapping the person's
point back into the reference frame, so inclusion and dwell results are the same.

Rules:

* Zones without reference dimensions are *legacy*.  Webcam evaluation keeps the
  historical behaviour (vertices compared directly with frame pixels).  RTSP and
  replay require reference dimensions, so an uncalibrated zone is unavailable.
* A proportional resolution change (same aspect ratio) is accepted.
* An aspect-ratio change suspends the zone.  Changes in crop, rotation, or camera
  position are not detected from pixels alone and require operator revalidation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# Relative tolerance on width/height ratio before a frame is treated as a
# different framing.  Covers integer rounding in encoder output sizes.
ASPECT_TOLERANCE = 0.005

REASON_UNCALIBRATED = "uncalibrated"
REASON_ASPECT_MISMATCH = "aspect_mismatch"
REASON_INVALID_FRAME = "invalid_frame"
REASON_CALIBRATION_CHANGED = "calibration_changed"


@dataclass(frozen=True)
class ReferenceFrame:
    """Pixel size of the image that zone vertices were drawn on."""

    width: int
    height: int


def validate_reference_dimensions(width: int | None, height: int | None) -> ReferenceFrame | None:
    """Return a ReferenceFrame, or None when both dimensions are absent.

    Raises ValueError when only one dimension is given or a value is not positive.
    """
    if width is None and height is None:
        return None
    if width is None or height is None:
        raise ValueError("reference_width and reference_height must be provided together")  # noqa: TRY003
    if isinstance(width, bool) or isinstance(height, bool):
        raise TypeError("reference dimensions must be integers")  # noqa: TRY003
    if width <= 0 or height <= 0:
        raise ValueError("reference dimensions must be positive")  # noqa: TRY003
    return ReferenceFrame(int(width), int(height))


def validate_polygon(
    polygon: list[list[float]],
    reference: ReferenceFrame | None = None,
) -> None:
    """Check vertex count, finiteness, and non-negative coordinates.

    When a reference frame is given, every vertex must lie inside it.
    """
    if len(polygon) < 3:
        raise ValueError("polygon: need >= 3 points")  # noqa: TRY003
    for point in polygon:
        if len(point) != 2:
            raise ValueError("polygon: point needs 2 coords")  # noqa: TRY003
        x, y = point
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError("polygon: coordinates must be finite")  # noqa: TRY003
        if x < 0 or y < 0:
            raise ValueError("polygon: coords must be >= 0")  # noqa: TRY003
        if reference is not None and (x > reference.width or y > reference.height):
            raise ValueError(  # noqa: TRY003
                f"polygon: vertex ({x}, {y}) lies outside the "
                f"{reference.width}x{reference.height} reference frame"
            )


def zone_polygon_for_frame(
    polygon: list[list[float]],
    reference: ReferenceFrame | None,
    frame_width: int,
    frame_height: int,
    *,
    require_reference: bool,
) -> tuple[list[list[float]] | None, str | None]:
    """Return the polygon in the frame's pixel space, or (None, reason) if unusable."""
    if reference is None:
        if require_reference:
            return None, REASON_UNCALIBRATED
        return polygon, None
    if frame_width <= 0 or frame_height <= 0:
        return None, REASON_INVALID_FRAME
    frame_aspect = frame_width / frame_height
    reference_aspect = reference.width / reference.height
    if abs(frame_aspect / reference_aspect - 1.0) > ASPECT_TOLERANCE:
        return None, REASON_ASPECT_MISMATCH
    sx = frame_width / reference.width
    sy = frame_height / reference.height
    return [[x * sx, y * sy] for x, y in polygon], None
