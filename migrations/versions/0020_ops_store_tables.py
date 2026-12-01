"""Operational state in MSSQL: WhatsApp outbox + event log, Time Tracking failure KB.

Revision ID: 0020_ops_store_tables
Revises: 0019_commission_vouchers
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020_ops_store_tables"
down_revision: str | None = "0019_commission_vouchers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists(name: str) -> bool:
    """Return True when the table already exists (idempotent guard)."""
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    """Create the operational-state tables when missing."""
    if not _table_exists("wa_outbox"):
        op.create_table(
            "wa_outbox",
            sa.Column("id", sa.String(40), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("instance", sa.String(100), nullable=False),
            sa.Column("kind", sa.String(50), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("reason", sa.String(100), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("error", sa.String(500), nullable=True),
        )
        op.create_index("ix_wa_outbox_instance", "wa_outbox", ["instance"])
        op.create_index("ix_wa_outbox_status", "wa_outbox", ["status"])
    if not _table_exists("wa_event_log"):
        op.create_table(
            "wa_event_log",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("event_type", sa.String(50), nullable=False),
            sa.Column("instance", sa.String(100), nullable=False),
            sa.Column("summary", sa.String(500), nullable=False),
            sa.Column("detail", sa.JSON(), nullable=False),
        )
        op.create_index("ix_wa_event_log_occurred_at", "wa_event_log", ["occurred_at"])
    if not _table_exists("tt_failure_kb"):
        op.create_table(
            "tt_failure_kb",
            sa.Column("fix_key", sa.String(100), primary_key=True),
            sa.Column("entry", sa.JSON(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    """Drop the operational-state tables."""
    for name in ("tt_failure_kb", "wa_event_log", "wa_outbox"):
        if _table_exists(name):
            op.drop_table(name)
