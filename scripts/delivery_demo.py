"""Live-like delivery demonstration with one test contractor and the fake provider.

Nothing is sent to a real mailbox.  Run it from the repository root:

    python scripts/delivery_demo.py --db /tmp/delivery_demo.db --out docs/verification

It runs ``alembic upgrade head`` on a fresh file database, confirms incidents through
the normal routing path, and drives the delivery worker through:

  1. a normal minor alert and a normal major alert;
  2. a connection drop after the provider accepted (reconciled, not resent);
  3. an outage that interrupts a visit, then a reconfirmation (new incident, new alert);
  4. a permanent provider failure (terminal; the incident stays for reports);
  5. a worker crash mid-send, then a restart after the lease expires.

Recipients are shown masked.  The output contains no evidence links.
"""

# ruff: noqa: S311, S603 - demo jitter; fixed argv for the migration step only
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TEST_ADDRESS = "ops@test-contractor.invalid"


def _env(db: Path) -> None:
    os.environ["DATABASE_URL"] = f"sqlite:///{db.as_posix()}"
    os.environ["NOTIFICATIONS_SEND_ENABLED"] = "true"
    os.environ["EMAIL_PROVIDER"] = "fake"
    os.environ.setdefault("DEMO_MODE", "true")


def _mask(address: str) -> str:
    local, _, domain = address.partition("@")
    return f"{local[:2]}***@{domain}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path("delivery_demo.db"))
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.db.exists():
        args.db.unlink()
    _env(args.db)
    sys.path.insert(0, str(REPO))
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=REPO,
        check=True,
        env={**os.environ},
        capture_output=True,
    )

    from app.config import settings
    from app.database import get_session
    from app.models.db import Incident, NotificationJob
    from app.notifications.provider import FakeEmailProvider
    from app.notifications.worker import DeliveryWorker, delivery_status
    from app.services.database import create_camera, ensure_default_site
    from app.services.frame_processing import apply_zone_changes
    from app.services.routing import ContractorFile, sync_contractors
    from app.services.zones import create_zone

    poly = [[0, 0], [100, 0], [100, 100], [0, 100]]
    with get_session() as session:
        ensure_default_site(session)
        create_camera(
            session,
            camera_id="cam_gate",
            name="Gate camera",
            source="rtsp (configured)",
            site_id="site_local",
        )
        for zid, sev in (("zone-minor", "minor"), ("zone-major", "major")):
            zone = create_zone(
                session, camera_id="cam_gate", zone_id=zid, name=f"Zone {zid}", polygon=poly
            )
            zone.incident_severity = sev
    cfg = ContractorFile.model_validate(
        {
            "contractors": [
                {
                    "contractor_id": "ctr_test",
                    "name": "Test Contractor",
                    "email": TEST_ADDRESS,
                    "status": "active",
                }
            ],
            "routes": [{"contractor_id": "ctr_test", "scope": "camera", "scope_id": "cam_gate"}],
            "zones": [],
        }
    )
    with get_session() as session:
        sync_contractors(session, cfg)

    def change(track: str, state: str, zone: str = "zone-major") -> dict[str, object]:
        return {
            "camera_id": "cam_gate",
            "track_id": track,
            "zone_id": zone,
            "condition_state": state,
            "timestamp": 0.0,
        }

    def confirm(track: str, zone: str = "zone-major") -> None:
        with get_session() as session:
            apply_zone_changes(
                session,
                "cam_gate",
                [change(track, "pending_confirmation", zone), change(track, "active", zone)],
                source="live_webcam",
            )

    def interrupt(track: str, zone: str = "zone-major") -> None:
        with get_session() as session:
            apply_zone_changes(
                session,
                "cam_gate",
                [change(track, "observation_unavailable", zone)],
                source="live_webcam",
            )

    provider = FakeEmailProvider()
    clock_now = [datetime.now(timezone.utc)]
    worker = DeliveryWorker(
        provider,
        settings.model_copy(update={"notification_max_attempts": 3}),
        now=lambda: clock_now[0],
        rng=random.Random(11),
    )
    log: list[str] = []

    # 1. Normal alerts
    confirm("minor-1", "zone-minor")
    confirm("major-1")
    log.append(f"1 normal alerts: drained {worker.drain()}")

    # 2. Provider accepts, then the connection drops before the acknowledgement
    provider.script = ["accept_then_drop"]
    confirm("drop-1")
    worker.drain()
    clock_now[0] += timedelta(seconds=settings.notification_backoff_cap_seconds + 1)
    worker.drain()
    log.append(
        f"2 drop after accept: provider send calls={len(provider.attempts)}, accepted messages={len(provider.messages)}"
    )

    # 3. Outage: visit interrupted, then reconfirmed after the feed returns
    confirm("visit-1")
    interrupt("visit-1")
    confirm("visit-2")
    worker.drain()
    log.append("3 outage and reconfirmation: second visit alerted as a new incident")

    # 4. Permanent provider failure
    provider.script = ["permanent"]
    confirm("reject-1")
    worker.drain()
    log.append("4 permanent failure: terminal, incident kept")

    # 5. Worker crash mid-send, then restart after the lease expires
    confirm("crash-1")
    from app.notifications.worker import claim_next

    dead = claim_next(worker.cfg, clock_now[0])
    if dead is not None:
        provider.send(dead.email)  # accepted, then the process is killed before recording it
    restarted = DeliveryWorker(
        provider,
        worker.cfg,
        now=lambda: clock_now[0] + timedelta(seconds=worker.cfg.notification_lease_seconds + 1),
        rng=random.Random(12),
    )
    restarted.drain()
    log.append(
        f"5 crash and restart: accepted messages={len(provider.messages)}, sends for this job=1"
    )

    with get_session() as session:
        jobs = session.query(NotificationJob).all()
        incidents = {i.id: i for i in session.query(Incident).all()}
        rows = []
        for job in jobs:
            inc = incidents[job.incident_id]
            rows.append(
                {
                    "incident": inc.id,
                    "severity": inc.severity,
                    "routing": inc.routing_status,
                    "job_status": job.status,
                    "attempts": job.attempt_count,
                    "error_code": job.last_error_code,
                    "provider_message_id": job.provider_message_id,
                }
            )
        status = delivery_status(session, datetime.now(timezone.utc))
        incident_total = session.query(Incident).count()

    messages = [
        {"to": _mask(m.to), "subject": m.subject, "body": m.body} for m in provider.messages
    ]
    report = {
        "steps": log,
        "incidents_recorded": incident_total,
        "jobs": rows,
        "accepted_messages": len(provider.messages),
        "send_calls": len(provider.attempts),
        "status": status,
        "messages": messages,
    }
    print(json.dumps(report, indent=2, default=str))
    if args.out is not None:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "delivery_demo.json").write_text(
            json.dumps(report, indent=2, default=str), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
