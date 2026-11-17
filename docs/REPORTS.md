# Contractor reports (Phase 3C)

Status: artifact generation, catch-up, scheduling, and report email delivery are implemented.
Sending is off by default. It uses the same `NOTIFICATIONS_SEND_ENABLED` switch and the same
email provider interface as incident alerts. Only the fake provider is in this repo. Real
sending needs a provider, recipients, and deployment settings, and it stays off until those
are set and the provider's retry and duplicate-send behaviour is confirmed (`docs/DELIVERY.md`).

## What a report contains

One report per contractor, per period, per revision.

- Weekly: local Monday 00:00 to the next Monday 00:00 (half-open).
- Monthly: local 1st 00:00 to the next 1st 00:00 (half-open).
- Timezone `Africa/Johannesburg` by default (`REPORTING_TIMEZONE`).
- An incident counts once, by `confirmed_at` in the period and by its frozen `contractor_id`.
  An incident that crosses a boundary belongs to the period where it was confirmed.
- Unrouted incidents appear in no contractor report.
- Each row shows the outcome at read time: `confirmed exit`, `active at generation`, or
  `observation unavailable` (with the interruption reason and observed seconds). It also shows
  the alert status. That status never removes a row.
- `snapshot_utc` on each row is the time the outcomes were read.
- A zero-incident period produces a report that says so.
- CSV is UTF-8 with a header row. Text cells starting with `= + - @`, tab, or CR get an
  apostrophe prefix.

## Configuration (placeholders)

```
REPORT_ROLLOUT_DATE=        # ISO date, local. Empty = no reports at all. No backfill before it.
REPORT_DELIVERY_HOUR=8      # local hour, 0-23. Weekly on Monday, monthly on the 1st.
REPORT_DIR=./reports        # restricted storage (dirs 0700, files 0600). Not served over HTTP.
REPORT_MAX_BATCH=10         # periods per catch-up pass
REPORT_CATCHUP_INTERVAL_SECONDS=300
REPORTING_TIMEZONE=Africa/Johannesburg
NOTIFICATIONS_SEND_ENABLED=false   # reports and alerts both wait while this is false
EMAIL_PROVIDER=fake                # no real provider is configured in this repo
```

The weekly and monthly schedules are independent. On a day when both are due, both are made.

## Migration

```
alembic upgrade head
```

- `8e5b1f3c7d20`: adds `report_runs` only.
- `9b2d6f1a8e41`: adds `report_deliveries` only.

Both are additive, skip tables that already exist, and downgrade cleanly. Incident and job rows
are untouched. `tests/integration/test_migrations.py` checks the head and data preservation.

## Commands

```
python -m app.reports preview --contractor CONTRACTOR_ID --type weekly --day 2026-11-10 --out ./preview
python -m app.reports catch-up             # generates due, missing reports and queues their email
python -m app.reports retry DELIVERY_ID    # requeue one terminally failed report email
python -m app.notifications.worker run     # the worker: incident alerts and reports, on schedule
python -m app.notifications.worker status  # queue counts, including a "reports" section
```

`preview` builds one period locally. It writes only the files under `--out`. It stores nothing
in the database, queues nothing, and sends nothing.

The worker runs catch-up at startup and then every `REPORT_CATCHUP_INTERVAL_SECONDS`. A failed
catch-up is logged and the loop continues, so capture is not stopped by it. Running `catch-up`
by hand is safe, because existing runs are skipped.

## Delivery

Each run creates one `report_deliveries` row (queued) in the same transaction as the run. The
worker sends it under the incident-alert rules:

- Subject: report type, period label, revision, and contractor name. Body: the summary.
  Attachment: the CSV, as `text/csv; charset=utf-8`. No evidence links.
- Recipient: the contractor's address at send time. A disabled contractor is not sent to.
- Before each send, the CSV's SHA-256 is checked against the run record. A mismatch is a
  terminal `artifact_mismatch` failure, and nothing is sent.
- Idempotency key: the delivery id. An abandoned or ambiguous send is reconciled with the
  provider before any resend. A provider that cannot reconcile leaves the row failed, for an
  explicit `retry`.
- Retries use bounded exponential backoff with jitter, and send timeouts are bounded.
- Accepted rows are never requeued. Acceptance is not inbox delivery.

## Durability and restarts

Order for each report: check the run key → read the data → write the summary and CSV (temp
file, fsync, rename, fsync directory) → insert the `report_runs` row and its queued
`report_deliveries` row.

- Unique key on `(contractor_id, report_type, period_start, revision)`.
- Crash after the files but before the rows: the retry reuses the CSV already on disk, so
  outcomes are those from the first read. A test changes an outcome before the retry to check
  this.
- Different bytes under an existing final name raise an error. Nothing is overwritten.
- A correction is a new revision. The earlier row and file are kept.

## Synthetic examples

Seeded test contractor `ctr_demo` with three incidents, generated by `preview`. The timestamps
come from the sandbox clock, not a real deployment.

Weekly summary (`2026-W46-preview.txt`):

```
Contractor: ctr_demo
Report: weekly 2026-W46 (revision 0)
Period: 2026-11-09 to 2026-11-16 (Africa/Johannesburg, end exclusive)
Generated: 2026-11-16 13:24 UTC
Outcomes as of: 2026-11-16 13:24 UTC

Incidents: 3
By severity: major 2, minor 1
By zone: zone-gate-major 2, zone-gate-minor 1
By outcome: active at generation 1, confirmed exit 1, observation unavailable 1

The attached CSV lists each incident. A failed or held alert does not remove it.
```

Weekly CSV (`2026-W46-preview.csv`):

```
incident_reference,confirmed_local,site,camera,zone,severity,latest_outcome,outcome_at_local,observed_seconds,interruption_reason,alert_status,snapshot_utc
inc_demo_01,2026-11-10 09:14:00 SAST,Local Site,Gate,zone-gate-major,major,confirmed exit,2026-11-10 09:19:00 SAST,300.0,,accepted,2026-11-16T13:24:37Z
inc_demo_02,2026-11-11 14:02:00 SAST,Local Site,Gate,zone-gate-minor,minor,active at generation,2026-11-11 14:02:00 SAST,0.0,,failed (provider_rejected),2026-11-16T13:24:37Z
inc_demo_03,2026-11-12 06:40:00 SAST,Local Site,Gate,zone-gate-major,major,observation unavailable,2026-11-12 06:41:30 SAST,90.0,feed_stalled,accepted,2026-11-16T13:24:37Z
```

Monthly: same layout with `weekly` replaced by `monthly` and the November period.

## Not yet done

- Corrections workflow. The revision mechanism exists, but there is no command to create one.
- Real provider. Before any real send, confirm its retry and duplicate-send behaviour
  (`docs/DELIVERY.md`), then set the provider and recipients in deployment configuration.

## Tests

- `tests/unit/test_reports.py`: period boundaries (half-open, local, December rollover),
  coincident weekly and monthly schedules, rollout and catch-up batching, boundary and spanning
  incidents, distinct outcomes, failed and held alerts kept, zero-incident reports, totals,
  contractor isolation through reassignment, unrouted exclusion, CSV formula escaping, durable
  writes, unique key, crash retry, restricted permissions, scheduler startup and interval,
  restart with no regeneration, disabled contractor, preview with no DB writes.
- `tests/unit/test_report_delivery.py`: zero-incident reports to each recipient, failed incident
  alerts, each contractor's own incidents only, restart with no regeneration or resend, lost
  acknowledgement, transient and permanent errors, exhausted retries, a slow provider, an
  abandoned claim after a crash, a tampered artifact, a disabled contractor, a changed contact,
  sends off by default, weekly and monthly sends, and the worker loop running catch-up and sends
  together.
