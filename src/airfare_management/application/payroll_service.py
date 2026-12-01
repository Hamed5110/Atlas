"""Payroll orchestration — periods, seed structures, draft/approve runs (SAP PCC style)."""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from airfare_management.application.payroll_attendance_input import build_attendance_input
from airfare_management.application.payroll_engine import (
    StructureLine,
    calculate_payslip,
    default_bahrain_structure_lines,
    money,
)
from airfare_management.domain.models import DomainError
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.payroll_schema import (
    PayrollAssignmentRow,
    PayrollComponentRow,
    PayrollInputRow,
    PayrollPayslipLineRow,
    PayrollPayslipRow,
    PayrollPeriodRow,
    PayrollRunRow,
    PayrollStructureLineRow,
    PayrollStructureRow,
)
from airfare_management.infrastructure.schema import new_id, utc_now


def ensure_default_structure(session: Session, *, company_id: str, country_code: str = "BH") -> str:
    """Idempotent seed of Bahrain (or generic) monthly structure + components."""
    existing = session.scalar(
        select(PayrollStructureRow).where(
            PayrollStructureRow.company_id == company_id,
            PayrollStructureRow.code == "MONTHLY",
        )
    )
    if existing is not None:
        return existing.id

    structure = PayrollStructureRow(
        id=new_id(),
        company_id=company_id,
        code="MONTHLY",
        name="Monthly Salary",
        currency="BHD" if country_code.upper() in {"BH", "BAHRAIN"} else "USD",
        country_code=country_code.upper()[:2] if len(country_code) >= 2 else "BH",
        is_active=True,
    )
    session.add(structure)
    session.flush()

    for blueprint in default_bahrain_structure_lines():
        comp = session.scalar(
            select(PayrollComponentRow).where(
                PayrollComponentRow.company_id == company_id,
                PayrollComponentRow.code == blueprint["code"],
            )
        )
        if comp is None:
            comp = PayrollComponentRow(
                id=new_id(),
                company_id=company_id,
                code=blueprint["code"],
                name=blueprint["name"],
                component_type=blueprint["component_type"],
                is_taxable=blueprint["component_type"] == "earning",
                is_active=True,
            )
            session.add(comp)
            session.flush()
        session.add(
            PayrollStructureLineRow(
                id=new_id(),
                structure_id=structure.id,
                component_id=comp.id,
                sequence=int(blueprint["sequence"]),
                amount_mode=blueprint["amount_mode"],
                amount_value=Decimal(str(blueprint["amount_value"])),
                formula=blueprint["formula"],
            )
        )
    session.flush()
    return structure.id


def ensure_period(
    session: Session,
    *,
    company_id: str,
    year: int,
    month: int,
    country_code: str = "BH",
) -> PayrollPeriodRow:
    code = f"{year:04d}-{month:02d}"
    row = session.scalar(
        select(PayrollPeriodRow).where(
            PayrollPeriodRow.company_id == company_id,
            PayrollPeriodRow.period_code == code,
        )
    )
    if row is not None:
        return row
    last = calendar.monthrange(year, month)[1]
    row = PayrollPeriodRow(
        id=new_id(),
        company_id=company_id,
        period_code=code,
        date_from=date(year, month, 1),
        date_to=date(year, month, last),
        status="open",
        country_code=country_code.upper()[:2],
    )
    session.add(row)
    session.flush()
    return row


def list_periods(session: Session, *, company_id: str) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(PayrollPeriodRow)
        .where(PayrollPeriodRow.company_id == company_id)
        .order_by(PayrollPeriodRow.date_from.desc())
    ).all()
    return [
        {
            "id": r.id,
            "period_code": r.period_code,
            "date_from": r.date_from.isoformat(),
            "date_to": r.date_to.isoformat(),
            "status": r.status,
            "country_code": r.country_code,
        }
        for r in rows
    ]


def _structure_lines(session: Session, structure_id: str) -> list[StructureLine]:
    q = (
        select(PayrollStructureLineRow, PayrollComponentRow)
        .join(PayrollComponentRow, PayrollComponentRow.id == PayrollStructureLineRow.component_id)
        .where(PayrollStructureLineRow.structure_id == structure_id)
        .order_by(PayrollStructureLineRow.sequence)
    )
    out: list[StructureLine] = []
    for line, comp in session.execute(q):
        out.append(
            StructureLine(
                component_code=comp.code,
                component_name=comp.name,
                component_type=comp.component_type,
                sequence=int(line.sequence),
                amount_mode=line.amount_mode,
                amount_value=Decimal(str(line.amount_value or 0)),
                formula=line.formula or "",
            )
        )
    return out


def _assignment_for(
    session: Session, *, company_id: str, employee_id: UUID, on_date: date
) -> PayrollAssignmentRow | None:
    return session.scalar(
        select(PayrollAssignmentRow)
        .where(
            PayrollAssignmentRow.company_id == company_id,
            PayrollAssignmentRow.employee_id == employee_id,
            PayrollAssignmentRow.effective_from <= on_date,
        )
        .order_by(PayrollAssignmentRow.effective_from.desc())
    )


def _auto_assign_all(
    session: Session, *, company_id: str, structure_id: str, on_date: date
) -> int:
    """Assign MONTHLY structure to active employees missing an assignment."""
    emps = session.scalars(
        select(EmployeeRow).where(
            EmployeeRow.company_id == company_id,
            EmployeeRow.deleted_at.is_(None),
        )
    ).all()
    created = 0
    for emp in emps:
        if _assignment_for(session, company_id=company_id, employee_id=emp.id, on_date=on_date):
            continue
        session.add(
            PayrollAssignmentRow(
                id=new_id(),
                company_id=company_id,
                employee_id=emp.id,
                structure_id=structure_id,
                effective_from=on_date.replace(day=1),
            )
        )
        created += 1
    session.flush()
    return created


def sync_attendance_inputs(
    session: Session,
    *,
    company_id: str,
    period: PayrollPeriodRow,
) -> dict[str, Any]:
    """Pull attendance contract into payroll_input rows for the period."""
    payload = build_attendance_input(
        session,
        company_id=company_id,
        date_from=period.date_from,
        date_to=period.date_to,
    )
    # Clear prior attendance-sourced inputs for this period
    existing = session.scalars(
        select(PayrollInputRow).where(
            PayrollInputRow.period_id == period.id,
            PayrollInputRow.source == "attendance",
        )
    ).all()
    for row in existing:
        session.delete(row)
    session.flush()

    written = 0
    for emp in payload["employees"]:
        for code, amount in emp["inputs"].items():
            session.add(
                PayrollInputRow(
                    id=new_id(),
                    company_id=company_id,
                    period_id=period.id,
                    employee_id=UUID(str(emp["employee_id"])),
                    input_code=code,
                    amount=money(amount),
                    source="attendance",
                    note="synced from attendance",
                )
            )
            written += 1
    session.flush()
    return {"inputs_written": written, "readiness": payload["readiness"], "summary": payload["summary"]}


def create_draft_run(
    session: Session,
    *,
    company_id: str,
    period_id: str,
    actor: str,
    force: bool = False,
) -> dict[str, Any]:
    """Calculate a draft payroll run from attendance inputs + salary structures."""
    period = session.get(PayrollPeriodRow, period_id)
    if period is None or period.company_id != company_id:
        raise DomainError("not_found", "Payroll period not found.")
    if period.status == "closed":
        raise DomainError("period_closed", "Period is closed; open an off-cycle run instead.")

    structure_id = ensure_default_structure(
        session, company_id=company_id, country_code=period.country_code
    )
    _auto_assign_all(
        session, company_id=company_id, structure_id=structure_id, on_date=period.date_from
    )

    sync = sync_attendance_inputs(session, company_id=company_id, period=period)
    readiness = sync["readiness"]
    if not readiness.get("ready") and not force:
        raise DomainError(
            "not_ready",
            "Period not ready for payroll: "
            + "; ".join(b["message"] for b in readiness.get("blockers", [])),
        )

    # Cancel prior drafts for same period
    prior = session.scalars(
        select(PayrollRunRow).where(
            PayrollRunRow.period_id == period.id,
            PayrollRunRow.status.in_(("draft", "review")),
        )
    ).all()
    for run in prior:
        run.status = "cancelled"

    lines_by_structure: dict[str, list[StructureLine]] = {
        structure_id: _structure_lines(session, structure_id)
    }

    att = build_attendance_input(
        session,
        company_id=company_id,
        date_from=period.date_from,
        date_to=period.date_to,
    )
    calendar_days = (period.date_to - period.date_from).days + 1

    run = PayrollRunRow(
        id=new_id(),
        company_id=company_id,
        period_id=period.id,
        run_type="regular",
        status="draft",
        created_by=(actor or "")[:100],
        notes="" if readiness.get("ready") else "forced despite readiness blockers",
    )
    session.add(run)
    session.flush()

    gross_t = Decimal("0")
    ded_t = Decimal("0")
    net_t = Decimal("0")
    er_t = Decimal("0")
    count = 0
    payslips_out: list[dict[str, Any]] = []

    for emp in att["employees"]:
        emp_id = UUID(str(emp["employee_id"]))
        assignment = _assignment_for(
            session, company_id=company_id, employee_id=emp_id, on_date=period.date_from
        )
        sid = assignment.structure_id if assignment else structure_id
        if sid not in lines_by_structure:
            lines_by_structure[sid] = _structure_lines(session, sid)
        struct = session.get(PayrollStructureRow, sid)
        result = calculate_payslip(
            lines=lines_by_structure[sid],
            basic=Decimal(str(emp.get("basic_salary") or 0)),
            hra=Decimal(str(emp.get("hra") or 0)),
            sda=Decimal(str(emp.get("special_duty_allowance") or 0)),
            inputs=emp.get("inputs") or {},
            country_code=(struct.country_code if struct else period.country_code),
            calendar_days=calendar_days,
        )
        slip = PayrollPayslipRow(
            id=new_id(),
            run_id=run.id,
            company_id=company_id,
            employee_id=emp_id,
            employee_code=emp.get("employee_code") or "",
            employee_name=emp.get("employee_name") or "",
            structure_id=sid,
            currency=result["currency"],
            gross=money(result["gross"]),
            deductions=money(result["deductions"]),
            net=money(result["net"]),
            employer_cost=money(result["employer_cost"]),
            worked_days=money(result["worked_days"]),
            payable_days=money(result["payable_days"]),
            ot_hours=money(result["ot_hours"]),
            lop_days=money(result["lop_days"]),
            bank_iban=emp.get("bank_iban") or "",
            sio_number=emp.get("sio_number") or "",
        )
        session.add(slip)
        session.flush()
        for line in result["lines"]:
            session.add(
                PayrollPayslipLineRow(
                    id=new_id(),
                    payslip_id=slip.id,
                    component_code=line["component_code"],
                    component_name=line["component_name"],
                    component_type=line["component_type"],
                    amount=money(line["amount"]),
                    sequence=int(line["sequence"]),
                )
            )
        gross_t += money(result["gross"])
        ded_t += money(result["deductions"])
        net_t += money(result["net"])
        er_t += money(result["employer_cost"])
        count += 1
        payslips_out.append(
            {
                "id": slip.id,
                "employee_code": slip.employee_code,
                "employee_name": slip.employee_name,
                "gross": float(slip.gross),
                "deductions": float(slip.deductions),
                "net": float(slip.net),
                "employer_cost": float(slip.employer_cost),
                "ot_hours": float(slip.ot_hours),
                "lop_days": float(slip.lop_days),
                "payable_days": float(slip.payable_days),
            }
        )

    run.employee_count = count
    run.gross_total = money(gross_t)
    run.deduction_total = money(ded_t)
    run.net_total = money(net_t)
    run.employer_cost_total = money(er_t)
    run.status = "review"
    if period.status == "open":
        period.status = "locked"
    session.flush()

    return {
        "run": _run_dict(run, period),
        "readiness": readiness,
        "payslips": payslips_out,
        "summary": sync["summary"],
    }


def approve_run(
    session: Session, *, company_id: str, run_id: str, actor: str
) -> dict[str, Any]:
    run = session.get(PayrollRunRow, run_id)
    if run is None or run.company_id != company_id:
        raise DomainError("not_found", "Payroll run not found.")
    if run.status not in {"draft", "review"}:
        raise DomainError("invalid_status", f"Cannot approve run in status {run.status}.")
    run.status = "approved"
    run.approved_by = (actor or "")[:100]
    run.approved_at = utc_now()
    period = session.get(PayrollPeriodRow, run.period_id)
    session.flush()
    return _run_dict(run, period)


def post_run(session: Session, *, company_id: str, run_id: str) -> dict[str, Any]:
    """Mark approved run as posted (bank/SIO outputs available)."""
    run = session.get(PayrollRunRow, run_id)
    if run is None or run.company_id != company_id:
        raise DomainError("not_found", "Payroll run not found.")
    if run.status != "approved":
        raise DomainError("invalid_status", "Only approved runs can be posted.")
    run.status = "posted"
    period = session.get(PayrollPeriodRow, run.period_id)
    if period is not None:
        period.status = "closed"
    session.flush()
    return _run_dict(run, period)


def get_run_detail(session: Session, *, company_id: str, run_id: str) -> dict[str, Any]:
    run = session.get(PayrollRunRow, run_id)
    if run is None or run.company_id != company_id:
        raise DomainError("not_found", "Payroll run not found.")
    period = session.get(PayrollPeriodRow, run.period_id)
    slips = session.scalars(
        select(PayrollPayslipRow)
        .where(PayrollPayslipRow.run_id == run.id)
        .order_by(PayrollPayslipRow.employee_code)
    ).all()
    return {
        "run": _run_dict(run, period),
        "payslips": [
            {
                "id": s.id,
                "employee_code": s.employee_code,
                "employee_name": s.employee_name,
                "gross": float(s.gross),
                "deductions": float(s.deductions),
                "net": float(s.net),
                "employer_cost": float(s.employer_cost),
                "worked_days": float(s.worked_days),
                "payable_days": float(s.payable_days),
                "ot_hours": float(s.ot_hours),
                "lop_days": float(s.lop_days),
                "bank_iban": s.bank_iban,
                "sio_number": s.sio_number,
            }
            for s in slips
        ],
    }


def list_runs(session: Session, *, company_id: str, period_id: str | None = None) -> list[dict[str, Any]]:
    q = select(PayrollRunRow).where(PayrollRunRow.company_id == company_id)
    if period_id:
        q = q.where(PayrollRunRow.period_id == period_id)
    q = q.order_by(PayrollRunRow.created_at.desc())
    rows = session.scalars(q).all()
    out = []
    for r in rows:
        period = session.get(PayrollPeriodRow, r.period_id)
        out.append(_run_dict(r, period))
    return out


def bank_file_rows(session: Session, *, company_id: str, run_id: str) -> list[dict[str, Any]]:
    detail = get_run_detail(session, company_id=company_id, run_id=run_id)
    if detail["run"]["status"] not in {"approved", "posted"}:
        raise DomainError("not_approved", "Approve the run before generating bank file.")
    return [
        {
            "employee_code": p["employee_code"],
            "employee_name": p["employee_name"],
            "iban": p["bank_iban"],
            "amount": p["net"],
            "currency": detail["run"].get("currency") or "BHD",
        }
        for p in detail["payslips"]
        if p["net"] > 0
    ]


def sio_export_rows(session: Session, *, company_id: str, run_id: str) -> list[dict[str, Any]]:
    detail = get_run_detail(session, company_id=company_id, run_id=run_id)
    if detail["run"]["status"] not in {"approved", "posted"}:
        raise DomainError("not_approved", "Approve the run before SIO export.")
    rows = []
    for p in detail["payslips"]:
        lines = session.scalars(
            select(PayrollPayslipLineRow).where(PayrollPayslipLineRow.payslip_id == p["id"])
        ).all()
        sio_ee = next((float(L.amount) for L in lines if L.component_code == "SIO_EE"), 0.0)
        sio_er = next((float(L.amount) for L in lines if L.component_code == "SIO_ER"), 0.0)
        rows.append(
            {
                "employee_code": p["employee_code"],
                "employee_name": p["employee_name"],
                "sio_number": p["sio_number"],
                "sio_employee": sio_ee,
                "sio_employer": sio_er,
                "gross": p["gross"],
            }
        )
    return rows


def control_center(
    session: Session,
    *,
    company_id: str,
    year: int | None = None,
    month: int | None = None,
) -> dict[str, Any]:
    """Single payload for the Payroll Control Center UI."""
    today = date.today()
    y = year or today.year
    m = month or today.month
    ensure_default_structure(session, company_id=company_id)
    period = ensure_period(session, company_id=company_id, year=y, month=m)
    att = build_attendance_input(
        session,
        company_id=company_id,
        date_from=period.date_from,
        date_to=period.date_to,
    )
    runs = list_runs(session, company_id=company_id, period_id=period.id)
    return {
        "period": {
            "id": period.id,
            "period_code": period.period_code,
            "date_from": period.date_from.isoformat(),
            "date_to": period.date_to.isoformat(),
            "status": period.status,
            "country_code": period.country_code,
        },
        "attendance": att["summary"],
        "readiness": att["readiness"],
        "employees": att["employees"],
        "runs": runs,
        "periods": list_periods(session, company_id=company_id),
    }


def _run_dict(run: PayrollRunRow, period: PayrollPeriodRow | None) -> dict[str, Any]:
    return {
        "id": run.id,
        "period_id": run.period_id,
        "period_code": period.period_code if period else None,
        "run_type": run.run_type,
        "status": run.status,
        "employee_count": run.employee_count,
        "gross_total": float(run.gross_total or 0),
        "deduction_total": float(run.deduction_total or 0),
        "net_total": float(run.net_total or 0),
        "employer_cost_total": float(run.employer_cost_total or 0),
        "created_by": run.created_by,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "approved_by": run.approved_by,
        "approved_at": run.approved_at.isoformat() if run.approved_at else None,
        "currency": "BHD",
    }
