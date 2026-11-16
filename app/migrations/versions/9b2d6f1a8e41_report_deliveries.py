"""Email delivery of contractor reports (Phase 3C).

Revision ID: 9b2d6f1a8e41
Revises: 8e5b1f3c7d20

Additive: one new table, ``report_deliveries``, one row per report run (unique on
``report_run_id``).  Incident alert rows are not touched.  Skips if the table exists.
Downgrade drops the table.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9b2d6f1a8e41"
down_revision: str | Sequence[str] | None = "8e5b1f3c7d20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if "report_deliveries" in _tables():
        return
    op.create_table(
        "report_deliveries",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column(
            "report_run_id",
            sa.String(length=64),
            sa.ForeignKey("report_runs.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "contractor_id", sa.String(length=64), sa.ForeignKey("contractors.id"), nullable=False
        ),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_token", sa.String(length=64), nullable=True),
        sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_message_id", sa.String(length=200), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("bounced_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    if "report_deliveries" in _tables():
        op.drop_table("report_deliveries")
