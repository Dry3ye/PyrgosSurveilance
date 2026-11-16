"""Contractor report runs (Phase 3C).

Revision ID: 8e5b1f3c7d20
Revises: 7d4a9e2b6c10

Additive: one new table, ``report_runs``, unique on (contractor, report type, period start,
revision).  Existing incidents and jobs are not changed.  Skips if the table exists.
Downgrade drops the table.  Artifacts on disk are not removed.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8e5b1f3c7d20"
down_revision: str | Sequence[str] | None = "7d4a9e2b6c10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if "report_runs" in _tables():
        return
    op.create_table(
        "report_runs",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column(
            "contractor_id", sa.String(length=64), sa.ForeignKey("contractors.id"), nullable=False
        ),
        sa.Column("report_type", sa.String(length=16), nullable=False),
        sa.Column("period_label", sa.String(length=16), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("incident_count", sa.Integer(), nullable=False),
        sa.Column("artifact_path", sa.String(length=500), nullable=False),
        sa.Column("artifact_sha256", sa.String(length=64), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("snapshot_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "contractor_id", "report_type", "period_start", "revision", name="uq_report_runs_key"
        ),
    )


def downgrade() -> None:
    if "report_runs" in _tables():
        op.drop_table("report_runs")
