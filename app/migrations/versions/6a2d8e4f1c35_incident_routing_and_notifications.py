"""Incident severity, contractor routing, and notification jobs (Phase 3A).

Revision ID: 6a2d8e4f1c35
Revises: 5b1e7c9d2a80
Create Date: 2026-11-15 09:00:00.000000

Additive.  Existing rows keep their identifiers, zone links, and interruption fields.

* ``zones.incident_severity``: minor or major, NULL until configured.
* ``incidents``: source, detection type, severity snapshot, frozen contractor
  assignment, routing status and detail, continuation link, and evidence reference.
* ``contractors``, ``contractor_routes``: contact and routing configuration.  They are
  also synchronised from the contractor TOML file at startup.
* ``notification_jobs``: one row per (incident, kind).  A unique constraint stops
  the same event from queuing twice.

Existing incidents are marked ``routing_status = 'legacy'``.  Legacy rows are never
alerted, not even by recovery, so running the migration sends no retroactive alerts.

Downgrade drops the new tables and columns.  Incident and zone rows are kept.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6a2d8e4f1c35"
down_revision: str | Sequence[str] | None = "5b1e7c9d2a80"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INCIDENT_COLUMNS = (
    ("source", sa.String(length=16)),
    ("detection_type", sa.String(length=64)),
    ("severity", sa.String(length=16)),
    ("routing_status", sa.String(length=32)),
    ("routing_detail", sa.String(length=64)),
    ("continues_incident_id", sa.String(length=64)),
    ("evidence_ref", sa.String(length=200)),
)


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    """Add columns and tables, then mark existing incidents as legacy."""
    tables = _tables()
    if "contractors" not in tables:
        op.create_table(
            "contractors",
            sa.Column("id", sa.String(length=64), primary_key=True),
            sa.Column("name", sa.String(length=200), nullable=False),
            sa.Column("email", sa.String(length=320), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
            sa.Column("email_changed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
        )
    if "contractor_routes" not in tables:
        op.create_table(
            "contractor_routes",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "contractor_id",
                sa.String(length=64),
                sa.ForeignKey("contractors.id"),
                nullable=False,
            ),
            sa.Column("scope", sa.String(length=16), nullable=False),
            sa.Column("scope_id", sa.String(length=64), nullable=False),
            sa.UniqueConstraint("scope", "scope_id", "contractor_id"),
        )
    if "notification_jobs" not in tables:
        op.create_table(
            "notification_jobs",
            sa.Column("id", sa.String(length=64), primary_key=True),
            sa.Column(
                "incident_id", sa.String(length=64), sa.ForeignKey("incidents.id"), nullable=False
            ),
            sa.Column("kind", sa.String(length=32), nullable=False),
            sa.Column(
                "contractor_id",
                sa.String(length=64),
                sa.ForeignKey("contractors.id"),
                nullable=False,
            ),
            sa.Column("status", sa.String(length=24), nullable=False),
            sa.Column("hold_reason", sa.String(length=64), nullable=True),
            sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("claim_token", sa.String(length=64), nullable=True),
            sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("provider_message_id", sa.String(length=200), nullable=True),
            sa.Column("last_error_code", sa.String(length=64), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("incident_id", "kind"),
        )

    zone_cols = _columns("zones")
    with op.batch_alter_table("zones") as batch:
        if "incident_severity" not in zone_cols:
            batch.add_column(sa.Column("incident_severity", sa.String(length=16), nullable=True))

    incident_cols = _columns("incidents")
    with op.batch_alter_table("incidents") as batch:
        for name, type_ in INCIDENT_COLUMNS:
            if name not in incident_cols:
                batch.add_column(sa.Column(name, type_, nullable=True))
        if "contractor_id" not in incident_cols:
            batch.add_column(sa.Column("contractor_id", sa.String(length=64), nullable=True))
            batch.create_foreign_key(
                "fk_incidents_contractor", "contractors", ["contractor_id"], ["id"]
            )

    # Rows that exist now predate routing.  They must never be alerted.
    op.execute("UPDATE incidents SET routing_status = 'legacy' WHERE routing_status IS NULL")


def downgrade() -> None:
    """Remove what this revision added.  Incident and zone rows are kept."""
    op.drop_table("notification_jobs")
    op.drop_table("contractor_routes")
    incident_cols = _columns("incidents")
    with op.batch_alter_table("incidents") as batch:
        if "contractor_id" in incident_cols:
            batch.drop_constraint("fk_incidents_contractor", type_="foreignkey")
            batch.drop_column("contractor_id")
        for name, _ in reversed(INCIDENT_COLUMNS):
            if name in incident_cols:
                batch.drop_column(name)
    with op.batch_alter_table("zones") as batch:
        if "incident_severity" in _columns("zones"):
            batch.drop_column("incident_severity")
    op.drop_table("contractors")
