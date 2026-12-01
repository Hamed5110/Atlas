"""HRMS add-on tables (OM, leave, exit, talent) — BambooHR / Frappe HR / SAP HCM patterns."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from airfare_management.infrastructure.database import Base
from airfare_management.infrastructure.schema import new_id, utc_now


class HrmsOrgUnitRow(Base):
    __tablename__ = "hrms_org_unit"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_hrms_org_company_code"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    parent_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("hrms_org_unit.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class HrmsPositionRow(Base):
    __tablename__ = "hrms_position"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_hrms_pos_company_code"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    org_unit_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("hrms_org_unit.id"))
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class HrmsLeaveTypeRow(Base):
    __tablename__ = "hrms_leave_type"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_hrms_leave_type_code"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    days_per_year: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    is_paid: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    accrual_mode: Mapped[str] = mapped_column(String(20), default="upfront", nullable=False)
    min_notice_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_days_per_request: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    allow_negative_balance: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allow_backdated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class HrmsLeaveBalanceRow(Base):
    __tablename__ = "hrms_leave_balance"
    __table_args__ = (
        UniqueConstraint("employee_id", "leave_type_id", "balance_year", name="uq_hrms_leave_bal"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    employee_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    leave_type_id: Mapped[str] = mapped_column(String(36), ForeignKey("hrms_leave_type.id"), nullable=False)
    balance_year: Mapped[int] = mapped_column(Integer, nullable=False)
    entitled: Mapped[Decimal] = mapped_column(Numeric(9, 2), default=0, nullable=False)
    used: Mapped[Decimal] = mapped_column(Numeric(9, 2), default=0, nullable=False)


class HrmsLeaveRequestRow(Base):
    __tablename__ = "hrms_leave_request"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    employee_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    leave_type_id: Mapped[str] = mapped_column(String(36), ForeignKey("hrms_leave_type.id"), nullable=False)
    date_from: Mapped[date] = mapped_column(Date, nullable=False)
    date_to: Mapped[date] = mapped_column(Date, nullable=False)
    days: Mapped[Decimal] = mapped_column(Numeric(9, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    decided_by: Mapped[str | None] = mapped_column(String(36))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class HrmsResignationRow(Base):
    __tablename__ = "hrms_resignation"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    employee_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    last_working_day: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # pending_manager → pending_hr → approved | rejected
    status: Mapped[str] = mapped_column(String(30), default="pending_manager", nullable=False)
    manager_note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    hr_note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class HrmsJobRow(Base):
    __tablename__ = "hrms_job"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    department: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class HrmsCandidateRow(Base):
    __tablename__ = "hrms_candidate"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(String(36), ForeignKey("hrms_job.id"), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    phone: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    # applied → screen → interview → offer → hired | rejected
    stage: Mapped[str] = mapped_column(String(20), default="applied", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    hired_employee_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class HrmsOnboardingTaskRow(Base):
    __tablename__ = "hrms_onboarding_task"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    employee_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    is_done: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class HrmsAppraisalCycleRow(Base):
    __tablename__ = "hrms_appraisal_cycle"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    cycle_year: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class HrmsAppraisalRow(Base):
    __tablename__ = "hrms_appraisal"
    __table_args__ = (
        UniqueConstraint("cycle_id", "employee_id", name="uq_hrms_appraisal_cycle_emp"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    cycle_id: Mapped[str] = mapped_column(String(36), ForeignKey("hrms_appraisal_cycle.id"), nullable=False)
    employee_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    goals: Mapped[str] = mapped_column(Text, default="", nullable=False)
    self_rating: Mapped[int | None] = mapped_column(Integer)
    manager_rating: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    feedback: Mapped[str] = mapped_column(Text, default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
