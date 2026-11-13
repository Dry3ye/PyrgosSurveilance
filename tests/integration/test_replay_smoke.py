"""Model-backed smoke run over a recorded clip.

Skipped unless PYRGOS_REPLAY_VIDEO points at a clip and ultralytics is installed.
It checks that the real detector, tracker, zone rules, and report path run end to
end. It makes no accuracy claim, because the clip has no ground-truth labels.

    PYRGOS_REPLAY_VIDEO=/path/to/vtest.avi pytest tests/integration/test_replay_smoke.py
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import pytest
from app.services import replay

VIDEO = os.environ.get("PYRGOS_REPLAY_VIDEO")
ZONES = Path(__file__).resolve().parents[2] / "docs" / "replay" / "vtest_zones.json"

pytestmark = pytest.mark.skipif(
    not VIDEO or importlib.util.find_spec("ultralytics") is None,
    reason="set PYRGOS_REPLAY_VIDEO and install ultralytics to run the model-backed smoke test",
)


def test_yolo_video_replay_smoke(tmp_path: Path) -> None:
    out = tmp_path / "smoke.json"
    report = tmp_path / "smoke.md"
    code = replay.main(
        [
            "--video",
            str(VIDEO),
            "--zones",
            str(ZONES),
            "--detector",
            "yolo",
            "--max-frames",
            "120",
            "--db",
            str(tmp_path / "smoke.db"),
            "--json",
            str(out),
            "--report",
            str(report),
        ]
    )
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["frame_count"] == 120
    assert payload["meta"]["model"] == "yolo26n.pt"
    assert payload["timing_ms"]["detect"]["mean"] > 0
    assert payload["actor_track_ids"] == {}  # no ground truth on a real clip
    assert "Replay report" in report.read_text(encoding="utf-8")
