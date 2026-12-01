"""Smart Payroll documents — Frappe-style chain with SAP PCC run control.

salary_component → salary_structure → assignment → period → run → payslip.
Country packs attach via structure.country_code; engine stays country-neutral.
"""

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
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from airfare_management.infrastructure.database import Base
from airfare_management.infrastructure.schema import new_id, utc_now


class PayrollComponentRow(Base):
    """Reusable earning / deduction / employer_cost / statutory component."""

    __tablename__ = "payroll_component"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_payroll_comp_code"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # earning | deduction | employer_cost | statutory
    component_type: Mapped[str] = mapped_column(String(20), nullable=False)
    is_taxable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class PayrollStructureRow(Base):
    __tablename__ = "payroll_structure"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_payroll_struct_code"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="BHD", nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), default="BH", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class PayrollStructureLineRow(Base):
    """Ordered formula lines inside a structure.

    amount_mode: fixed | percent_of_basic | formula
    formula examples: BASIC, HRA, OT_HOURS * (BASIC/30/8) * 1.25, SIO_EE
    """

    __tablename__ = "payroll_structure_line"
    __table_args__ = (
        UniqueConstraint("structure_id", "component_id", name="uq_payroll_struct_comp"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    structure_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("payroll_structure.id"), nullable=False
    )
    component_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("payroll_component.id"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    amount_mode: Mapped[str] = mapped_column(String(30), default="fixed", nullable=False)
    amount_value: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=0, nullable=False)
    formula: Mapped[str] = mapped_column(String(500), default="", nullable=False)


class PayrollAssignmentRow(Base):
    __tablename__ = "payroll_assignment"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    employee_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    structure_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("payroll_structure.id"), nullable=False
    )
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class PayrollPeriodRow(Base):
    """Pay calendar period — open → locked (run started) → closed."""

    __tablename__ = "payroll_period"
    __table_args__ = (
        UniqueConstraint("company_id", "period_code", name="uq_payroll_period_code"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    period_code: Mapped[str] = mapped_column(String(20), nullable=False)  # 2026-03
    date_from: Mapped[date] = mapped_column(Date, nullable=False)
    date_to: Mapped[date] = mapped_column(Date, nullable=False)
    # open | locked | closed
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), default="BH", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class PayrollRunRow(Base):
    """One calculation attempt for a period — draft → review → approved → posted."""

    __tablename__ = "payroll_run"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    period_id: Mapped[str] = mapped_column(String(36), ForeignKey("payroll_period.id"), nullable=False)
    run_type: Mapped[str] = mapped_column(String(20), default="regular", nullable=False)
    # draft | review | approved | posted | cancelled
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    employee_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    gross_total: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=0, nullable=False)
    deduction_total: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=0, nullable=False)
    net_total: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=0, nullable=False)
    employer_cost_total: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=0, nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(100))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str] = mapped_column(String(500), default="", nullable=False)


class PayrollInputRow(Base):
    """Period variable inputs (attendance-derived or manual)."""

    __tablename__ = "payroll_input"
    __table_args__ = (
        UniqueConstraint(
            "period_id", "employee_id", "input_code", name="uq_payroll_input_emp_code"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    period_id: Mapped[str] = mapped_column(String(36), ForeignKey("payroll_period.id"), nullable=False)
    employee_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    # OT_HOURS | UNPAID_DAYS | LOP_DAYS | PAID_LEAVE_DAYS | WORKED_DAYS | BONUS | ADJUSTMENT | ...
    input_code: Mapped[str] = mapped_column(String(40), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=0, nullable=False)
    source: Mapped[str] = mapped_column(String(30), default="attendance", nullable=False)
    note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class PayrollPayslipRow(Base):
    __tablename__ = "payroll_payslip"
    __table_args__ = (
        UniqueConstraint("run_id", "employee_id", name="uq_payroll_payslip_run_emp"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(String(36), ForeignKey("payroll_run.id"), nullable=False)
    company_id: Mapped[str] = mapped_column(String(36), ForeignKey("companies.id"), nullable=False)
    employee_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("employees.id"), nullable=False)
    employee_code: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    employee_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    structure_id: Mapped[str | None] = mapped_column(String(36))
    currency: Mapped[str] = mapped_column(String(3), default="BHD", nullable=False)
    gross: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=0, nullable=False)
    deductions: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=0, nullable=False)
    net: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=0, nullable=False)
    employer_cost: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=0, nullable=False)
    worked_days: Mapped[Decimal] = mapped_column(Numeric(9, 2), default=0, nullable=False)
    payable_days: Mapped[Decimal] = mapped_column(Numeric(9, 2), default=0, nullable=False)
    ot_hours: Mapped[Decimal] = mapped_column(Numeric(9, 2), default=0, nullable=False)
    lop_days: Mapped[Decimal] = mapped_column(Numeric(9, 2), default=0, nullable=False)
    bank_iban: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    sio_number: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class PayrollPayslipLineRow(Base):
    __tablename__ = "payroll_payslip_line"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    payslip_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("payroll_payslip.id"), nullable=False
    )
    component_code: Mapped[str] = mapped_column(String(40), nullable=False)
    component_name: Mapped[str] = mapped_column(String(120), nullable=False)
    component_type: Mapped[str] = mapped_column(String(20), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(19, 4), default=0, nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
