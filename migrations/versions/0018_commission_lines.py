"""Employee commission lines (line-wise monthly commission register).

Revision ID: 0018_commission_lines
Revises: 0017_tt_wa_pdf_artifacts
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018_commission_lines"
down_revision: str | None = "0017_tt_wa_pdf_artifacts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    if _table_exists("commission_lines"):
        return
    op.create_table(
        "commission_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("employee_id", sa.Uuid(), sa.ForeignKey("employees.id"), nullable=False),
        sa.Column("period_month", sa.String(7), nullable=False),
        sa.Column("amount", sa.Numeric(19, 4), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="BHD"),
        sa.Column("commission_type", sa.String(40), nullable=False, server_default="manual"),
        sa.Column("note", sa.String(500), nullable=False, server_default=""),
        sa.Column("status", sa.String(20), nullable=False, server_default="approved"),
        sa.Column("paid_on", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(36), nullable=True),
        sa.Column("updated_by", sa.String(36), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_index(
        "ix_commission_lines_company_month",
        "commission_lines",
        ["company_id", "period_month"],
    )
    op.create_index(
        "ix_commission_lines_employee_month",
        "commission_lines",
        ["employee_id", "period_month"],
    )
    op.create_index(
        "ix_commission_lines_status",
        "commission_lines",
        ["status"],
    )
    op.create_index(
        "ix_commission_lines_employee_id",
        "commission_lines",
        ["employee_id"],
    )


def downgrade() -> None:
    if _table_exists("commission_lines"):
        op.drop_index("ix_commission_lines_employee_id", table_name="commission_lines")
        op.drop_index("ix_commission_lines_status", table_name="commission_lines")
        op.drop_index("ix_commission_lines_employee_month", table_name="commission_lines")
        op.drop_index("ix_commission_lines_company_month", table_name="commission_lines")
        op.drop_table("commission_lines")
