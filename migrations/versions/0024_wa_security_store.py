"""WhatsApp button nonces and spent CTA token ids move from Redis/process memory to MSSQL.

Revision ID: 0024_wa_security_store
Revises: 0023_fresh_install_parity
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0024_wa_security_store"
down_revision: str | None = "0023_fresh_install_parity"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    if not _has_table("wa_nonces"):
        op.create_table(
            "wa_nonces",
            sa.Column("key_hash", sa.String(64), primary_key=True),
            sa.Column("external_id", sa.String(36), nullable=False),
            sa.Column("action", sa.String(20), nullable=False),
            sa.Column("jid", sa.String(32), nullable=False),
            sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_wa_nonces_expires_at", "wa_nonces", ["expires_at"])
    if not _has_table("wa_used_tokens"):
        op.create_table(
            "wa_used_tokens",
            sa.Column("jti", sa.String(64), primary_key=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_wa_used_tokens_expires_at", "wa_used_tokens", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_wa_used_tokens_expires_at", table_name="wa_used_tokens")
    op.drop_table("wa_used_tokens")
    op.drop_index("ix_wa_nonces_expires_at", table_name="wa_nonces")
    op.drop_table("wa_nonces")
