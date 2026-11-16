# Incident routing and notifications (Phase 3)

Phase 3 records confirmed incidents, routes each one to a contractor, and sends an
alert. It then generates recurring reports from the same records.

This document covers **Phase 3A** only: severity, contractor routing, and the
initial notification job. Sending (3B) and reports (3C) are separate pull requests.

Out of scope: evidence capture, operator review, a contractor portal, and other
notification channels.

## 1. What happens at confirmation

When the rule evaluator confirms a live incident (the first time it becomes
`active`), the same database transaction:

1. Records the incident with its source, detection type, and the zone.
2. Snapshots the severity from the zone (`minor` or `major`).
3. Checks for a continuation (see section 5).
4. Resolves the contractor for the camera and zone (see section 3).
5. Writes one `initial` notification job, or records why it could not.

The transaction commits once. A failure before commit leaves neither the incident nor
the job. The test `test_job_write_failure_rolls_back_the_incident_too` covers this.

Pending dwell, repeated frames, clearances, and exits never create a job. Replay,
test fixtures, and any change without a live source never create a job either.

### Routing outcomes on the incident

| `routing_status` | Meaning |
|---|---|
| `pending` | Live, not yet confirmed. No alert is possible yet. |
| `assigned` | Contractor frozen on the row. A job exists, possibly `held`. |
| `unrouted` | Could not be assigned. `routing_detail` says why. No job yet. |
| `continuation` | Same visit as an earlier alerted incident after an outage. No new job. |
| `not_applicable` | Replay or a source that is not live. |
| `legacy` | Created before Phase 3. Never alerted. |

`routing_detail` for `unrouted` is `no_route`, `ambiguous_route`, or
`missing_severity`. The incident is always kept.

## 2. Severity

Zones carry an `incident_severity` of `minor` or `major`. It is separate from the
existing `severity` field, which defaults to `high` and is free text. Reusing the
old field would have invented severities for existing zones.

A zone with no `incident_severity` raises no alert. The incident is recorded as
`unrouted` with `missing_severity`. Set the severity in the contractor file, then run
`recover` (section 6).

## 3. Contractor routing

Routes map a scope to one contractor. Precedence is **zone, then camera, then site**.
The most specific scope with a match decides. Two different contractors on the same
scope are ambiguous. The file loader rejects them, and the routing code reports
`ambiguous_route` if the database somehow holds them.

The contractor is **frozen on the incident** at confirmation. Later reassignment
changes only future incidents. Changing a contact address also leaves the frozen
assignment alone. Delivery (3B) resolves the current address when it sends.

A disabled contractor's jobs are created but `held` with `contractor_disabled`. A
contractor with no address is `held` with `no_recipient`.

The contractor file is loaded at startup when `CONTRACTOR_CONFIG_PATH` is set. Routes
to cameras and sites must exist. Zone routes and zone severities may refer to zones
that are not yet created. Those are reported as `pending_zones`. Run `sync` again after
creating the zones.

## 4. Delivery gates

Jobs are created in the safe state. A job is `queued` only when all of these hold:

| Gate | Setting | Default |
|---|---|---|
| Sending enabled | `NOTIFICATIONS_SEND_ENABLED` | `false` (hold reason `sending_disabled`) |
| RTSP alerts enabled | `NOTIFICATIONS_RTSP_ENABLED` | `false` (hold reason `rtsp_delivery_disabled`) |
| Contractor active | `status` in the file | `active` |
| Recipient present | `email` in the file | required |

Turning a gate on releases held jobs for the delivery worker (3B). Nothing is sent in
3A.

**RTSP alerts stay held.** The RTSP checks in section 7 are not all passed. Do not
enable `NOTIFICATIONS_RTSP_ENABLED` until check 3 is closed.

## 5. Outages and reconfirmation

An outage during a confirmed visit interrupts the incident. It does not exit it. The
interrupted row stays open with `interruption_reason` set, and that is recorded
separately from an exit.

When the feed returns, the new tracking session may confirm a person again under a new
track ID. The routing code **never** treats that reconfirmation as a continuation. It is
a new incident, routed on its own, with its own `initial` job. A different person may
have entered the zone during the outage, and a continuation rule could hide that person's
alert. Gap (b) of the RTSP checks was resolved this way.

Trade-off: if the same person is still in the zone after an outage, they can produce a
second alert. Duplicate alerts are accepted in exchange for never missing one.

Existing rows with `routing_status = 'continuation'` (written earlier) are left as they
are and are never alerted again.

## 6. Commands

```bash
# Check the file without touching the database.
python -m app.services.routing validate --file /etc/pyrgos/contractors.toml

# Write contractors, routes, and zone severities (idempotent).
DATABASE_URL=... python -m app.services.routing sync --file /etc/pyrgos/contractors.toml

# Unrouted incidents by reason, and job counts by status.
python -m app.services.routing status

# Retry routing for unrouted live incidents confirmed in the last 24 hours.
# Use --dry-run first. Use --camera to limit scope. Old incidents are never routed.
python -m app.services.routing recover --dry-run
python -m app.services.routing recover --camera cam_north --max-age-hours 24
```

A recovered incident gets its first assignment at recovery time. That is not a
reassignment. An assigned row is never changed by recovery.

## 7. RTSP safety checks

The brief requires three checks before real contractor delivery from RTSP.

| # | Check | Status |
|---|---|---|
| 1 | RTSP health is `online` only after a fresh result from the **current** session. | **Fixed.** A result from before a reconnect no longer counts. `_derive_state` uses the last result in the current session. Test: `test_reconnect_is_not_online_until_the_new_session_has_a_result`. |
| 2 | A frame that aged during inference cannot update dwell, clearance, or incidents. | **Fixed.** `process_frame` drops a result whose frame is older than `stale_frame_seconds` when it is applied. Test: `test_result_for_frame_aged_during_inference_is_dropped`. The model is pre-warmed at startup, so this should not affect normal operation. |
| 3 | Decoder output after publisher loss cannot advance dwell or clearance. | **Not fixed.** After the publisher is killed, the reader can return non-identical decoder frames for several seconds. The frames are real, so they pass the freshness and repeat rules. A fix needs a signal beyond the frame content. Until that exists, RTSP alerts stay held. |

Live smoke run on the final code (`--max-gap 1.0`, local publisher, no hardware):
all smoke checks pass. The smoke run has no contractor file, so every confirmed
incident was recorded as `unrouted` (`missing_severity`) and no job was created. That
is the correct behaviour when routing is not configured. Re-run the smoke with a
contractor file to exercise the initial-job path live; that is still to do.

## 8. Migration

Revision `6a2d8e4f1c35` follows `5b1e7c9d2a80`. It is additive.

1. Stop the service.
2. Back up the database.
3. `alembic upgrade head`.
4. Confirm `alembic current` shows `6a2d8e4f1c35 (head)`.
5. Run `routing validate`, then `routing sync`.
6. Start the service.

What the upgrade does:

* Adds the new incident columns, the `zones.incident_severity` column, and the
  `contractors`, `contractor_routes`, and `notification_jobs` tables.
* Marks every existing incident `routing_status = 'legacy'`. Legacy rows are never
  alerted, and recovery skips them. **The upgrade sends no retroactive alerts.**
* Keeps incident IDs, zone links, and interruption fields.

Rollback: `alembic downgrade 5b1e7c9d2a80` drops the new tables and columns. Incident
and zone rows are kept.

`init_db` refuses to start against a schema that lacks these columns.

## 9. Known limits

* Phase 3A creates jobs. It does not send them.
* Routing for zones created after startup needs a `sync`.
* Continuation suppression has the limit in section 5.
* Live RTSP alerts stay held until check 3 in section 7 is closed.
* Physical-camera testing has not been done.
