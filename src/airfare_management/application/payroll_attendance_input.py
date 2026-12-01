"""Attendance → payroll input contract (IQ200 time-to-pay bridge).

Maps daily attendance + approved OT + leave into pay codes and a period readiness gate.
Payroll must never invent hours — it only consumes this contract.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from airfare_management.application.tt_report_catalog import classify_day, payroll_days
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.time_tracking_schema import (
    TtAbsenceRow,
    TtAttendanceDayRow,
    TtCorrectionRequestRow,
    TtEvalMessageRow,
    TtOtRequestRow,
    TtShiftRow,
)

# Canonical pay codes consumed by the payroll engine.
PAY_WORK = "WORK"
PAY_HALF = "HALF_DAY"
PAY_PAID_LEAVE = "PAID_LEAVE"
PAY_UNPAID_LEAVE = "UNPAID_LEAVE"
PAY_HOLIDAY = "HOLIDAY"
PAY_WEEKLY_OFF = "WEEKLY_OFF"
PAY_LOP = "LOP"
PAY_MISSING = "MISSING_PUNCH"
PAY_OT = "OT"

_UNPAID_ABSENCE_TYPES = frozenset({"unpaid", "lop", "loss_of_pay", "without_pay"})


def pay_code_for_day(
    *,
    kind: str,
    absence_type: str | None = None,
    leave_is_paid: bool | None = None,
) -> str:
    """Map a classified attendance kind to a payroll day code."""
    if kind in {"present", "late", "on_duty"}:
        return PAY_WORK
    if kind == "half_day":
        return PAY_HALF
    if kind == "holiday":
        return PAY_HOLIDAY
    if kind == "weekly_off":
        return PAY_WEEKLY_OFF
    if kind == "leave":
        if leave_is_paid is False:
            return PAY_UNPAID_LEAVE
        if (absence_type or "").strip().lower() in _UNPAID_ABSENCE_TYPES:
            return PAY_UNPAID_LEAVE
        return PAY_PAID_LEAVE
    if kind == "missing_punch":
        return PAY_MISSING
    if kind in {"absent", "not_started", "no_shift"}:
        return PAY_LOP
    return PAY_LOP


def _day_value(code: str) -> Decimal:
    if code == PAY_HALF:
        return Decimal("0.5")
    if code in {PAY_WORK, PAY_PAID_LEAVE, PAY_HOLIDAY, PAY_WEEKLY_OFF}:
        return Decimal("1")
    return Decimal("0")


def _payable_value(code: str) -> Decimal:
    """Days that count toward monthly salary (worked + paid offs). Unpaid/LOP = 0."""
    if code in {PAY_WORK, PAY_PAID_LEAVE, PAY_HOLIDAY, PAY_WEEKLY_OFF}:
        return Decimal("1")
    if code == PAY_HALF:
        return Decimal("0.5")
    return Decimal("0")


def _load_unpaid_leave_days(
    session: Session, *, company_id: str, date_from: date, date_to: date
) -> set[tuple[str, date]]:
    """(employee_id, work_date) marked unpaid via tt_absence or unpaid HRMS leave types."""
    unpaid: set[tuple[str, date]] = set()
    absences = session.scalars(
        select(TtAbsenceRow).where(
            TtAbsenceRow.company_id == company_id,
            TtAbsenceRow.status == "approved",
            TtAbsenceRow.date_from <= date_to,
            TtAbsenceRow.date_to >= date_from,
        )
    ).all()
    for ab in absences:
        is_unpaid = (ab.absence_type or "").strip().lower() in _UNPAID_ABSENCE_TYPES
        if not is_unpaid:
            continue
        d = max(ab.date_from, date_from)
        end = min(ab.date_to, date_to)
        while d <= end:
            unpaid.add((str(ab.employee_id), d))
            d += timedelta(days=1)

    # HRMS leave types with is_paid=False that overlap the period (via approved requests mirrored as absence).
    return unpaid


def build_attendance_input(
    session: Session,
    *,
    company_id: str,
    date_from: date,
    date_to: date,
) -> dict[str, Any]:
    """Period attendance contract for payroll: daily rows + employee totals + readiness."""
    if date_to < date_from:
        date_from, date_to = date_to, date_from

    now = datetime.now()
    unpaid_days = _load_unpaid_leave_days(
        session, company_id=company_id, date_from=date_from, date_to=date_to
    )

    day_q = (
        select(TtAttendanceDayRow, EmployeeRow, TtShiftRow)
        .join(EmployeeRow, EmployeeRow.id == TtAttendanceDayRow.employee_id)
        .outerjoin(TtShiftRow, TtShiftRow.id == TtAttendanceDayRow.shift_id)
        .where(
            TtAttendanceDayRow.company_id == company_id,
            TtAttendanceDayRow.work_date >= date_from,
            TtAttendanceDayRow.work_date <= date_to,
            EmployeeRow.deleted_at.is_(None),
        )
        .order_by(EmployeeRow.code, TtAttendanceDayRow.work_date)
    )
    rows = session.execute(day_q).all()

    daily: list[dict[str, Any]] = []
    by_emp: dict[str, dict[str, Any]] = {}
    kind_counts: dict[str, int] = defaultdict(int)

    for day, emp, shift in rows:
        kind = classify_day(day, shift, now=now)
        kind_counts[kind] += 1
        emp_key = str(emp.id)
        unpaid = (emp_key, day.work_date) in unpaid_days
        code = pay_code_for_day(
            kind=kind,
            absence_type="unpaid" if unpaid else None,
            leave_is_paid=False if unpaid else None,
        )
        calc_ot = int(day.overtime_minutes or 0)
        appr_ot = int(getattr(day, "approved_overtime_minutes", 0) or 0)
        daily.append(
            {
                "employee_id": emp_key,
                "employee_code": emp.code,
                "employee_name": emp.full_name,
                "work_date": day.work_date.isoformat(),
                "status": day.status,
                "kind": kind,
                "pay_code": code,
                "day_value": float(_day_value(code)),
                "payable_value": float(_payable_value(code)),
                "worked_minutes": int(day.worked_minutes or 0),
                "overtime_minutes": calc_ot,
                "approved_overtime_minutes": appr_ot,
                "late_minutes": int(day.late_minutes or 0),
            }
        )
        bucket = by_emp.get(emp_key)
        if bucket is None:
            bucket = {
                "employee_id": emp_key,
                "employee_code": emp.code,
                "employee_name": emp.full_name,
                "department": emp.department or "",
                "basic_salary": float(emp.basic_salary or 0),
                "hra": float(getattr(emp, "hra", None) or 0),
                "special_duty_allowance": float(getattr(emp, "special_duty_allowance", None) or 0),
                "monthly_salary": float(emp.monthly_salary or 0)
                if emp.monthly_salary is not None
                else None,
                "sio_number": getattr(emp, "sio_number", "") or "",
                "bank_iban": getattr(emp, "bank_iban", "") or "",
                "cpr_no": getattr(emp, "cpr_no", "") or "",
                "worked_days": Decimal("0"),
                "payable_days": Decimal("0"),
                "paid_leave_days": Decimal("0"),
                "unpaid_leave_days": Decimal("0"),
                "lop_days": Decimal("0"),
                "holiday_days": Decimal("0"),
                "weekly_off_days": Decimal("0"),
                "missing_punch_days": 0,
                "calculated_ot_minutes": 0,
                "approved_ot_minutes": 0,
                "pay_codes": defaultdict(int),
            }
            by_emp[emp_key] = bucket

        bucket["pay_codes"][code] += 1
        bucket["worked_days"] += _day_value(code) if code in {PAY_WORK, PAY_HALF} else Decimal("0")
        bucket["payable_days"] += _payable_value(code)
        if code == PAY_PAID_LEAVE:
            bucket["paid_leave_days"] += Decimal("1")
        elif code == PAY_UNPAID_LEAVE:
            bucket["unpaid_leave_days"] += Decimal("1")
        elif code == PAY_LOP:
            bucket["lop_days"] += Decimal("1")
        elif code == PAY_HOLIDAY:
            bucket["holiday_days"] += Decimal("1")
        elif code == PAY_WEEKLY_OFF:
            bucket["weekly_off_days"] += Decimal("1")
        elif code == PAY_MISSING:
            bucket["missing_punch_days"] += 1
        bucket["calculated_ot_minutes"] += calc_ot
        bucket["approved_ot_minutes"] += appr_ot

    employees = []
    for bucket in sorted(by_emp.values(), key=lambda x: x["employee_code"]):
        employees.append(
            {
                "employee_id": bucket["employee_id"],
                "employee_code": bucket["employee_code"],
                "employee_name": bucket["employee_name"],
                "department": bucket["department"],
                "basic_salary": bucket["basic_salary"],
                "hra": bucket["hra"],
                "special_duty_allowance": bucket["special_duty_allowance"],
                "monthly_salary": bucket["monthly_salary"],
                "sio_number": bucket["sio_number"],
                "bank_iban": bucket["bank_iban"],
                "cpr_no": bucket["cpr_no"],
                "worked_days": float(bucket["worked_days"]),
                "payable_days": float(bucket["payable_days"]),
                "paid_leave_days": float(bucket["paid_leave_days"]),
                "unpaid_leave_days": float(bucket["unpaid_leave_days"]),
                "lop_days": float(bucket["lop_days"]),
                "holiday_days": float(bucket["holiday_days"]),
                "weekly_off_days": float(bucket["weekly_off_days"]),
                "missing_punch_days": bucket["missing_punch_days"],
                "calculated_ot_hours": round(bucket["calculated_ot_minutes"] / 60, 2),
                "approved_ot_hours": round(bucket["approved_ot_minutes"] / 60, 2),
                "inputs": {
                    "WORKED_DAYS": float(bucket["worked_days"]),
                    "PAYABLE_DAYS": float(bucket["payable_days"]),
                    "PAID_LEAVE_DAYS": float(bucket["paid_leave_days"]),
                    "UNPAID_DAYS": float(bucket["unpaid_leave_days"]),
                    "LOP_DAYS": float(bucket["lop_days"]),
                    "OT_HOURS": round(bucket["approved_ot_minutes"] / 60, 2),
                    "CALC_OT_HOURS": round(bucket["calculated_ot_minutes"] / 60, 2),
                },
                "pay_codes": dict(bucket["pay_codes"]),
            }
        )

    readiness = period_readiness(
        session,
        company_id=company_id,
        date_from=date_from,
        date_to=date_to,
        employees=employees,
    )

    return {
        "company_id": company_id,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "summary": {
            **{k: int(v) for k, v in payroll_days(dict(kind_counts)).items()},
            "employee_count": len(employees),
            "day_rows": len(daily),
            "approved_ot_hours": round(
                sum(e["approved_ot_hours"] for e in employees), 2
            ),
            "calculated_ot_hours": round(
                sum(e["calculated_ot_hours"] for e in employees), 2
            ),
        },
        "readiness": readiness,
        "employees": employees,
        "daily": daily,
    }


def period_readiness(
    session: Session,
    *,
    company_id: str,
    date_from: date,
    date_to: date,
    employees: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Pre-payroll gate — SAP PCC style blockers before draft run."""
    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    from sqlalchemy import func

    open_eval_n = int(
        session.scalar(
            select(func.count())
            .select_from(TtEvalMessageRow)
            .where(
                TtEvalMessageRow.company_id == company_id,
                TtEvalMessageRow.status == "open",
                TtEvalMessageRow.work_date >= date_from,
                TtEvalMessageRow.work_date <= date_to,
            )
        )
        or 0
    )
    if open_eval_n:
        blockers.append(
            {
                "code": "open_exceptions",
                "count": open_eval_n,
                "message": f"{open_eval_n} open attendance exceptions in period",
            }
        )

    pending_corr_n = int(
        session.scalar(
            select(func.count())
            .select_from(TtCorrectionRequestRow)
            .where(
                TtCorrectionRequestRow.company_id == company_id,
                TtCorrectionRequestRow.status == "pending",
                TtCorrectionRequestRow.work_date >= date_from,
                TtCorrectionRequestRow.work_date <= date_to,
            )
        )
        or 0
    )
    if pending_corr_n:
        blockers.append(
            {
                "code": "pending_corrections",
                "count": pending_corr_n,
                "message": f"{pending_corr_n} pending punch corrections",
            }
        )

    pending_ot_n = int(
        session.scalar(
            select(func.count())
            .select_from(TtOtRequestRow)
            .where(
                TtOtRequestRow.company_id == company_id,
                TtOtRequestRow.status == "pending",
                TtOtRequestRow.work_date >= date_from,
                TtOtRequestRow.work_date <= date_to,
            )
        )
        or 0
    )
    if pending_ot_n:
        warnings.append(
            {
                "code": "pending_ot",
                "count": pending_ot_n,
                "message": f"{pending_ot_n} pending OT requests (only approved OT is payable)",
            }
        )

    missing_n = 0
    no_bank = 0
    no_salary = 0
    if employees is not None:
        for e in employees:
            missing_n += int(e.get("missing_punch_days") or 0)
            if not (e.get("bank_iban") or "").strip():
                no_bank += 1
            basic = float(e.get("basic_salary") or 0)
            monthly = e.get("monthly_salary")
            if basic <= 0 and (monthly is None or float(monthly) <= 0):
                no_salary += 1
    else:
        missing_n = int(
            session.scalar(
                select(func.count())
                .select_from(TtAttendanceDayRow)
                .where(
                    TtAttendanceDayRow.company_id == company_id,
                    TtAttendanceDayRow.work_date >= date_from,
                    TtAttendanceDayRow.work_date <= date_to,
                    or_(
                        TtAttendanceDayRow.status.ilike("%missing%"),
                        and_(
                            TtAttendanceDayRow.first_in.is_(None),
                            TtAttendanceDayRow.last_out.is_not(None),
                        ),
                        and_(
                            TtAttendanceDayRow.first_in.is_not(None),
                            TtAttendanceDayRow.last_out.is_(None),
                        ),
                    ),
                )
            )
            or 0
        )

    if missing_n:
        blockers.append(
            {
                "code": "missing_punch",
                "count": missing_n,
                "message": f"{missing_n} missing-punch day(s) unresolved",
            }
        )
    if no_bank:
        warnings.append(
            {
                "code": "missing_iban",
                "count": no_bank,
                "message": f"{no_bank} employee(s) missing bank IBAN",
            }
        )
    if no_salary:
        blockers.append(
            {
                "code": "missing_salary",
                "count": no_salary,
                "message": f"{no_salary} employee(s) with no basic/monthly salary",
            }
        )

    ready = len(blockers) == 0
    return {
        "ready": ready,
        "can_draft": ready,
        "blockers": blockers,
        "warnings": warnings,
    }
