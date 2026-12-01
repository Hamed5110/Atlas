"""WhatsApp PDF artifact registry (layout V3 one-line Date).

Revision ID: 0017_tt_wa_pdf_artifacts
Revises: 0016_time_tracking
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017_tt_wa_pdf_artifacts"
down_revision: str | None = "0016_time_tracking"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    if _table_exists("tt_wa_pdf_artifacts"):
        return
    op.create_table(
        "tt_wa_pdf_artifacts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("alert_type", sa.String(40), nullable=False, server_default="test"),
        sa.Column("layout_version", sa.String(40), nullable=False),
        sa.Column("file_path", sa.String(500), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_tt_wa_pdf_artifacts_company_date",
        "tt_wa_pdf_artifacts",
        ["company_id", "work_date"],
    )


def downgrade() -> None:
    if _table_exists("tt_wa_pdf_artifacts"):
        op.drop_index("ix_tt_wa_pdf_artifacts_company_date", table_name="tt_wa_pdf_artifacts")
        op.drop_table("tt_wa_pdf_artifacts")
