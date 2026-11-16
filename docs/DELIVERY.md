# Delivery worker (Phase 3B)

Status: built and tested with the fake provider only. **Real sending is off.** No real provider
is implemented yet. Email is the v1 channel, behind `app/notifications/provider.py`.

## Configuration (placeholders)

Set these in deployment configuration, not in code. Values below are placeholders.

```
NOTIFICATIONS_SEND_ENABLED=false        # master switch; keep false until routes and recipients are checked
NOTIFICATIONS_RTSP_ENABLED=false        # RTSP-origin alerts stay held (see docs/RTSP.md)
EMAIL_PROVIDER=none                     # none | fake.  A real provider needs its own deployment setting.
CONTRACTOR_CONFIG_PATH=/etc/pyrgos/contractors.toml   # placeholder path; see docs/examples/contractors.example.toml
NOTIFICATION_LEASE_SECONDS=120          # must be more than 2 x NOTIFICATION_SEND_TIMEOUT_SECONDS
NOTIFICATION_SEND_TIMEOUT_SECONDS=20
NOTIFICATION_MAX_ATTEMPTS=6
NOTIFICATION_BACKOFF_BASE_SECONDS=30
NOTIFICATION_BACKOFF_CAP_SECONDS=3600
NOTIFICATION_POLL_SECONDS=5
REPORTING_TIMEZONE=Africa/Johannesburg
```

## Migration

```
alembic upgrade head        # adds notification_jobs.delivered_at, bounced_at, and worker_heartbeats
```

Revision `7d4a9e2b6c10` is additive. It skips columns or tables that already exist. Downgrade
drops only the new columns and table. Existing jobs and incidents keep their state.

## Run, stop, inspect

```
python -m app.notifications.worker run        # one process; SIGTERM or SIGINT stops it cleanly
python -m app.notifications.worker status     # queue depth, oldest pending age, failures, routing, heartbeat
python -m app.notifications.worker retry JOB_ID   # requeue one terminally failed job
```

Run exactly one worker per host and SQLite volume. The worker exits without finishing in-flight
sends. The unfinished job's lease expires, and the next claim reconciles before any resend.

## Job states

| Status | Meaning |
|---|---|
| `held` | Not sent yet. `hold_reason`: `sending_disabled`, `rtsp_delivery_disabled`, `contractor_disabled`, or `no_recipient`. Released automatically when the reason clears. |
| `queued` | Eligible. |
| `in_progress` | Claimed with a lease and token. |
| `retry_wait` | Transient failure. Retried after bounded, jittered backoff. |
| `accepted` | Provider accepted the message. This is not inbox delivery. |
| `failed` | Terminal: permanent refusal, retries exhausted, or ambiguous with no reconciliation. Needs explicit `retry`. |

`delivered_at` and `bounced_at` are set only by provider events (`record_provider_event`). They
are never set by an accepted send.

## Safety rules

- **Claims.** A single conditional update sets a random token and a lease expiry. Only the current
  token holder can complete a job. A stale completion updates nothing and is logged as discarded.
- **Restart.** A job abandoned by a dead worker is reclaimed after its lease expires and is marked
  ambiguous, so it reconciles before any resend.
- **Short transactions.** The provider call runs with no transaction open. A slow provider does
  not block capture or change incident counts (tested).
- **Timeouts.** A send that does not return within `NOTIFICATION_SEND_TIMEOUT_SECONDS` is treated as
  ambiguous. The thread may still finish later.
- **Recipients.** The address is read from the contractor record at claim time. Changing it applies
  to the next send. A disabled contractor is not claimed; its jobs stay held.
- **Logs.** Routine logs carry job id, outcome, attempt, and error code. They never carry addresses,
  links, or provider error text.

## Provider idempotency and the duplicate limit

Each send uses the job id as its idempotency key.

- Providers with reconciliation (`supports_reconcile = True`): before any resend after an
  ambiguous outcome, the worker asks the provider whether a message with that key was accepted. If
  so, it records the accepted message and does not send again.
- Providers without reconciliation: an ambiguous outcome fails the job (`ambiguous_outcome`) and
  nothing is resent. An operator decides whether to requeue. That can duplicate an email if the
  first send was in fact accepted.
- The fake provider supports reconciliation. A real provider must be checked for both behaviours
  before real sending is enabled. Record the result in the deployment notes.

## Synthetic examples (from `scripts/delivery_demo.py`, fake provider)

Recipient masked in the demo output. Full output: `docs/verification/delivery_demo.json`.

Minor alert:

```
Subject: [MINOR] Incident inc_2547e8caa82442f69429f016349ceccc at Local Site, Zone zone-minor

Severity: MINOR
Incident reference: inc_2547e8caa82442f69429f016349ceccc
Site: Local Site
Camera: Gate camera
Zone: Zone zone-minor
Confirmed (local time): 2026-11-16 10:25:05 SAST
Outcome at send time: Active at time of alert

This is an automatic alert from Pyrgos. No reply is expected.
```

Major alert, after an outage (outcome as known at send time):

```
Subject: [MAJOR] Incident inc_ca8b949dfd7e44e0a8ed5ed97fffdd78 at Local Site, Zone zone-major

Severity: MAJOR
Incident reference: inc_ca8b949dfd7e44e0a8ed5ed97fffdd78
Site: Local Site
Camera: Gate camera
Zone: Zone zone-major
Confirmed (local time): 2026-11-16 10:25:05 SAST
Outcome at send time: Active at time of alert

This is an automatic alert from Pyrgos. No reply is expected.
```

## Demonstration

`python scripts/delivery_demo.py --db delivery_demo.db --out docs/verification` runs the migrations
on a fresh file database and then:

1. two normal alerts (minor and major);
2. a connection drop after the provider accepted: reconciled, not resent;
3. an outage that interrupts a visit, then a reconfirmation: a new incident and alert;
4. a permanent provider failure: terminal, incident kept;
5. a worker crash mid-send, then a restart after the lease: no duplicate.

Last run: 6 incidents recorded, 6 accepted messages, 7 provider send calls (the crash job reconciled
without a second send), 1 terminal failure, queue empty.

## Not done yet

- Real email provider and its reconciliation behaviour.
- RTSP gap (a) is not closed. See `docs/verification/rtsp_pyav_spike/README.md`.
- Evidence links: none exist yet, so none are included.
- Weekly and monthly reports (Phase 3C).
