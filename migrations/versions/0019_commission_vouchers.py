"""Commission vouchers (header + lines): voucher header table and line FK.

Revision ID: 0019_commission_vouchers
Revises: 0018_commission_lines
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019_commission_vouchers"
down_revision: str | None = "0018_commission_lines"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists(name: str) -> bool:
    """Return True when the table already exists (idempotent guard)."""
    return name in sa.inspect(op.get_bind()).get_table_names()


def _column_names(table: str) -> set[str]:
    """Return existing column names for a table."""
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def _index_names(table: str) -> set[str]:
    """Return existing index names for a table."""
    return {idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes(table)}


def _fk_names(table: str) -> set[str]:
    """Return named foreign keys for a table."""
    return {
        fk["name"]
        for fk in sa.inspect(op.get_bind()).get_foreign_keys(table)
        if fk.get("name")
    }


def upgrade() -> None:
    """Create commission_vouchers and add voucher_id/line_no to commission_lines."""
    if not _table_exists("commission_vouchers"):
        op.create_table(
            "commission_vouchers",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(
                "company_id",
                sa.String(36),
                sa.ForeignKey("companies.id"),
                nullable=False,
            ),
            sa.Column("voucher_number", sa.Integer(), nullable=True),
            sa.Column("voucher_date", sa.Date(), nullable=False),
            sa.Column("period_month", sa.String(7), nullable=False),
            sa.Column("status", sa.String(20), nullable=False, server_default="approved"),
            sa.Column("note", sa.String(500), nullable=False, server_default=""),
            sa.Column("paid_on", sa.Date(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_by", sa.String(36), nullable=True),
            sa.Column("updated_by", sa.String(36), nullable=True),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.UniqueConstraint("voucher_number", name="uq_commission_vouchers_number"),
        )
        op.create_index(
            "ix_commission_vouchers_company_month",
            "commission_vouchers",
            ["company_id", "period_month"],
        )
        op.create_index(
            "ix_commission_vouchers_status",
            "commission_vouchers",
            ["status"],
        )
        op.create_index(
            "ix_commission_vouchers_number",
            "commission_vouchers",
            ["voucher_number"],
        )

    if _table_exists("commission_lines") and "voucher_id" not in _column_names(
        "commission_lines"
    ):
        op.add_column(
            "commission_lines",
            sa.Column("voucher_id", sa.String(36), nullable=True),
        )
    if _table_exists("commission_lines") and "line_no" not in _column_names(
        "commission_lines"
    ):
        op.add_column(
            "commission_lines",
            sa.Column("line_no", sa.Integer(), nullable=False, server_default="0"),
        )
    if _table_exists("commission_lines"):
        # FK first: SQLite batch mode recreates the table, dropping prior indexes.
        if "fk_commission_lines_voucher" not in _fk_names("commission_lines"):
            if op.get_bind().dialect.name == "sqlite":
                # SQLite cannot ALTER-ADD constraints; batch mode copy-and-move.
                with op.batch_alter_table("commission_lines") as batch:
                    batch.create_foreign_key(
                        "fk_commission_lines_voucher",
                        "commission_vouchers",
                        ["voucher_id"],
                        ["id"],
                    )
            else:
                op.create_foreign_key(
                    "fk_commission_lines_voucher",
                    "commission_lines",
                    "commission_vouchers",
                    ["voucher_id"],
                    ["id"],
                )
        if "ix_commission_lines_voucher_id" not in _index_names("commission_lines"):
            op.create_index(
                "ix_commission_lines_voucher_id",
                "commission_lines",
                ["voucher_id"],
            )


def downgrade() -> None:
    """Drop the voucher FK/columns and the commission_vouchers table."""
    if _table_exists("commission_lines") and "voucher_id" in _column_names(
        "commission_lines"
    ):
        if op.get_bind().dialect.name == "sqlite":
            with op.batch_alter_table("commission_lines") as batch:
                if "fk_commission_lines_voucher" in _fk_names("commission_lines"):
                    batch.drop_constraint("fk_commission_lines_voucher", type_="foreignkey")
                batch.drop_column("voucher_id")
        else:
            if "fk_commission_lines_voucher" in _fk_names("commission_lines"):
                op.drop_constraint(
                    "fk_commission_lines_voucher", "commission_lines", type_="foreignkey"
                )
            op.drop_column("commission_lines", "voucher_id")
        if "ix_commission_lines_voucher_id" in _index_names("commission_lines"):
            op.drop_index(
                "ix_commission_lines_voucher_id", table_name="commission_lines"
            )
    if _table_exists("commission_vouchers"):
        op.drop_index(
            "ix_commission_vouchers_number", table_name="commission_vouchers"
        )
        op.drop_index(
            "ix_commission_vouchers_status", table_name="commission_vouchers"
        )
        op.drop_index(
            "ix_commission_vouchers_company_month", table_name="commission_vouchers"
        )
        op.drop_table("commission_vouchers")
