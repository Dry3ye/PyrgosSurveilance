"""Interruption fields on incidents and calibration version on zones (Phase 2B-2C).

Revision ID: 5b1e7c9d2a80
Revises: 3f9c2a7b1d4e
Create Date: 2026-11-14 09:00:00.000000

Adds, all nullable so that existing rows remain valid:

* ``incidents.last_observed_at``: last time the incident's condition was updated
  from a usable observation.  Startup reconciliation uses it as the start of an
  unobserved interval.
* ``incidents.interrupted_at`` and ``incidents.interruption_reason``: the most
  recent observation interruption.  An interrupted incident is distinct from a
  confirmed exit (``condition_state = observation_unavailable``, reason set).
* ``zones.calibration_version``: the camera calibration version the zone was last
  validated under.  Zones whose camera calibration changed are suspended until
  revalidated.  NULL means not validated under any camera calibration.

Downgrade removes the columns.  Rows are kept.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5b1e7c9d2a80"
down_revision: str | Sequence[str] | None = "3f9c2a7b1d4e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    """Add missing columns."""
    incident_cols = _columns("incidents")
    zone_cols = _columns("zones")
    with op.batch_alter_table("incidents") as batch:
        if "last_observed_at" not in incident_cols:
            batch.add_column(
                sa.Column("last_observed_at", sa.DateTime(timezone=True), nullable=True)
            )
        if "interrupted_at" not in incident_cols:
            batch.add_column(sa.Column("interrupted_at", sa.DateTime(timezone=True), nullable=True))
        if "interruption_reason" not in incident_cols:
            batch.add_column(sa.Column("interruption_reason", sa.String(length=64), nullable=True))
    with op.batch_alter_table("zones") as batch:
        if "calibration_version" not in zone_cols:
            batch.add_column(sa.Column("calibration_version", sa.String(length=64), nullable=True))


def downgrade() -> None:
    """Remove the columns added by this revision."""
    incident_cols = _columns("incidents")
    zone_cols = _columns("zones")
    with op.batch_alter_table("incidents") as batch:
        for name in ("interruption_reason", "interrupted_at", "last_observed_at"):
            if name in incident_cols:
                batch.drop_column(name)
    with op.batch_alter_table("zones") as batch:
        if "calibration_version" in zone_cols:
            batch.drop_column("calibration_version")
