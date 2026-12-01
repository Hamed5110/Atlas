"""HRMS domain helpers — leave days, Who's Out, default leave types, onboarding seeds."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from airfare_management.infrastructure.hrms_schema import (
    HrmsLeaveBalanceRow,
    HrmsLeaveRequestRow,
    HrmsLeaveTypeRow,
    HrmsOnboardingTaskRow,
)
from airfare_management.infrastructure.schema import new_id


DEFAULT_LEAVE_TYPES = (
    {
        "code": "ANNUAL",
        "name": "Annual leave",
        "days": 30,
        "paid": True,
        "accrual_mode": "upfront",
        "min_notice_days": 3,
        "max_days_per_request": 30,
        "allow_negative_balance": False,
        "allow_backdated": False,
    },
    {
        "code": "SICK",
        "name": "Sick leave",
        "days": 15,
        "paid": True,
        "accrual_mode": "upfront",
        "min_notice_days": 0,
        "max_days_per_request": 7,
        "allow_negative_balance": False,
        "allow_backdated": True,
    },
    {
        "code": "CASUAL",
        "name": "Casual leave",
        "days": 7,
        "paid": True,
        "accrual_mode": "upfront",
        "min_notice_days": 1,
        "max_days_per_request": 3,
        "allow_negative_balance": False,
        "allow_backdated": False,
    },
    {
        "code": "UNPAID",
        "name": "Unpaid leave",
        "days": 0,
        "paid": False,
        "accrual_mode": "manual",
        "min_notice_days": 1,
        "max_days_per_request": 0,
        "allow_negative_balance": True,
        "allow_backdated": False,
    },
    {
        "code": "OTHER",
        "name": "Other leave",
        "days": 0,
        "paid": False,
        "accrual_mode": "manual",
        "min_notice_days": 0,
        "max_days_per_request": 0,
        "allow_negative_balance": True,
        "allow_backdated": True,
    },
)

DEFAULT_ONBOARDING = (
    "Collect CPR / passport copies",
    "Assign shift in Time Tracking",
    "Create portal user / WhatsApp on master",
    "Issue offer letter / contract",
    "Bank IBAN & SIO number on employee",
)


def _looks_legacy_default(row: HrmsLeaveTypeRow) -> bool:
    """Detect pre-policy rows created before rule columns existed."""
    return (
        int(getattr(row, "min_notice_days", 0) or 0) == 0
        and int(getattr(row, "max_days_per_request", 0) or 0) == 0
        and bool(getattr(row, "allow_negative_balance", False)) is False
        and bool(getattr(row, "allow_backdated", False)) is False
    )


def inclusive_days(date_from: date, date_to: date) -> Decimal:
    if date_to < date_from:
        return Decimal(0)
    return Decimal((date_to - date_from).days + 1)


def ensure_default_leave_types(session: Session, company_id: str) -> list[HrmsLeaveTypeRow]:
    rows = list(
        session.scalars(
            select(HrmsLeaveTypeRow).where(HrmsLeaveTypeRow.company_id == company_id)
        ).all()
    )
    by_code = {str(r.code).upper(): r for r in rows}
    created: list[HrmsLeaveTypeRow] = []
    for item in DEFAULT_LEAVE_TYPES:
        existing = by_code.get(item["code"])
        if existing is not None:
            # Backfill legacy neutral rows created before rule columns existed.
            existing.accrual_mode = existing.accrual_mode or str(item["accrual_mode"])
            if _looks_legacy_default(existing):
                existing.min_notice_days = int(item["min_notice_days"])
                existing.max_days_per_request = int(item["max_days_per_request"])
                existing.allow_negative_balance = bool(item["allow_negative_balance"])
                existing.allow_backdated = bool(item["allow_backdated"])
            continue
        row = HrmsLeaveTypeRow(
            id=new_id(),
            company_id=company_id,
            code=str(item["code"]),
            name=str(item["name"]),
            days_per_year=int(item["days"]),
            is_paid=bool(item["paid"]),
            is_active=True,
            accrual_mode=str(item["accrual_mode"]),
            min_notice_days=int(item["min_notice_days"]),
            max_days_per_request=int(item["max_days_per_request"]),
            allow_negative_balance=bool(item["allow_negative_balance"]),
            allow_backdated=bool(item["allow_backdated"]),
        )
        session.add(row)
        created.append(row)
    session.flush()
    return list(
        session.scalars(
            select(HrmsLeaveTypeRow).where(HrmsLeaveTypeRow.company_id == company_id)
        ).all()
    )


def ensure_leave_balance(
    session: Session,
    *,
    employee_id: UUID,
    leave_type: HrmsLeaveTypeRow,
    year: int,
) -> HrmsLeaveBalanceRow:
    row = session.scalar(
        select(HrmsLeaveBalanceRow).where(
            HrmsLeaveBalanceRow.employee_id == employee_id,
            HrmsLeaveBalanceRow.leave_type_id == leave_type.id,
            HrmsLeaveBalanceRow.balance_year == year,
        )
    )
    if row:
        return row
    row = HrmsLeaveBalanceRow(
        id=new_id(),
        employee_id=employee_id,
        leave_type_id=leave_type.id,
        balance_year=year,
        entitled=Decimal(leave_type.days_per_year),
        used=Decimal(0),
    )
    session.add(row)
    session.flush()
    return row


def seed_onboarding(session: Session, employee_id: UUID) -> list[HrmsOnboardingTaskRow]:
    existing = session.scalars(
        select(HrmsOnboardingTaskRow).where(HrmsOnboardingTaskRow.employee_id == employee_id)
    ).all()
    if existing:
        return list(existing)
    rows: list[HrmsOnboardingTaskRow] = []
    for i, title in enumerate(DEFAULT_ONBOARDING):
        row = HrmsOnboardingTaskRow(
            id=new_id(),
            employee_id=employee_id,
            title=title,
            is_done=False,
            sort_order=i,
        )
        session.add(row)
        rows.append(row)
    session.flush()
    return rows


def whos_out(
    session: Session,
    *,
    company_id: str,
    on_date: date | None = None,
) -> list[HrmsLeaveRequestRow]:
    day = on_date or date.today()
    return list(
        session.scalars(
            select(HrmsLeaveRequestRow).where(
                HrmsLeaveRequestRow.company_id == company_id,
                HrmsLeaveRequestRow.status == "approved",
                HrmsLeaveRequestRow.date_from <= day,
                HrmsLeaveRequestRow.date_to >= day,
            )
        ).all()
    )


def daterange(date_from: date, date_to: date):
    cur = date_from
    while cur <= date_to:
        yield cur
        cur += timedelta(days=1)
