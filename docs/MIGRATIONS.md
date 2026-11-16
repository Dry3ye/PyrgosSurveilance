# Database migrations

Pyrgos stores sites, cameras, zones, incidents, and processing sessions in a
relational database. The `DATABASE_URL` setting selects it (default
`sqlite:///./pyrgos.db`). Alembic reads the same setting, so the migration and the
service always target the same file.

## Revisions

| Revision | Adds |
|---|---|
| `260e28fe4244` | `sites`, `cameras`, `processing_sessions`. Idempotent: skips tables that already exist. |
| `3f9c2a7b1d4e` | `zones` and `incidents` if missing. `zones.reference_width` and `zones.reference_height` (nullable). |
| `5b1e7c9d2a80` | Phase 2B. `incidents.last_observed_at`, `incidents.interrupted_at`, `incidents.interruption_reason` (nullable). `zones.calibration_version` (nullable). |
| `6a2d8e4f1c35` | Phase 3A. Incident source, detection type, severity, contractor, routing status and detail, continuation link, evidence reference. `zones.incident_severity`. Tables `contractors`, `contractor_routes`, `notification_jobs`. Existing incidents are marked `legacy` and are never alerted. See `docs/NOTIFICATIONS.md` §8. |
| `7d4a9e2b6c10` | Phase 3B. `notification_jobs.delivered_at` and `bounced_at` (provider events), table `worker_heartbeats`. Additive; skips existing columns and tables. See `docs/DELIVERY.md`. |

Phase 2B migration (`5b1e7c9d2a80`) is additive. Existing incidents get NULL
interruption fields, which means "never interrupted". Existing zones get a NULL
calibration version. A zone with NULL calibration is evaluated only where its
reference dimensions are set, as described above. The downgrade drops only these
four columns.

Zones and incidents were created by `create_all` before the migrations included
them. Any database built by an earlier service version is therefore in one of the
states below.

## Procedure

Run these steps **before** starting the service on a new release. The service
refuses to start on an out-of-date schema and says which column is missing.

```bash
# 1. Stop the service.
# 2. Back up the database file (SQLite example).
cp pyrgos.db pyrgos.db.bak-$(date +%Y%m%d%H%M%S)

# 3. Apply migrations.
DATABASE_URL=sqlite:///./pyrgos.db alembic upgrade head

# 4. Confirm the revision.
DATABASE_URL=sqlite:///./pyrgos.db alembic current      # expect 3f9c2a7b1d4e (head)

# 5. Start the service.
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

`alembic upgrade head` is safe to run more than once.

### Starting states

| Database | What `upgrade head` does |
|---|---|
| New (no file or empty) | Creates the full schema. |
| Built by `create_all` before Phase 2A | Creates nothing that exists. Adds the two reference columns. Existing rows are untouched. |
| Built by `create_all` with the current models | Records the revision. No data changes. |

### Data guarantees

* Zone primary keys, `zone_id` business keys, polygons, names, severity, and
  activity flags are not modified.
* Incidents, including `coverage_gaps`, are not modified.
* Zones that existed before the upgrade have NULL reference dimensions. They are
  **uncalibrated**. The webcam keeps evaluating them as raw pixels. RTSP and replay
  produce no decisions for them until an operator recreates or revalidates them
  with reference dimensions. The verification tests check this against a
  pre-2A database.

## Rollback

```bash
DATABASE_URL=sqlite:///./pyrgos.db alembic downgrade 260e28fe4244
```

The downgrade removes the reference columns and keeps zones and incidents. Restore
the backup from step 2 only if you need to undo data changes made after the
upgrade.

## Tests

`tests/integration/test_migrations.py` covers:

* a pre-2A database, built with the real initial migration plus the old `zones` and
  `incidents` tables, with rows inserted, then upgraded, with zone IDs, polygons, and
  incident rows compared before and after;
* a repeated upgrade;
* a fresh database;
* a database built by `create_all` with the current models;
* a downgrade that keeps rows;
* `init_db()` refusing a pre-2A database.

Run them with `pytest tests/integration/test_migrations.py`.
