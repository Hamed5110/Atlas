"""Bring installer-built databases in line with production: Unicode Arabic name and FK indexes.

Every statement is guarded, so databases that already have these objects are unchanged.

Revision ID: 0023_fresh_install_parity
Revises: 0022_role_definitions
Create Date: 2026-10-29
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0023_fresh_install_parity"
down_revision: str | None = "0022_role_definitions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FK_INDEXES = (
    ("eligibility_change_log", "company_id"),
    ("entitlement_period_end", "company_id"),
    ("entitlement_rules", "entitlement_type_id"),
    ("entitlement_transactions", "company_id"),
    ("entitlement_transactions", "employee_id"),
    ("finance_journal_lines", "account_id"),
    ("loans", "source_ticket_id"),
    ("payroll_integration_log", "company_id"),
    ("payroll_integration_log", "transaction_id"),
    ("tt_alert_queue", "company_id"),
    ("tt_alert_rule", "company_id"),
    ("tt_employee_shift", "company_id"),
    ("tt_employee_shift", "employee_id"),
    ("tt_employee_shift", "shift_id"),
    ("tt_punch_audit", "company_id"),
    ("tt_sync_reject", "company_id"),
    ("tt_sync_run", "company_id"),
    ("users", "company_id"),
)


def upgrade() -> None:
    """Widen companies.arabic_name to NVARCHAR and add the FK lookup indexes."""
    if op.get_bind().dialect.name != "mssql":
        return
    op.execute(
        """
        IF EXISTS (
            SELECT 1 FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id
            WHERE c.object_id = OBJECT_ID(N'dbo.companies') AND c.name = N'arabic_name' AND t.name = N'varchar'
        )
            ALTER TABLE dbo.companies ALTER COLUMN arabic_name NVARCHAR(200) NULL
        """
    )
    for table, column in FK_INDEXES:
        name = f"IX_{table}_{column}_fk"
        op.execute(
            f"""
            IF COL_LENGTH(N'dbo.{table}', N'{column}') IS NOT NULL
               AND NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.{table}') AND name = N'{name}')
                CREATE INDEX [{name}] ON dbo.[{table}] ([{column}])
            """
        )


def downgrade() -> None:
    """Drop the added indexes; the NVARCHAR widening is kept (narrowing could lose data)."""
    if op.get_bind().dialect.name != "mssql":
        return
    for table, column in FK_INDEXES:
        name = f"IX_{table}_{column}_fk"
        op.execute(
            f"IF EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.{table}') AND name = N'{name}') "
            f"DROP INDEX [{name}] ON dbo.[{table}]"
        )
