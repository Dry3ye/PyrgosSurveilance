"""Durable event store with a tamper-evident audit chain.

The compliance position in ``docs/05`` rests on two claims that must survive a dispute: *what was
recorded*, and *who changed it, when*. A log that can be silently edited supports neither. So the
audit trail here is a hash chain: each entry commits to the hash of the one before it, and
verification is a single pass.

This is **tamper-evident, not tamper-proof**. Someone with write access to the file can rewrite
the whole chain consistently; what they cannot do is change one row and leave the rest intact.
Real deployments put the head hash somewhere else (a second host, a notary, a customer's
receipt log) on a schedule. Say that out loud to a customer rather than implying more.

Standard library only: sqlite3 ships with Python, and an edge node should not need a database
service to be installed.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from dataclasses import dataclass
from typing import Any, Iterable, Iterator

from .model import Event, EventStatus, Severity, Suppressed

SCHEMA_VERSION = 1

GENESIS = "0" * 64

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id       TEXT PRIMARY KEY,
    started_ts   REAL NOT NULL,
    ended_ts     REAL,
    site_id      TEXT NOT NULL,
    ruleset_hash TEXT NOT NULL,
    model_version TEXT NOT NULL,
    scenario     TEXT NOT NULL DEFAULT '',
    camera_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS events (
    event_id     TEXT NOT NULL,
    run_id       TEXT NOT NULL DEFAULT '',
    rule_id      TEXT NOT NULL,
    rule_version INTEGER NOT NULL,
    camera_id    TEXT NOT NULL,
    zone         TEXT,
    track_id     TEXT,
    severity     TEXT NOT NULL,
    basis        TEXT NOT NULL,
    description  TEXT NOT NULL,
    ts           REAL NOT NULL,
    confirmed_ts REAL NOT NULL,
    last_seen_ts REAL NOT NULL,
    confidence   REAL NOT NULL,
    status       TEXT NOT NULL,
    escalated    INTEGER NOT NULL DEFAULT 0,
    dismiss_reason TEXT,
    observability TEXT NOT NULL DEFAULT '{}',
    evidence     TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (run_id, event_id)
);

CREATE TABLE IF NOT EXISTS audit (
    seq       INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id  TEXT NOT NULL,
    event_id  TEXT,
    ts        REAL NOT NULL,
    actor     TEXT NOT NULL,
    action    TEXT NOT NULL,
    detail    TEXT NOT NULL DEFAULT '',
    prev_hash TEXT NOT NULL,
    hash      TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS suppressed (
    run_id      TEXT NOT NULL,
    camera_id   TEXT NOT NULL,
    rule_id     TEXT NOT NULL,
    reason      TEXT NOT NULL,
    count       INTEGER NOT NULL,
    PRIMARY KEY (run_id, camera_id, rule_id, reason)
);

CREATE TABLE IF NOT EXISTS coverage (
    run_id       TEXT NOT NULL,
    camera_id    TEXT NOT NULL,
    classifiable INTEGER NOT NULL,
    total        INTEGER NOT NULL,
    PRIMARY KEY (run_id, camera_id)
);

CREATE INDEX IF NOT EXISTS idx_events_ts ON events (ts);
CREATE INDEX IF NOT EXISTS idx_events_status ON events (status);
CREATE INDEX IF NOT EXISTS idx_audit_event ON audit (event_id);
"""


class StoreError(RuntimeError):
    pass


def content_hash(payload: dict[str, Any]) -> str:
    """Stable hash of an audit entry's content plus its predecessor."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def ruleset_hash(rules) -> str:
    """Fingerprint the rule set so an event can be tied to the exact policy in force."""
    items = [
        {
            "id": r.id,
            "version": r.version,
            "kind": r.kind,
            "severity": r.severity.value,
            "basis": r.basis,
            "zone_class": r.zone_class,
            "attribute": r.attribute,
            "persistence_s": r.persistence_s,
            "min_frames": r.min_frames,
            "max_gap_s": r.max_gap_s,
            "cooldown_s": r.cooldown_s,
            "max_distance_m": r.max_distance_m,
            "max_sigma_m": r.max_sigma_m,
            "enabled": r.enabled,
        }
        for r in sorted(rules, key=lambda r: r.id)
    ]
    return content_hash({"rules": items})[:16]


@dataclass
class VerifyReport:
    entries: int
    head_hash: str
    problems: list[str]

    @property
    def ok(self) -> bool:
        return not self.problems


class EventStore:
    """SQLite-backed event, audit and coverage store.

    Use as a context manager; every write is committed immediately, because the point of the
    store is to survive the process that wrote it.
    """

    def __init__(self, path: str = ":memory:"):
        self.path = path
        if path != ":memory:":
            parent = os.path.dirname(os.path.abspath(path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self._conn = sqlite3.connect(path, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(_SCHEMA)
        with self._conn:
            self._conn.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
                ("schema_version", str(SCHEMA_VERSION)),
            )

    # -- lifecycle -----------------------------------------------------------------

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "EventStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- runs ----------------------------------------------------------------------

    def start_run(
        self,
        run_id: str,
        site_id: str,
        rules,
        model_version: str,
        started_ts: float,
        scenario: str = "",
        camera_count: int = 0,
    ) -> str:
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO runs"
                " (run_id, started_ts, site_id, ruleset_hash, model_version, scenario, camera_count)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    started_ts,
                    site_id,
                    ruleset_hash(rules),
                    model_version,
                    scenario,
                    camera_count,
                ),
            )
        return run_id

    def finish_run(self, run_id: str, ended_ts: float) -> None:
        with self._conn:
            self._conn.execute("UPDATE runs SET ended_ts = ? WHERE run_id = ?", (ended_ts, run_id))

    # -- audit chain ---------------------------------------------------------------

    def _head_hash(self) -> str:
        row = self._conn.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        return row["hash"] if row else GENESIS

    def _append_audit(
        self,
        *,
        event_id: str | None,
        ts: float,
        actor: str,
        action: str,
        detail: str = "",
    ) -> str:
        prev = self._head_hash()
        body = {
            "event_id": event_id,
            "ts": round(ts, 3),
            "actor": actor,
            "action": action,
            "detail": detail,
            "prev_hash": prev,
        }
        digest = content_hash(body)
        entry_id = digest[:16]
        with self._conn:
            self._conn.execute(
                "INSERT INTO audit (entry_id, event_id, ts, actor, action, detail, prev_hash, hash)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (entry_id, event_id, ts, actor, action, detail, prev, digest),
            )
        return digest

    def verify_chain(self) -> VerifyReport:
        prev = GENESIS
        problems: list[str] = []
        count = 0
        for row in self._conn.execute("SELECT * FROM audit ORDER BY seq ASC"):
            count += 1
            body = {
                "event_id": row["event_id"],
                "ts": round(row["ts"], 3),
                "actor": row["actor"],
                "action": row["action"],
                "detail": row["detail"],
                "prev_hash": prev,
            }
            expected = content_hash(body)
            if row["prev_hash"] != prev:
                problems.append(f"seq {row['seq']}: prev_hash does not match the chain")
            if row["hash"] != expected:
                problems.append(f"seq {row['seq']}: content does not match its hash")
            if row["entry_id"] != row["hash"][:16]:
                problems.append(f"seq {row['seq']}: entry_id does not match its hash")
            prev = row["hash"]
        return VerifyReport(entries=count, head_hash=prev, problems=problems)

    def head_hash(self) -> str:
        return self._head_hash()

    # -- events --------------------------------------------------------------------

    def append_event(self, event: Event, run_id: str | None = None) -> bool:
        """Insert an event and its creation audit entry atomically.

        The key is (run_id, event_id): an edge node restarts its counter every process, so the
        same ``EV-000001`` will appear in two runs. Keying on the run keeps replays idempotent
        without silently dropping the second run's first alert.

        Returns False if the event was already stored.
        """
        scope = run_id or ""
        existing = self._conn.execute(
            "SELECT 1 FROM events WHERE run_id = ? AND event_id = ?", (scope, event.event_id)
        ).fetchone()
        if existing:
            return False

        with self._conn:
            self._conn.execute(
                "INSERT INTO events (event_id, run_id, rule_id, rule_version, camera_id, zone,"
                " track_id, severity, basis, description, ts, confirmed_ts, last_seen_ts,"
                " confidence, status, escalated, dismiss_reason, observability, evidence)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    event.event_id,
                    scope,
                    event.rule_id,
                    event.rule_version,
                    event.camera_id,
                    event.zone,
                    event.track_id,
                    event.severity.value,
                    event.basis,
                    event.description,
                    event.ts,
                    event.confirmed_ts or event.ts,
                    event.last_seen_ts,
                    event.confidence,
                    event.status.value,
                    1 if event.escalated else 0,
                    event.dismiss_reason,
                    json.dumps(event.observability, sort_keys=True, default=str),
                    json.dumps(
                        {
                            "clip_pre_s": event.evidence.clip_pre_s,
                            "clip_post_s": event.evidence.clip_post_s,
                            "annotated": event.evidence.annotated,
                            "frame_ts": event.evidence.frame_ts,
                            "bbox": None
                            if event.evidence.bbox is None
                            else [
                                event.evidence.bbox.x1,
                                event.evidence.bbox.y1,
                                event.evidence.bbox.x2,
                                event.evidence.bbox.y2,
                            ],
                        },
                        sort_keys=True,
                    ),
                ),
            )
            self._append_audit(
                event_id=event.event_id,
                ts=event.ts,
                actor="engine",
                action="created",
                detail=event.rule_id,
            )
        return True

    def _locate(self, event_id: str, run_id: str | None) -> tuple[str, str]:
        if run_id is None:
            rows = self._conn.execute(
                "SELECT run_id, status FROM events WHERE event_id = ?", (event_id,)
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT run_id, status FROM events WHERE event_id = ? AND run_id = ?",
                (event_id, run_id),
            ).fetchall()
        if not rows:
            raise StoreError(f"unknown event {event_id}")
        if len(rows) > 1:
            raise StoreError(
                f"event id {event_id} exists in {len(rows)} runs; pass run_id to disambiguate"
            )
        return rows[0]["run_id"], rows[0]["status"]

    def record_disposition(
        self,
        event_id: str,
        *,
        actor: str,
        ts: float,
        action: str,
        detail: str = "",
        run_id: str | None = None,
    ) -> None:
        """Record a human decision. Only human actions may be written through this method.

        The engine may create and escalate; it may not acknowledge, action, close or dismiss.
        An alert that closes itself is a fiction, and the audit trail is the product.
        """
        if not actor or actor == "engine":
            raise StoreError("dispositions require a human actor")
        scope, status_now = self._locate(event_id, run_id)
        if status_now in (EventStatus.CLOSED.value, EventStatus.DISMISSED.value):
            raise StoreError(f"event {event_id} is already {status_now}")

        status = {
            "acknowledged": EventStatus.ACKNOWLEDGED,
            "action_taken": EventStatus.ACTIONED,
            "closed": EventStatus.CLOSED,
            "dismissed": EventStatus.DISMISSED,
        }.get(action)
        if status is None:
            raise StoreError(f"unknown disposition action {action!r}")

        with self._conn:
            if action == "dismissed":
                if not detail:
                    raise StoreError("a dismissal requires a reason code")
                self._conn.execute(
                    "UPDATE events SET status = ?, dismiss_reason = ?"
                    " WHERE run_id = ? AND event_id = ?",
                    (status.value, detail.split()[0], scope, event_id),
                )
            else:
                self._conn.execute(
                    "UPDATE events SET status = ? WHERE run_id = ? AND event_id = ?",
                    (status.value, scope, event_id),
                )
            self._append_audit(event_id=event_id, ts=ts, actor=actor, action=action, detail=detail)

    def record_escalation(
        self,
        event_id: str,
        *,
        ts: float,
        to: str = "site_safety",
        run_id: str | None = None,
    ) -> None:
        """The engine escalates an unacknowledged event. This is the one status change it owns."""
        scope, status = self._locate(event_id, run_id)
        if status in (EventStatus.CLOSED.value, EventStatus.DISMISSED.value):
            raise StoreError(f"event {event_id} is already {status}")
        with self._conn:
            self._conn.execute(
                "UPDATE events SET status = ?, escalated = 1 WHERE run_id = ? AND event_id = ?",
                (EventStatus.ESCALATED.value, scope, event_id),
            )
            self._append_audit(
                event_id=event_id, ts=ts, actor="engine", action="escalated", detail=to
            )

    def events(self) -> Iterator[dict[str, Any]]:
        for row in self._conn.execute("SELECT * FROM events ORDER BY ts ASC"):
            item = dict(row)
            item["observability"] = json.loads(item["observability"])
            item["evidence"] = json.loads(item["evidence"])
            item["severity"] = Severity(item["severity"]).value
            item["escalated"] = bool(item["escalated"])
            yield item

    def audit_trail(self, event_id: str | None = None) -> list[dict[str, Any]]:
        if event_id is None:
            rows = self._conn.execute("SELECT * FROM audit ORDER BY seq ASC")
        else:
            rows = self._conn.execute(
                "SELECT * FROM audit WHERE event_id = ? ORDER BY seq ASC", (event_id,)
            )
        return [dict(row) for row in rows]

    # -- coverage ------------------------------------------------------------------

    def record_suppressed(self, run_id: str, suppressed: Iterable[Suppressed]) -> None:
        """Persist *why* observations were declined, aggregated.

        This table is what makes the coverage report possible after the fact, and it is the
        evidence for the claim that the system abstains rather than guessing.
        """
        counts: dict[tuple[str, str, str], int] = {}
        for item in suppressed:
            key = (item.camera_id, item.rule_id, item.reason)
            counts[key] = counts.get(key, 0) + 1
        with self._conn:
            # Replace, not accumulate: re-persisting a run (a retry, a replay) must not double
            # its abstention counts, or the coverage report becomes fiction.
            self._conn.execute("DELETE FROM suppressed WHERE run_id = ?", (run_id,))
            for (camera_id, rule_id, reason), count in counts.items():
                self._conn.execute(
                    "INSERT INTO suppressed (run_id, camera_id, rule_id, reason, count)"
                    " VALUES (?, ?, ?, ?, ?)"
                    " ON CONFLICT (run_id, camera_id, rule_id, reason)"
                    " DO UPDATE SET count = excluded.count",
                    (run_id, camera_id, rule_id, reason, count),
                )

    def record_coverage(self, run_id: str, coverage: dict[str, dict[str, Any]]) -> None:
        """Persist the classifiable fraction per camera.

        The suppression table records how many observations were declined; this table records
        what they were declined out of. Without the denominator a coverage report cannot be
        produced after the fact, and 'we abstained 1,200 times' is not a measurement.
        """
        with self._conn:
            self._conn.execute("DELETE FROM coverage WHERE run_id = ?", (run_id,))
            for camera_id, report in coverage.items():
                self._conn.execute(
                    "INSERT INTO coverage (run_id, camera_id, classifiable, total) VALUES (?, ?, ?, ?)"
                    " ON CONFLICT (run_id, camera_id) DO UPDATE SET"
                    " classifiable = excluded.classifiable, total = excluded.total",
                    (
                        run_id,
                        str(camera_id),
                        int(report.get("classifiable") or 0),
                        int(report.get("total") or 0),
                    ),
                )

    def coverage(self, run_id: str | None = None) -> list[dict[str, Any]]:
        if run_id is None:
            rows = self._conn.execute(
                "SELECT camera_id, SUM(classifiable) AS classifiable, SUM(total) AS total"
                " FROM coverage GROUP BY camera_id ORDER BY camera_id"
            )
        else:
            rows = self._conn.execute(
                "SELECT camera_id, classifiable, total FROM coverage WHERE run_id = ?"
                " ORDER BY camera_id",
                (run_id,),
            )
        return [dict(row) for row in rows]

    def suppression_summary(self, run_id: str | None = None) -> list[dict[str, Any]]:
        query = (
            "SELECT camera_id, rule_id, reason, SUM(count) AS count FROM suppressed"
            " {where} GROUP BY camera_id, rule_id, reason ORDER BY count DESC"
        )
        if run_id is None:
            rows = self._conn.execute(query.format(where=""), ())
        else:
            rows = self._conn.execute(query.format(where="WHERE run_id = ?"), (run_id,))
        return [dict(row) for row in rows]

    # -- retention -----------------------------------------------------------------

    def purge_before(self, cutoff_ts: float, *, actor: str, now_ts: float) -> int:
        """Delete events older than the retention cutoff, and record that you did.

        Retention is a legal obligation (see docs/05 section 6), so the deletion is itself an
        audited event. Deleting rows from ``events`` leaves the chain intact because the audit
        table is append-only.
        """
        if not actor or actor == "engine":
            raise StoreError("purges require a human actor")
        stale = [
            row["event_id"]
            for row in self._conn.execute(
                "SELECT event_id FROM events WHERE ts < ? AND status IN (?, ?)",
                (cutoff_ts, EventStatus.CLOSED.value, EventStatus.DISMISSED.value),
            )
        ]
        with self._conn:
            for event_id in stale:
                self._conn.execute("DELETE FROM events WHERE event_id = ?", (event_id,))
            self._append_audit(
                event_id=None,
                ts=now_ts,
                actor=actor,
                action="retention_purge",
                detail=f"{len(stale)} events older than {cutoff_ts:.0f}",
            )
        return len(stale)

    # -- reporting -----------------------------------------------------------------

    def stats(self) -> dict[str, Any]:
        def scalar(query: str, *params: object) -> Any:
            row = self._conn.execute(query, params).fetchone()
            return row[0] if row else 0

        by_severity = {
            row["severity"]: row["n"]
            for row in self._conn.execute(
                "SELECT severity, COUNT(*) AS n FROM events GROUP BY severity"
            )
        }
        by_status = {
            row["status"]: row["n"]
            for row in self._conn.execute("SELECT status, COUNT(*) AS n FROM events GROUP BY status")
        }
        return {
            "schema_version": scalar("SELECT value FROM meta WHERE key = 'schema_version'"),
            "events": scalar("SELECT COUNT(*) FROM events"),
            "audit_entries": scalar("SELECT COUNT(*) FROM audit"),
            "runs": scalar("SELECT COUNT(*) FROM runs"),
            "coverage_rows": scalar("SELECT COUNT(*) FROM coverage"),
            "undispositioned": scalar(
                "SELECT COUNT(*) FROM events WHERE status = ?", EventStatus.OPEN.value
            ),
            "by_severity": by_severity,
            "by_status": by_status,
            "head_hash": self._head_hash(),
        }
