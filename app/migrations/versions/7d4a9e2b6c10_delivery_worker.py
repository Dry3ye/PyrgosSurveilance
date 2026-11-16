"""Delivery worker: provider delivery events and worker heartbeats (Phase 3B).

Revision ID: 7d4a9e2b6c10
Revises: 6a2d8e4f1c35
Create Date: 2026-11-16 09:00:00.000000

Additive.  Existing jobs keep their state.

* ``notification_jobs.delivered_at`` and ``bounced_at``: provider events.  They are set
  only by provider callbacks, never by an accepted send.
* ``worker_heartbeats``: one row per long-running worker process.

Downgrade drops both additions.  Incident and job rows are kept.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7d4a9e2b6c10"
down_revision: str | Sequence[str] | None = "6a2d8e4f1c35"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    """Add the columns and table.  Skips anything already present.

    A database built with ``create_all`` from the current models already has them, and
    must still upgrade cleanly (see tests/integration/test_migrations.py).
    """
    columns = _columns("notification_jobs")
    with op.batch_alter_table("notification_jobs") as batch:
        if "delivered_at" not in columns:
            batch.add_column(sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True))
        if "bounced_at" not in columns:
            batch.add_column(sa.Column("bounced_at", sa.DateTime(timezone=True), nullable=True))
    if "worker_heartbeats" not in _tables():
        op.create_table(
            "worker_heartbeats",
            sa.Column("name", sa.String(length=64), primary_key=True),
            sa.Column("pid", sa.Integer(), nullable=False),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    op.drop_table("worker_heartbeats")
    with op.batch_alter_table("notification_jobs") as batch:
        batch.drop_column("bounced_at")
        batch.drop_column("delivered_at")
