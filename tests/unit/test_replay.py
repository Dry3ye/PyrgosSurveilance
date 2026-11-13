"""Deterministic replay: lifecycle, resolution invariance, and outage handling."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from app.models.detector import Detection
from app.services import replay
from app.services.replay import (
    ReplayFrame,
    ReplayRun,
    load_fixture,
    run_fixture,
    scaled_fixture,
    score,
)
from app.services.rules import ZoneRuleEvaluator
from app.services.tracking import CameraTracker

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "replay" / "zone_lifecycle.json"
LIFECYCLE = ["pending_confirmation", "active", "pending_clearance", "ended"]


def _db_url(tmp_path: Path, name: str) -> str:
    return f"sqlite:///{(tmp_path / name).as_posix()}"


def _fixture() -> dict[str, Any]:
    return load_fixture(FIXTURE)


def _state_timeline(events: list[dict[str, Any]], actor: str, zone: str) -> list[tuple[float, str]]:
    return [
        (e["timestamp"], e["condition_state"])
        for e in events
        if e["actor"] == actor and e["zone_id"] == zone
    ]


def _dwell(timeline: list[tuple[float, str]], start: str, end: str) -> float:
    t_start = next(t for t, s in timeline if s == start)
    t_end = next(t for t, s in timeline if s == end)
    return round(t_end - t_start, 3)


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------
def test_fixture_matches_every_expectation(tmp_path: Path) -> None:
    fixture = _fixture()
    _, scored = run_fixture(fixture, _db_url(tmp_path, "a.db"))
    assert [row["status"] for row in scored] == ["PASS"] * len(fixture["expected_incidents"])


def test_fixture_persists_one_incident_per_visit(tmp_path: Path) -> None:
    result, _ = run_fixture(_fixture(), _db_url(tmp_path, "inc.db"))
    keys = [(i["actor"], i["zone_id"]) for i in result.incidents]
    # 10 expectations: L has two visits (before and after the outage), E has two zones.
    assert len(result.incidents) == 10
    assert keys.count(("L", "zone-a")) == 2
    brief = next(i for i in result.incidents if i["actor"] == "A")
    assert brief["confirmed"] is False
    assert brief["condition_state"] == "ended"


def test_fixture_tracking_has_no_id_switches(tmp_path: Path) -> None:
    result, _ = run_fixture(_fixture(), _db_url(tmp_path, "ids.db"))
    assert result.actor_track_ids["A"] == ["replay-fixture-cam:replay1:1"]
    assert result.actor_track_ids["E"] == ["replay-fixture-cam:replay1:5"]
    # L is re-tracked after the outage, so it has two track ids.
    assert len(result.actor_track_ids["L"]) == 2


def test_repeated_runs_are_identical(tmp_path: Path) -> None:
    fixture = _fixture()
    first, first_scored = run_fixture(fixture, _db_url(tmp_path, "run1.db"))
    second, second_scored = run_fixture(fixture, _db_url(tmp_path, "run2.db"))
    assert first.events == second.events
    assert first.actor_track_ids == second.actor_track_ids
    assert first_scored == second_scored


def test_events_use_fixture_timestamps_not_wall_clock(tmp_path: Path) -> None:
    result, _ = run_fixture(_fixture(), _db_url(tmp_path, "t.db"))
    timeline = _state_timeline(result.events, "B", "zone-a")
    # B enters at 4.0 s and is confirmed after 2 s of dwell.
    assert _dwell(timeline, "pending_confirmation", "active") == 2.0


def test_exit_clears_after_track_expiry(tmp_path: Path) -> None:
    """Regression: an expired track must still clear its zone condition."""
    result, _ = run_fixture(_fixture(), _db_url(tmp_path, "exit.db"))
    timeline = _state_timeline(result.events, "K", "zone-a")
    assert timeline[-1][1] == "ended"


# ---------------------------------------------------------------------------
# Resolution invariance
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("factor", [2.0, 0.5])
def test_resolution_change_gives_identical_transitions_and_dwell(
    tmp_path: Path, factor: float
) -> None:
    base = _fixture()
    base_result, base_scored = run_fixture(base, _db_url(tmp_path, "base.db"))
    scaled = scaled_fixture(base, factor)
    assert scaled["frame_width"] == round(640 * factor)
    result, scored = run_fixture(scaled, _db_url(tmp_path, "scaled.db"))

    assert [r["status"] for r in scored] == [r["status"] for r in base_scored]
    assert [
        (e["timestamp"], e["actor"], e["zone_id"], e["condition_state"]) for e in result.events
    ] == [
        (e["timestamp"], e["actor"], e["zone_id"], e["condition_state"]) for e in base_result.events
    ]
    for actor, zone in [("B", "zone-a"), ("C", "zone-a"), ("E", "zone-b"), ("K", "zone-a")]:
        assert _dwell(
            _state_timeline(result.events, actor, zone), "pending_confirmation", "active"
        ) == (
            _dwell(
                _state_timeline(base_result.events, actor, zone), "pending_confirmation", "active"
            )
        )


def test_zone_polygons_are_not_scaled(tmp_path: Path) -> None:
    scaled = scaled_fixture(_fixture(), 2.0)
    assert scaled["zones"] == _fixture()["zones"]


def test_uncalibrated_zones_produce_no_decisions(tmp_path: Path) -> None:
    fixture = _fixture()
    for zone in fixture["zones"]:
        zone.pop("reference")
    result, _ = run_fixture(fixture, _db_url(tmp_path, "legacy.db"))
    assert result.events == []
    assert result.incidents == []
    assert {i["reason"] for i in result.zone_issues} == {"uncalibrated"}


def test_incompatible_framing_produces_zero_decisions(tmp_path: Path) -> None:
    """A 4:3 frame cannot be evaluated against a 16:9 reference."""
    fixture = _fixture()
    fixture["frame_height"] = 480
    result, _ = run_fixture(fixture, _db_url(tmp_path, "aspect.db"))
    assert result.events == []
    assert result.incidents == []
    assert {i["reason"] for i in result.zone_issues} == {"aspect_mismatch"}


# ---------------------------------------------------------------------------
# Outage versus healthy exit
# ---------------------------------------------------------------------------
def test_outage_during_active_is_interrupted_not_exited(tmp_path: Path) -> None:
    result, _ = run_fixture(_fixture(), _db_url(tmp_path, "outage.db"))
    first_visit = next(i for i in result.incidents if i["actor"] == "L")
    assert first_visit["condition_state"] == "observation_unavailable"
    assert first_visit["confirmed"] is True
    assert len(first_visit["coverage_gaps"]) == 1
    assert first_visit["coverage_gaps"][0]["reason"] == "observation_gap"


def test_outage_never_emits_a_confirmed_exit(tmp_path: Path) -> None:
    result, _ = run_fixture(_fixture(), _db_url(tmp_path, "noexit.db"))
    l_timeline = _state_timeline(result.events, "L", "zone-a")
    first_states = [s for t, s in l_timeline if t < 60.0]
    assert "pending_clearance" not in first_states
    assert "ended" not in first_states
    assert first_states[-1] == "observation_unavailable"


def test_healthy_exit_is_distinct_from_outage(tmp_path: Path) -> None:
    result, _ = run_fixture(_fixture(), _db_url(tmp_path, "distinct.db"))
    k = next(i for i in result.incidents if i["actor"] == "K")
    l_first = next(i for i in result.incidents if i["actor"] == "L")
    assert k["condition_state"] == "ended"
    assert k["coverage_gaps"] == []
    assert l_first["condition_state"] == "observation_unavailable"
    assert l_first["coverage_gaps"] != []


def test_unconfirmed_dwell_is_discarded_on_outage(tmp_path: Path) -> None:
    result, _ = run_fixture(_fixture(), _db_url(tmp_path, "m.db"))
    m = next(i for i in result.incidents if i["actor"] == "M")
    assert m["confirmed"] is False
    assert m["condition_state"] == "observation_unavailable"
    assert len(m["coverage_gaps"]) == 1


def test_recovery_after_outage_starts_new_tracking_session(tmp_path: Path) -> None:
    """Regression: a track must not survive a gap longer than the configured maximum."""
    result, _ = run_fixture(_fixture(), _db_url(tmp_path, "newsession.db"))
    before = [e for e in result.events if e["actor"] == "L" and e["timestamp"] < 60.0]
    after = [e for e in result.events if e["actor"] == "L" and e["timestamp"] >= 61.0]
    assert after[0]["condition_state"] == "pending_confirmation"
    assert after[0]["timestamp"] == 61.0
    assert after[0]["track_id"] != before[0]["track_id"]


def test_gap_within_tolerance_keeps_tracking(tmp_path: Path) -> None:
    """A dropout shorter than max_gap_seconds must not interrupt anything."""
    fixture = _fixture()
    fixture["max_gap_seconds"] = 5.0  # the 3 s outage is now tolerated
    result, scored = run_fixture(fixture, _db_url(tmp_path, "tolerant.db"))
    l_rows = [r for r in scored if r["actor"] == "L"]
    assert all(r["observed_gaps"] == 0 for r in l_rows)
    assert not any(e["condition_state"] == "observation_unavailable" for e in result.events)


# ---------------------------------------------------------------------------
# Scoring and isolation
# ---------------------------------------------------------------------------
def test_score_reports_unexpected_and_missing(tmp_path: Path) -> None:
    result, _ = run_fixture(_fixture(), _db_url(tmp_path, "s.db"))
    expected = [
        {"actor": "A", "zone_id": "zone-a", "condition_states": ["active"], "confirmed": True},
        {"actor": "Z", "zone_id": "zone-a", "condition_states": ["ended"], "confirmed": False},
    ]
    rows = score(expected, result)
    statuses = {(r["actor"], r["status"]) for r in rows}
    assert ("A", "FAIL") in statuses
    assert ("Z", "FAIL") in statuses
    assert ("K", "UNEXPECTED") in statuses


def test_run_creates_fresh_database_each_time(tmp_path: Path) -> None:
    url = _db_url(tmp_path, "fresh.db")
    zones = [
        {
            "zone_id": "z",
            "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]],
            "reference": {"width": 10, "height": 10},
        }
    ]

    def make() -> ReplayRun:
        return ReplayRun(
            url,
            "cam",
            zones,
            confirmation_seconds=2.0,
            exit_confirmation_seconds=1.0,
            max_gap_seconds=1.0,
        )

    run = make()
    run.process(ReplayFrame(0, 0.0, [Detection("person", 0.9, 1, 1, 9, 9)], 10, 10, actors=["X"]))
    run.finish()
    again = make().finish()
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
    assert "10/10 expected incidents matched" in report.read_text(encoding="utf-8")
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["frame_count"] == 756


def test_main_returns_nonzero_when_expectations_fail(tmp_path: Path) -> None:
    fixture = copy.deepcopy(_fixture())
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
