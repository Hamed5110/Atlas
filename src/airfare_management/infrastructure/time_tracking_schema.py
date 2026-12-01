"""ORM models for Employee Daily Time Tracking."""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text, Uuid, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from airfare_management.infrastructure.database import Base
from airfare_management.infrastructure.schema import new_id, utc_now


class TtShiftRow(Base):
    __tablename__ = "tt_shift"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_tt_shift_company_code"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    start_time: Mapped[str] = mapped_column(String(8), nullable=False)
    end_time: Mapped[str] = mapped_column(String(8), nullable=False)
    grace_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    half_day_minutes: Mapped[int] = mapped_column(Integer, default=180, nullable=False)
    # Worked minutes below this → Half Day (Focus fMinimumHrsforFullDay).
    full_day_minutes: Mapped[int] = mapped_column(Integer, default=360, nullable=False)
    is_overnight: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # "regular" or "route"; route shifts are worked on single days on top of the regular shift.
    shift_type: Mapped[str] = mapped_column(String(10), default="regular", nullable=False)
    # Comma list of MON..SUN; on these days the shift is a weekly off.
    weekly_off_days: Mapped[str] = mapped_column(String(30), default="", nullable=False)
    ot_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ot_min_minutes: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    # 0 means no daily cap.
    ot_max_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Overtime starts after this many worked minutes; 0 means after the shift length.
    ot_after_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ot_before_shift: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TtEmployeeShiftRow(Base):
    __tablename__ = "tt_employee_shift"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    employee_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    shift_id: Mapped[str] = mapped_column(String(36), ForeignKey("tt_shift.id"), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TtCalendarExceptionRow(Base):
    __tablename__ = "tt_calendar_exception"
    __table_args__ = (UniqueConstraint("company_id", "exception_date", name="uq_tt_cal_company_date"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    exception_date: Mapped[date] = mapped_column(Date, nullable=False)
    exception_type: Mapped[str] = mapped_column(String(20), nullable=False)
    label: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class TtBiometricConnectionRow(Base):
    __tablename__ = "tt_biometric_connection"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), unique=True, nullable=False)
    host: Mapped[str] = mapped_column(String(200), nullable=False)
    port: Mapped[int] = mapped_column(Integer, default=1433, nullable=False)
    database_name: Mapped[str] = mapped_column(String(120), nullable=False)
    username: Mapped[str] = mapped_column(String(120), nullable=False)
    password_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    table_name: Mapped[str] = mapped_column(String(120), default="esslpunchlog", nullable=False)
    trust_server_certificate: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    lookback_hours: Mapped[int] = mapped_column(Integer, default=48, nullable=False)
    last_watermark: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class TtPunchRawRow(Base):
    __tablename__ = "tt_punch_raw"
    __table_args__ = (UniqueConstraint("company_id", "source_punch_id", name="uq_tt_punch_company_source"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    source_punch_id: Mapped[int] = mapped_column(Integer, nullable=False)
    employee_code: Mapped[str] = mapped_column(String(50), nullable=False)
    employee_id: Mapped[UUID | None] = mapped_column(Uuid)
    event_date: Mapped[date] = mapped_column(Date, nullable=False)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    is_manual: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class TtAttendanceDayRow(Base):
    __tablename__ = "tt_attendance_day"
    __table_args__ = (UniqueConstraint("company_id", "employee_id", "work_date", name="uq_tt_att_day"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    employee_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    shift_id: Mapped[str | None] = mapped_column(String(36))
    first_in: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_out: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worked_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    late_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    early_out_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    overtime_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Payable OT from approved tt_ot_request — survives recompute (calculated OT does not overwrite this).
    approved_overtime_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class TtSyncRunRow(Base):
    __tablename__ = "tt_sync_run"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trigger: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    fetched: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    inserted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rejected: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    watermark_before: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    watermark_after: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text)


class TtSyncRejectRow(Base):
    __tablename__ = "tt_sync_reject"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    source_punch_id: Mapped[int] = mapped_column(Integer, nullable=False)
    employee_code: Mapped[str] = mapped_column(String(50), nullable=False)
    reason: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class TtAlertRuleRow(Base):
    __tablename__ = "tt_alert_rule"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    alert_type: Mapped[str] = mapped_column(String(40), nullable=False)
    anchor: Mapped[str] = mapped_column(String(20), nullable=False)
    offset_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    recipients: Mapped[str] = mapped_column(String(40), default="both", nullable=False)
    template_key: Mapped[str] = mapped_column(String(80), nullable=False)
    batch_mode: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class TtAlertLogRow(Base):
    __tablename__ = "tt_alert_log"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "employee_id",
            "work_date",
            "alert_type",
            "recipient",
            name="uq_tt_alert_dedupe",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    employee_id: Mapped[UUID | None] = mapped_column(Uuid)
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    alert_type: Mapped[str] = mapped_column(String(40), nullable=False)
    recipient: Mapped[str] = mapped_column(String(32), nullable=False)
    recipient_role: Mapped[str] = mapped_column(String(20), nullable=False)
    message_body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    fallback_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class TtAlertQueueRow(Base):
    __tablename__ = "tt_alert_queue"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class TtPunchAuditRow(Base):
    __tablename__ = "tt_punch_audit"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    punch_id: Mapped[str] = mapped_column(String(36), nullable=False)
    actor: Mapped[str] = mapped_column(String(100), nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    before_json: Mapped[str] = mapped_column(Text, nullable=False)
    after_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class TtCompanyAlertSettingsRow(Base):
    __tablename__ = "tt_company_alert_settings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), unique=True, nullable=False)
    hr_whatsapp: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    escalation_whatsapp: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    # Extra fixed WhatsApp numbers (newline/comma separated digits) for digest reports.
    extra_whatsapp: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Server-side Auto biometric sync + Auto WhatsApp (JSON); survives browser close.
    auto_jobs_json: Mapped[str] = mapped_column(Text, default="", nullable=False)
    digest_time: Mapped[str] = mapped_column(String(8), default="09:30", nullable=False)
    batch_alerts: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Bahrain", nullable=False)
    wa_provider: Mapped[str] = mapped_column(String(20), default="evolution", nullable=False)
    # Extra minutes AFTER shift grace before WhatsApp late/no-show alerts (default 15).
    alert_buffer_minutes: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    # Late when clocking in more than this many minutes after shift start; applies to every shift.
    late_after_minutes: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    # Early out only beyond this many minutes before shift end (SAP end tolerance / DPTOL).
    early_out_grace_minutes: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class TtAbsenceRow(Base):
    """SAP 2001-lite absence register (approved leave covering attendance days)."""

    __tablename__ = "tt_absence"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False, index=True)
    employee_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False, index=True)
    date_from: Mapped[date] = mapped_column(Date, nullable=False)
    date_to: Mapped[date] = mapped_column(Date, nullable=False)
    absence_type: Mapped[str] = mapped_column(String(30), default="other", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="approved", nullable=False, index=True)
    note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class TtEvalMessageRow(Base):
    """SAP TMW-style evaluation messages from daily recompute."""

    __tablename__ = "tt_eval_message"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False, index=True)
    employee_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False, index=True)
    work_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(20), default="warning", nullable=False)
    message: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[str | None] = mapped_column(String(100))


class TtCorrectionRequestRow(Base):
    """SAP manual time-event correction: request → approve/reject → apply punch."""

    __tablename__ = "tt_correction_request"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False, index=True)
    employee_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False, index=True)
    work_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    requester: Mapped[str] = mapped_column(String(100), nullable=False)
    approver: Mapped[str | None] = mapped_column(String(100))
    decision_note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TtOtRequestRow(Base):
    """Payable overtime approval (calculated OT remains informational until approved)."""

    __tablename__ = "tt_ot_request"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False, index=True)
    employee_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False, index=True)
    work_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    calculated_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    requested_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    approved_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    requester: Mapped[str] = mapped_column(String(100), nullable=False)
    approver: Mapped[str | None] = mapped_column(String(100))
    decision_note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TtWaPdfArtifactRow(Base):
    """Registry of WhatsApp attendance PDF attachments (layout version + disk path)."""

    __tablename__ = "tt_wa_pdf_artifacts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    alert_type: Mapped[str] = mapped_column(String(40), default="test", nullable=False)
    layout_version: Mapped[str] = mapped_column(String(40), nullable=False)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
