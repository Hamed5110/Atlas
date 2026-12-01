"""Custom roles in MSSQL: built-in role copies with modules removed.

Revision ID: 0022_role_definitions
Revises: 0021_ai_help_chunks
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022_role_definitions"
down_revision: str | None = "0021_ai_help_chunks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists(name: str) -> bool:
    """Return True when the table already exists (idempotent guard)."""
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    """Create role_definitions when missing."""
    if not _table_exists("role_definitions"):
        op.create_table(
            "role_definitions",
            sa.Column("code", sa.String(40), primary_key=True),
            sa.Column("name", sa.Unicode(120), nullable=False),
            sa.Column("description", sa.Unicode(400), nullable=False, server_default=""),
            sa.Column("base_roles", sa.JSON(), nullable=False),
            sa.Column("denied_modules", sa.JSON(), nullable=False),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_by", sa.String(36), nullable=True),
            sa.Column("updated_by", sa.String(36), nullable=True),
        )


def downgrade() -> None:
    """Drop role_definitions."""
    if _table_exists("role_definitions"):
        op.drop_table("role_definitions")
