"""Generate ``zone_lifecycle.json``, the deterministic replay fixture.

Run from the repository root:  python tests/fixtures/replay/make_zone_lifecycle.py

Frame: 640x360 pixels at 10 fps (80 s).  Zones are drawn on that reference frame.
Boxes are 60 px wide and 120 px tall, with the bottom edge (ground contact) at y=320.
Zone A is x 200-400.  Zone B is x 380-600.  Both span y 150-340.
Detections carry ground-truth ``actor`` labels that scoring uses; the detector never sees them.

Scenes
------
* A - brief entry: about 1.5 s in zone A (< 2 s confirmation), then leaves. Healthy exit.
* B - sustained entry: about 6 s in zone A, then leaves.
* C and D - two overlapping people standing in zone A at the same time.
* E - one person in the overlap of zones A and B for about 8 s.
* K - healthy exit after a sustained visit, with frames continuing throughout.
* L - feed outage while active: the feed drops for 3 s during an active incident.
  After recovery the person is still there, so the new tracking session opens a
  second incident.
* M - feed outage during unconfirmed dwell: the feed drops after 1.5 s in zone A.
  The unconfirmed dwell is discarded.
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path

FPS = 10
FRAMES = 800
FRAME_W = 640
FRAME_H = 360
FEET_Y = 320
BOX_W = 60
BOX_H = 120
MAX_GAP_SECONDS = 1.0

ZONES = [
    {
        "zone_id": "zone-a",
        "name": "Zone A (excavation)",
        "polygon": [[200, 150], [400, 150], [400, 340], [200, 340]],
        "severity": "high",
        "reference": {"width": FRAME_W, "height": FRAME_H},
    },
    {
        "zone_id": "zone-b",
        "name": "Zone B (plant)",
        "polygon": [[380, 150], [600, 150], [600, 340], [380, 340]],
        "severity": "medium",
        "reference": {"width": FRAME_W, "height": FRAME_H},
    },
]

# Presence is an inclusive frame range.  Frames inside FEED_GAPS are not delivered.
FEED_GAPS = [
    (580, 609),  # L: 3 s outage while active (last usable frame 579)
    (746, 759),  # M: 1.4 s outage during unconfirmed dwell (last usable frame 745)
]

# actor -> (waypoints [(frame, x_centre)], first frame, last frame), linear interpolation
WALKERS = {
    "A": ([(0, 160), (7, 230), (16, 230), (23, 160)], 0, 23),
    "B": ([(40, 120), (58, 300), (100, 300), (118, 120)], 40, 118),
}
# actor -> (x_centre, first frame, last frame)
STANDERS = {
    "C": (235, 130, 229),
    "D": (285, 130, 229),
    "E": (390, 200, 279),
    "K": (300, 400, 519),
    "L": (260, 540, 700),  # enters 54.0 s, active 56.0 s, outage 58.0-60.9 s
    "M": (340, 735, 759),  # enters 73.5 s; leaves during the outage (frames 746-759 missing)
}


def x_centre(actor: str, frame: int) -> float:
    if actor in STANDERS:
        return STANDERS[actor][0]
    points = WALKERS[actor][0]
    for (f0, x0), (f1, x1) in itertools.pairwise(points):
        if f0 <= frame <= f1:
            return x0 + (x1 - x0) * (frame - f0) / (f1 - f0)
    raise ValueError(actor)


def present(actor: str, frame: int) -> bool:
    if actor in STANDERS:
        _, first, last = STANDERS[actor]
    else:
        _, first, last = WALKERS[actor]
    return first <= frame <= last


def delivered(frame: int) -> bool:
    return not any(start <= frame <= end for start, end in FEED_GAPS)


def box(actor: str, frame: int) -> list[int]:
    cx = round(x_centre(actor, frame))
    return [cx - BOX_W // 2, FEET_Y - BOX_H, cx + BOX_W // 2, FEET_Y]


def build() -> dict:
    frames = []
    for index in range(FRAMES):
        if not delivered(index):
            continue  # feed outage: no frame is delivered
        detections = [
            {"actor": actor, "bbox": box(actor, index), "confidence": 0.9}
            for actor in ["A", "B", "C", "D", "E", "K", "L", "M"]
            if present(actor, index)
        ]
        frames.append({"index": index, "detections": detections})

    lifecycle = ["pending_confirmation", "active", "pending_clearance", "ended"]
    interrupted = ["pending_confirmation", "active", "observation_unavailable"]
    expected = [
        {
            "actor": "A",
            "zone_id": "zone-a",
            "condition_states": ["pending_confirmation", "pending_clearance", "ended"],
            "confirmed": False,
        },
        {"actor": "B", "zone_id": "zone-a", "condition_states": lifecycle, "confirmed": True},
        {"actor": "C", "zone_id": "zone-a", "condition_states": lifecycle, "confirmed": True},
        {"actor": "D", "zone_id": "zone-a", "condition_states": lifecycle, "confirmed": True},
        {"actor": "E", "zone_id": "zone-a", "condition_states": lifecycle, "confirmed": True},
        {"actor": "E", "zone_id": "zone-b", "condition_states": lifecycle, "confirmed": True},
        {"actor": "K", "zone_id": "zone-a", "condition_states": lifecycle, "confirmed": True},
        # L: the outage ends the first incident; recovery starts a fresh session and a new incident.
        {
            "actor": "L",
            "zone_id": "zone-a",
            "condition_states": interrupted,
            "confirmed": True,
            "coverage_gaps": 1,
        },
        {"actor": "L", "zone_id": "zone-a", "condition_states": lifecycle, "confirmed": True},
        # M: unconfirmed dwell at outage is discarded, but kept as an observation_unavailable row.
        {
            "actor": "M",
            "zone_id": "zone-a",
            "condition_states": ["pending_confirmation", "observation_unavailable"],
            "confirmed": False,
            "coverage_gaps": 1,
        },
    ]
    return {
        "name": "Zone lifecycle fixture",
        "description": (
            "Brief and sustained visits, overlapping people, one person in two zones, "
            "healthy exit, and two feed outages (during active and unconfirmed dwell). "
            "Generated by make_zone_lifecycle.py."
        ),
        "camera_id": "replay-fixture-cam",
        "fps": FPS,
        "frame_width": FRAME_W,
        "frame_height": FRAME_H,
        "confirmation_seconds": 2.0,
        "exit_confirmation_seconds": 1.0,
        "max_gap_seconds": MAX_GAP_SECONDS,
        "zones": ZONES,
        "frames": frames,
        "expected_incidents": expected,
    }


def main() -> None:
    out = Path(__file__).with_name("zone_lifecycle.json")
    data = build()
    lines = ["{"]
    head = {k: v for k, v in data.items() if k != "frames"}
    body = json.dumps(head, indent=2)[1:-1].rstrip()
    lines.append(body + ",")
    lines.append('  "frames": [')
    frame_lines = [json.dumps(f, separators=(", ", ": ")) for f in data["frames"]]
    lines.append(",\n".join("    " + line for line in frame_lines))
    lines.append("  ]")
    lines.append("}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out} ({len(data['frames'])} delivered frames of {FRAMES})")


if __name__ == "__main__":
    main()
