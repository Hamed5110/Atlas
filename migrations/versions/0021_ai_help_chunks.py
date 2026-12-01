"""AI help library in MSSQL: heading-sized chunks of the help documents.

Revision ID: 0021_ai_help_chunks
Revises: 0020_ops_store_tables
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021_ai_help_chunks"
down_revision: str | None = "0020_ops_store_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists(name: str) -> bool:
    """Return True when the table already exists (idempotent guard)."""
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    """Create ai_help_chunks when missing."""
    if not _table_exists("ai_help_chunks"):
        op.create_table(
            "ai_help_chunks",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("source_path", sa.Unicode(400), nullable=False),
            sa.Column("source_sha", sa.String(64), nullable=False),
            sa.Column("chunk_index", sa.Integer(), nullable=False),
            sa.Column("title", sa.Unicode(300), nullable=False),
            sa.Column("body", sa.UnicodeText(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_ai_help_chunks_source_path", "ai_help_chunks", ["source_path"])


def downgrade() -> None:
    """Drop ai_help_chunks."""
    if _table_exists("ai_help_chunks"):
        op.drop_table("ai_help_chunks")
