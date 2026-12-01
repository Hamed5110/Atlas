"""Time Tracking module tables + employees.whatsapp_mobile.

Revision ID: 0016_time_tracking
Revises: 0015_finance_gl
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016_time_tracking"
down_revision: str | None = "0015_finance_gl"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if "employees" in sa.inspect(bind).get_table_names():
        cols = _columns("employees")
        if "whatsapp_mobile" not in cols:
            op.add_column(
                "employees",
                sa.Column("whatsapp_mobile", sa.String(32), server_default="", nullable=False),
            )

    if not _table_exists("tt_shift"):
        op.create_table(
            "tt_shift",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("code", sa.String(30), nullable=False),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("start_time", sa.String(8), nullable=False),
            sa.Column("end_time", sa.String(8), nullable=False),
            sa.Column("grace_minutes", sa.Integer(), server_default="0", nullable=False),
            sa.Column("half_day_minutes", sa.Integer(), server_default="240", nullable=False),
            sa.Column("is_overnight", sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("deleted_at", sa.DateTime(timezone=True)),
            sa.UniqueConstraint("company_id", "code", name="uq_tt_shift_company_code"),
        )
        op.create_index("ix_tt_shift_company", "tt_shift", ["company_id"])

    if not _table_exists("tt_employee_shift"):
        op.create_table(
            "tt_employee_shift",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("employee_id", sa.Uuid(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("shift_id", sa.String(36), sa.ForeignKey("tt_shift.id"), nullable=False),
            sa.Column("effective_from", sa.Date(), nullable=False),
            sa.Column("effective_to", sa.Date()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("deleted_at", sa.DateTime(timezone=True)),
        )
        op.create_index("ix_tt_emp_shift_emp", "tt_employee_shift", ["employee_id", "effective_from"])

    if not _table_exists("tt_calendar_exception"):
        op.create_table(
            "tt_calendar_exception",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("exception_date", sa.Date(), nullable=False),
            sa.Column("exception_type", sa.String(20), nullable=False),
            sa.Column("label", sa.String(200), server_default="", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("company_id", "exception_date", name="uq_tt_cal_company_date"),
        )

    if not _table_exists("tt_biometric_connection"):
        op.create_table(
            "tt_biometric_connection",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False, unique=True),
            sa.Column("host", sa.String(200), nullable=False),
            sa.Column("port", sa.Integer(), server_default="1433", nullable=False),
            sa.Column("database_name", sa.String(120), nullable=False),
            sa.Column("username", sa.String(120), nullable=False),
            sa.Column("password_encrypted", sa.Text(), nullable=False),
            sa.Column("table_name", sa.String(120), server_default="esslpunchlog", nullable=False),
            sa.Column("trust_server_certificate", sa.Boolean(), server_default=sa.true(), nullable=False),
            sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
            sa.Column("lookback_hours", sa.Integer(), server_default="48", nullable=False),
            sa.Column("last_watermark", sa.Integer(), server_default="0", nullable=False),
            sa.Column("last_success_at", sa.DateTime(timezone=True)),
            sa.Column("consecutive_failures", sa.Integer(), server_default="0", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    if not _table_exists("tt_punch_raw"):
        op.create_table(
            "tt_punch_raw",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("source_punch_id", sa.Integer(), nullable=False),
            sa.Column("employee_code", sa.String(50), nullable=False),
            sa.Column("employee_id", sa.Uuid()),
            sa.Column("event_date", sa.Date(), nullable=False),
            sa.Column("event_time", sa.DateTime(timezone=True), nullable=False),
            sa.Column("direction", sa.String(10), nullable=False),
            sa.Column("payload_hash", sa.String(64), nullable=False),
            sa.Column("is_manual", sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("company_id", "source_punch_id", name="uq_tt_punch_company_source"),
        )
        op.create_index("ix_tt_punch_emp_day", "tt_punch_raw", ["company_id", "employee_code", "event_date"])

    if not _table_exists("tt_attendance_day"):
        op.create_table(
            "tt_attendance_day",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("employee_id", sa.Uuid(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("work_date", sa.Date(), nullable=False),
            sa.Column("shift_id", sa.String(36)),
            sa.Column("first_in", sa.DateTime(timezone=True)),
            sa.Column("last_out", sa.DateTime(timezone=True)),
            sa.Column("worked_minutes", sa.Integer(), server_default="0", nullable=False),
            sa.Column("late_minutes", sa.Integer(), server_default="0", nullable=False),
            sa.Column("early_out_minutes", sa.Integer(), server_default="0", nullable=False),
            sa.Column("status", sa.String(30), nullable=False),
            sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("company_id", "employee_id", "work_date", name="uq_tt_att_day"),
        )
        op.create_index("ix_tt_att_day_date", "tt_attendance_day", ["company_id", "work_date"])

    if not _table_exists("tt_sync_run"):
        op.create_table(
            "tt_sync_run",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("finished_at", sa.DateTime(timezone=True)),
            sa.Column("trigger", sa.String(20), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("fetched", sa.Integer(), server_default="0", nullable=False),
            sa.Column("inserted", sa.Integer(), server_default="0", nullable=False),
            sa.Column("updated", sa.Integer(), server_default="0", nullable=False),
            sa.Column("skipped", sa.Integer(), server_default="0", nullable=False),
            sa.Column("rejected", sa.Integer(), server_default="0", nullable=False),
            sa.Column("watermark_before", sa.Integer(), server_default="0", nullable=False),
            sa.Column("watermark_after", sa.Integer(), server_default="0", nullable=False),
            sa.Column("error_message", sa.Text()),
        )

    if not _table_exists("tt_sync_reject"):
        op.create_table(
            "tt_sync_reject",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("source_punch_id", sa.Integer(), nullable=False),
            sa.Column("employee_code", sa.String(50), nullable=False),
            sa.Column("reason", sa.String(200), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )

    if not _table_exists("tt_alert_rule"):
        op.create_table(
            "tt_alert_rule",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("alert_type", sa.String(40), nullable=False),
            sa.Column("anchor", sa.String(20), nullable=False),
            sa.Column("offset_minutes", sa.Integer(), server_default="0", nullable=False),
            sa.Column("recipients", sa.String(40), server_default="both", nullable=False),
            sa.Column("template_key", sa.String(80), nullable=False),
            sa.Column("batch_mode", sa.Boolean(), server_default=sa.true(), nullable=False),
            sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    if not _table_exists("tt_alert_log"):
        op.create_table(
            "tt_alert_log",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("employee_id", sa.Uuid()),
            sa.Column("work_date", sa.Date(), nullable=False),
            sa.Column("alert_type", sa.String(40), nullable=False),
            sa.Column("recipient", sa.String(32), nullable=False),
            sa.Column("recipient_role", sa.String(20), nullable=False),
            sa.Column("message_body", sa.Text(), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("fallback_used", sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column("error_message", sa.Text()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "company_id",
                "employee_id",
                "work_date",
                "alert_type",
                "recipient",
                name="uq_tt_alert_dedupe",
            ),
        )

    if not _table_exists("tt_alert_queue"):
        op.create_table(
            "tt_alert_queue",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("payload_json", sa.Text(), nullable=False),
            sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
            sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("status", sa.String(20), server_default="pending", nullable=False),
            sa.Column("last_error", sa.Text()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )

    if not _table_exists("tt_punch_audit"):
        op.create_table(
            "tt_punch_audit",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False),
            sa.Column("punch_id", sa.String(36), nullable=False),
            sa.Column("actor", sa.String(100), nullable=False),
            sa.Column("reason", sa.String(500), nullable=False),
            sa.Column("before_json", sa.Text(), nullable=False),
            sa.Column("after_json", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )

    if not _table_exists("tt_company_alert_settings"):
        op.create_table(
            "tt_company_alert_settings",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("company_id", sa.String(36), sa.ForeignKey("companies.id"), nullable=False, unique=True),
            sa.Column("hr_whatsapp", sa.String(32), server_default="", nullable=False),
            sa.Column("escalation_whatsapp", sa.String(32), server_default="", nullable=False),
            sa.Column("digest_time", sa.String(8), server_default="09:30", nullable=False),
            sa.Column("batch_alerts", sa.Boolean(), server_default=sa.true(), nullable=False),
            sa.Column("timezone", sa.String(64), server_default="Asia/Bahrain", nullable=False),
            sa.Column("wa_provider", sa.String(20), server_default="evolution", nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    for name in (
        "tt_company_alert_settings",
        "tt_punch_audit",
        "tt_alert_queue",
        "tt_alert_log",
        "tt_alert_rule",
        "tt_sync_reject",
        "tt_sync_run",
        "tt_attendance_day",
        "tt_punch_raw",
        "tt_biometric_connection",
        "tt_calendar_exception",
        "tt_employee_shift",
        "tt_shift",
    ):
        if _table_exists(name):
            op.drop_table(name)
    if "employees" in sa.inspect(op.get_bind()).get_table_names():
        if "whatsapp_mobile" in _columns("employees"):
            op.drop_column("employees", "whatsapp_mobile")
