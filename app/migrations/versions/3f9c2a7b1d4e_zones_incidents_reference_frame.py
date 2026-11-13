"""Zones, incidents, and zone reference frames (Phase 2A).

Revision ID: 3f9c2a7b1d4e
Revises: 260e28fe4244
Create Date: 2026-11-13 12:00:00.000000

Three starting states are supported, and each upgrades to the same schema:

1. Fresh database, only the initial migration applied: zones and incidents are
   created with their current definitions.
2. Database built by ``init_db()`` (``create_all``) before this revision existed:
   zones and incidents already exist, so only the reference columns are added.
   Existing rows are not modified.
3. Database that already has the reference columns: no-op.

Zone polygons are stored verbatim.  Zones that existed before this revision get
NULL reference dimensions, which makes them legacy: webcam evaluation keeps its
behaviour, and RTSP and replay treat them as uncalibrated until an operator
re-enters them with reference dimensions.

Downgrade removes the reference columns only.  Zones and incidents are kept so
that data is not destroyed by rolling back.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3f9c2a7b1d4e"
down_revision: str | Sequence[str] | None = "260e28fe4244"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    """Create missing tables and add missing reference columns."""
    tables = set(sa.inspect(op.get_bind()).get_table_names())

    if "zones" not in tables:
        op.create_table(
            "zones",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("zone_id", sa.String(length=64), nullable=False),
            sa.Column("camera_id", sa.String(length=64), nullable=False),
            sa.Column("name", sa.String(length=200), nullable=False),
            sa.Column("polygon_json", sa.Text(), nullable=False),
            sa.Column("reference_width", sa.Integer(), nullable=True),
            sa.Column("reference_height", sa.Integer(), nullable=True),
            sa.Column("severity", sa.String(length=16), nullable=False),
            sa.Column("confirmation_duration_seconds", sa.Float(), nullable=False),
            sa.Column("active", sa.Boolean(), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("(CURRENT_TIMESTAMP)"),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("(CURRENT_TIMESTAMP)"),
                nullable=False,
            ),
            sa.ForeignKeyConstraint(["camera_id"], ["cameras.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_zones_zone_id", "zones", ["zone_id"], unique=True)
    else:
        existing = _columns("zones")
        with op.batch_alter_table("zones") as batch:
            if "reference_width" not in existing:
                batch.add_column(sa.Column("reference_width", sa.Integer(), nullable=True))
            if "reference_height" not in existing:
                batch.add_column(sa.Column("reference_height", sa.Integer(), nullable=True))

    if "incidents" not in tables:
        op.create_table(
            "incidents",
            sa.Column("id", sa.String(length=64), nullable=False),
            sa.Column("camera_id", sa.String(length=64), nullable=False),
            sa.Column("track_id", sa.String(length=128), nullable=False),
            sa.Column("zone_id", sa.String(length=64), nullable=False),
            sa.Column("condition_state", sa.String(length=32), nullable=False),
            sa.Column("review_state", sa.String(length=32), nullable=False),
            sa.Column(
                "started_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("(CURRENT_TIMESTAMP)"),
                nullable=False,
            ),
            sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("duration_seconds", sa.Integer(), nullable=True),
            sa.Column("coverage_gaps", sa.Text(), nullable=True),
            sa.ForeignKeyConstraint(["camera_id"], ["cameras.id"]),
            sa.ForeignKeyConstraint(["zone_id"], ["zones.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
    else:
        if "coverage_gaps" not in _columns("incidents"):
            op.add_column("incidents", sa.Column("coverage_gaps", sa.Text(), nullable=True))


def downgrade() -> None:
    """Remove reference columns.  Zones and incidents are kept."""
    existing = _columns("zones")
    with op.batch_alter_table("zones") as batch:
        if "reference_height" in existing:
            batch.drop_column("reference_height")
        if "reference_width" in existing:
            batch.drop_column("reference_width")
