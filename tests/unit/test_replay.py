"""Deterministic replay: lifecycle assertions on fixed detections."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from app.models.detector import Detection
from app.services import replay
from app.services.replay import ReplayRun, load_fixture, run_fixture, score
from app.services.rules import ZoneRuleEvaluator
from app.services.tracking import CameraTracker

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "replay" / "zone_lifecycle.json"


def _db_url(tmp_path: Path, name: str) -> str:
    return f"sqlite:///{(tmp_path / name).as_posix()}"


def test_fixture_yields_expected_incidents(tmp_path: Path) -> None:
    fixture = load_fixture(FIXTURE)
    result, scored = run_fixture(fixture, _db_url(tmp_path, "a.db"))

    assert [row["status"] for row in scored] == ["PASS"] * len(fixture["expected_incidents"])
    # One incident row per (actor, zone): deduplication holds across the whole visit.
    assert len(result.incidents) == 6
    assert {(i["actor"], i["zone_id"]) for i in result.incidents} == {
        ("A", "zone-a"),
        ("B", "zone-a"),
        ("C", "zone-a"),
        ("D", "zone-a"),
        ("E", "zone-a"),
        ("E", "zone-b"),
    }
    # Brief entry never reaches active, so it is not a confirmed incident.
    brief = next(i for i in result.incidents if i["actor"] == "A")
    assert brief["confirmed"] is False
    assert brief["condition_state"] == "ended"


def test_fixture_tracking_has_no_id_switches(tmp_path: Path) -> None:
    result, _ = run_fixture(load_fixture(FIXTURE), _db_url(tmp_path, "ids.db"))
    assert result.actor_track_ids == {"A": [1], "B": [2], "C": [3], "D": [4], "E": [5]}


def test_repeated_runs_are_identical(tmp_path: Path) -> None:
    fixture = load_fixture(FIXTURE)
    first, first_scored = run_fixture(fixture, _db_url(tmp_path, "run1.db"))
    second, second_scored = run_fixture(fixture, _db_url(tmp_path, "run2.db"))
    assert first.events == second.events
    assert first.actor_track_ids == second.actor_track_ids
    assert first_scored == second_scored


def test_events_use_fixture_timestamps_not_wall_clock(tmp_path: Path) -> None:
    result, _ = run_fixture(load_fixture(FIXTURE), _db_url(tmp_path, "t.db"))
    first_active = next(e for e in result.events if e["condition_state"] == "active")
    assert first_active["timestamp"] == 6.8  # entered at 4.8 s, 2 s dwell
    assert first_active["actor"] == "B"


def test_exit_clears_after_track_expiry(tmp_path: Path) -> None:
    """Regression: an expired track must still clear its zone condition."""
    result, _ = run_fixture(load_fixture(FIXTURE), _db_url(tmp_path, "exit.db"))
    last_e = [e for e in result.events if e["actor"] == "E"][-1]
    assert last_e["condition_state"] == "ended"
    assert last_e["timestamp"] > 28.0  # after the person left at 28.0 s


def test_score_reports_unexpected_and_missing(tmp_path: Path) -> None:
    result, _ = run_fixture(load_fixture(FIXTURE), _db_url(tmp_path, "s.db"))
    expected = [
        {
            "actor": "A",
            "zone_id": "zone-a",
            "condition_states": ["active"],
            "confirmed": True,
        },
        {
            "actor": "Z",
            "zone_id": "zone-a",
            "condition_states": ["ended"],
            "confirmed": False,
        },
    ]
    rows = score(expected, result)
    statuses = {(r["actor"], r["status"]) for r in rows}
    assert ("A", "FAIL") in statuses
    assert ("Z", "FAIL") in statuses
    assert ("E", "UNEXPECTED") in statuses


def test_run_creates_fresh_database_each_time(tmp_path: Path) -> None:
    url = _db_url(tmp_path, "fresh.db")
    run = ReplayRun(
        url,
        "cam",
        [{"zone_id": "z", "polygon": [[0, 0], [10, 0], [10, 10]]}],
        confirmation_seconds=2.0,
        exit_confirmation_seconds=1.0,
    )
    run.process(replay.ReplayFrame(0, 0.0, [Detection("person", 0.9, 1, 1, 9, 9)], actors=["X"]))
    run.finish()
    again = ReplayRun(
        url,
        "cam",
        [{"zone_id": "z", "polygon": [[0, 0], [10, 0], [10, 10]]}],
        confirmation_seconds=2.0,
        exit_confirmation_seconds=1.0,
    ).finish()
    assert again.incidents == []
    assert again.events == []


def test_main_writes_report_and_json(tmp_path: Path) -> None:
    report = tmp_path / "report.md"
    out = tmp_path / "out.json"
    code = replay.main(
        [
            "--fixture",
            str(FIXTURE),
            "--db",
            str(tmp_path / "cli.db"),
            "--report",
            str(report),
            "--json",
            str(out),
        ]
    )
    assert code == 0
    assert "6/6 expected incidents matched" in report.read_text(encoding="utf-8")
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["frame_count"] == 340


def test_main_returns_nonzero_when_expectations_fail(tmp_path: Path) -> None:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    fixture["expected_incidents"][0]["condition_states"] = ["active"]
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(fixture), encoding="utf-8")
    code = replay.main(["--fixture", str(bad), "--db", str(tmp_path / "bad.db")])
    assert code == 1


def test_expired_track_is_evaluated_as_outside() -> None:
    zone = SimpleNamespace(
        id="z1",
        zone_id="z1",
        name="Zone",
        polygon_json=json.dumps([[0, 0], [100, 0], [100, 100], [0, 100]]),
        severity="high",
        confirmation_duration_seconds=2.0,
    )
    evaluator = ZoneRuleEvaluator(
        "cam", [zone], confirmation_seconds=0.0, exit_confirmation_seconds=0.0
    )
    tracker = CameraTracker("cam", "s", gap_seconds=1.0)
    inside = [Detection("person", 0.9, 40, 40, 60, 90)]
    evaluator.evaluate(tracker.update(inside, frame_time=0.0), frame_time=0.0)
    states = []
    for step in range(1, 30):
        now = step * 0.1
        tracks = tracker.update([], frame_time=now)
        states += [c["condition_state"] for c in evaluator.evaluate(tracks, frame_time=now)]
    assert states[-1] == "ended"
