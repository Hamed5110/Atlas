"""Bring the schema the API used to create at startup under Alembic.

Five tables, 37 columns, three column changes and the documents.voucher_no unique index were only
created by create_app() (api/main.py _ensure_* and checkfirst creates). Every statement is guarded,
so databases where the API already created them (production) are unchanged.

Revision ID: 0025_startup_ddl_baseline
Revises: 0024_wa_security_store
Create Date: 2026-11-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0025_startup_ddl_baseline"
down_revision: str | None = "0024_wa_security_store"
branch_labels = None
depends_on = None

_EMPTY = sa.text("''")

COLUMNS: dict[str, list[sa.Column]] = {
    "employees": [
        sa.Column("arabic_name", sa.String(200), nullable=False, server_default=_EMPTY),
        sa.Column("cpr_no", sa.String(40), nullable=False, server_default=_EMPTY),
        sa.Column("date_of_birth", sa.Date(), nullable=True),
        sa.Column("gender", sa.String(20), nullable=False, server_default=_EMPTY),
        sa.Column("passport_expiry", sa.Date(), nullable=True),
        sa.Column("visa_no", sa.String(40), nullable=False, server_default=_EMPTY),
        sa.Column("visa_expiry", sa.Date(), nullable=True),
        sa.Column("airline_sector", sa.String(100), nullable=False, server_default=_EMPTY),
        sa.Column("travel_class", sa.String(40), nullable=False, server_default=_EMPTY),
        sa.Column("last_airticket_date", sa.Date(), nullable=True),
    ],
    "documents": [
        sa.Column("voucher_no", sa.String(40), nullable=True),
        sa.Column("document_date", sa.Date(), nullable=True),
        sa.Column("joining_date", sa.Date(), nullable=True),
        sa.Column("narration", sa.UnicodeText(), nullable=True),
        sa.Column("employee_name_arabic", sa.String(200), nullable=True),
        sa.Column("cpr_no", sa.String(40), nullable=True),
        sa.Column("nature_of_employment", sa.String(120), nullable=True),
        sa.Column("basic_salary", sa.DECIMAL(19, 4), nullable=True),
        sa.Column("hra", sa.DECIMAL(19, 4), nullable=True),
        sa.Column("petrol_allowance", sa.DECIMAL(19, 4), nullable=True),
        sa.Column("car_allowance", sa.DECIMAL(19, 4), nullable=True),
        sa.Column("special_duty_allowance", sa.DECIMAL(19, 4), nullable=True),
        sa.Column("net_amount", sa.DECIMAL(19, 4), nullable=True),
        sa.Column("traveling_airfare", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("additional_details", sa.UnicodeText(), nullable=True),
        sa.Column("address_villa", sa.String(120), nullable=True),
        sa.Column("address_street", sa.String(120), nullable=True),
        sa.Column("address_block", sa.String(40), nullable=True),
        sa.Column("company_id", sa.String(36), nullable=True),
    ],
    "tt_company_alert_settings": [
        sa.Column(
            "alert_buffer_minutes", sa.Integer(), nullable=False, server_default=sa.text("15")
        ),
        sa.Column("late_after_minutes", sa.Integer(), nullable=False, server_default=sa.text("15")),
    ],
    "tt_shift": [
        sa.Column("shift_type", sa.String(10), nullable=False, server_default=sa.text("'regular'")),
        sa.Column("weekly_off_days", sa.String(30), nullable=False, server_default=_EMPTY),
        sa.Column("ot_enabled", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("ot_min_minutes", sa.Integer(), nullable=False, server_default=sa.text("30")),
        sa.Column("ot_max_minutes", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("ot_after_minutes", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("ot_before_shift", sa.Boolean(), nullable=False, server_default=sa.text("0")),
    ],
    "tt_attendance_day": [
        sa.Column("overtime_minutes", sa.Integer(), nullable=False, server_default=sa.text("0")),
    ],
}


def _audit_columns() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(36), nullable=True),
        sa.Column("updated_by", sa.String(36), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
    ]


def _tables() -> dict[str, tuple[list[sa.Column], list[tuple[str, str, bool]]]]:
    """Map table -> (columns, [(index name, column, unique)]) matching infrastructure/schema.py."""
    return {
        "report_templates": (
            [
                sa.Column("id", sa.String(36), primary_key=True),
                sa.Column("code", sa.String(60), nullable=False),
                sa.Column("title", sa.String(200), nullable=False),
                sa.Column("dataset", sa.String(60), nullable=False),
                sa.Column("definition", sa.JSON(), nullable=False),
                sa.Column("is_system", sa.Boolean(), nullable=False),
                sa.Column("active", sa.Boolean(), nullable=False),
                *_audit_columns(),
            ],
            [
                ("ix_report_templates_code", "code", True),
                ("ix_report_templates_dataset", "dataset", False),
            ],
        ),
        "ai_agent_audit_log": (
            [
                sa.Column("id", sa.String(36), primary_key=True),
                sa.Column("prompt", sa.Text(), nullable=False),
                sa.Column("intent", sa.String(40), nullable=False),
                sa.Column("schema_version", sa.String(255), nullable=False),
                sa.Column("sql_text", sa.Text(), nullable=True),
                sa.Column("result_summary", sa.Text(), nullable=False),
                sa.Column("details", sa.JSON(), nullable=False),
                sa.Column("confidence", sa.Numeric(5, 4), nullable=False),
                sa.Column("actor", sa.String(100), nullable=True),
                sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            ],
            [("ix_ai_agent_audit_log_intent", "intent", False)],
        ),
        "ai_repair_log": (
            [
                sa.Column("id", sa.String(36), primary_key=True),
                sa.Column("check_code", sa.String(60), nullable=False),
                sa.Column("status", sa.String(20), nullable=False),
                sa.Column("preview", sa.JSON(), nullable=False),
                sa.Column("undo_sql", sa.Text(), nullable=True),
                sa.Column("apply_token", sa.String(64), nullable=False),
                sa.Column("fixed", sa.Integer(), nullable=False),
                sa.Column("actor", sa.String(100), nullable=True),
                sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
                sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
            ],
            [
                ("ix_ai_repair_log_apply_token", "apply_token", True),
                ("ix_ai_repair_log_check_code", "check_code", False),
                ("ix_ai_repair_log_status", "status", False),
            ],
        ),
        "hr_form_definitions": (
            [
                sa.Column("id", sa.String(36), primary_key=True),
                sa.Column("kind", sa.String(40), nullable=False),
                sa.Column("name", sa.String(200), nullable=False),
                sa.Column("description", sa.Text(), nullable=True),
                sa.Column("fields", sa.JSON(), nullable=False),
                *_audit_columns(),
            ],
            [("ix_hr_form_definitions_kind", "kind", False)],
        ),
        "hr_doc_templates": (
            [
                sa.Column("id", sa.String(36), primary_key=True),
                sa.Column("key", sa.String(40), nullable=False),
                sa.Column("kind", sa.String(40), nullable=False),
                sa.Column("label", sa.String(200), nullable=False),
                sa.Column("description", sa.Text(), nullable=True),
                sa.Column("body_html", sa.Text(), nullable=False),
                sa.Column("required_params", sa.JSON(), nullable=False),
                sa.Column("optional_params", sa.JSON(), nullable=False),
                sa.Column("merge_tokens", sa.JSON(), nullable=False),
                sa.Column("request_signature", sa.Boolean(), nullable=False),
                *_audit_columns(),
            ],
            [("ix_hr_doc_templates_key", "key", True), ("ix_hr_doc_templates_kind", "kind", False)],
        ),
    }


# MSSQL only; each statement re-checks the current state first.
MSSQL_CHANGES = (
    """
    IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID(N'dbo.employees')
               AND name = N'reporting_officer_id' AND max_length < 200)
        ALTER TABLE dbo.employees ALTER COLUMN reporting_officer_id VARCHAR(200) NULL
    """,
    """
    IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID(N'dbo.documents')
               AND name = N'kind' AND max_length < 40)
        ALTER TABLE dbo.documents ALTER COLUMN kind VARCHAR(40) NOT NULL
    """,
    """
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.documents')
                   AND name = N'ux_documents_voucher_no')
        CREATE UNIQUE INDEX ux_documents_voucher_no ON dbo.documents (voucher_no)
        WHERE voucher_no IS NOT NULL
    """,
    # Offer/contract vouchers can exist before the employee record. SQL Server refuses the ALTER
    # while a foreign key uses the column, so the key is dropped and re-created with the same name.
    """
    IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID(N'dbo.documents')
               AND name = N'employee_id' AND is_nullable = 0)
    BEGIN
        DECLARE @fks TABLE (name SYSNAME);
        INSERT INTO @fks (name)
        SELECT fk.name FROM sys.foreign_keys fk
        JOIN sys.foreign_key_columns fkc ON fkc.constraint_object_id = fk.object_id
        JOIN sys.columns col
          ON col.object_id = fkc.parent_object_id AND col.column_id = fkc.parent_column_id
        WHERE fk.parent_object_id = OBJECT_ID(N'dbo.documents') AND col.name = N'employee_id';
        DECLARE @sql NVARCHAR(MAX) = N'';
        SELECT @sql = @sql + N'ALTER TABLE dbo.documents DROP CONSTRAINT ' + QUOTENAME(name) + N';'
        FROM @fks;
        EXEC sp_executesql @sql;
        ALTER TABLE dbo.documents ALTER COLUMN employee_id UNIQUEIDENTIFIER NULL;
        SET @sql = N'';
        SELECT @sql = @sql + N'ALTER TABLE dbo.documents ADD CONSTRAINT ' + QUOTENAME(name)
            + N' FOREIGN KEY (employee_id) REFERENCES dbo.employees (id);' FROM @fks;
        EXEC sp_executesql @sql;
    END
    """,
)


def upgrade() -> None:
    """Create whatever the API's startup code would otherwise create; existing objects are kept."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    for table, (columns, indexes) in _tables().items():
        if table in existing_tables:
            continue
        op.create_table(table, *columns)
        for name, column, unique in indexes:
            op.create_index(name, table, [column], unique=unique)

    for table, columns in COLUMNS.items():
        if table not in existing_tables:
            continue
        present = {c["name"] for c in inspector.get_columns(table)}
        for column in columns:
            if column.name not in present:
                op.add_column(table, column)

    if bind.dialect.name == "mssql":
        for statement in MSSQL_CHANGES:
            op.execute(statement)


def downgrade() -> None:
    """Keep everything: on existing databases these objects predate this revision.

    Dropping them would lose data.
    """
