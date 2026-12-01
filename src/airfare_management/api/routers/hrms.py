"""HRMS add-on API — People home, OM, leave, exit, MSS, payroll export, talent."""

from collections.abc import Callable, Generator
from datetime import date, datetime, UTC
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from airfare_management.api.dependencies import Claims
from airfare_management.application.hrms_service import (
    ensure_default_leave_types,
    ensure_leave_balance,
    inclusive_days,
    seed_onboarding,
    whos_out,
)
from airfare_management.company_ids import CompanyId, enforce_company_scope
from airfare_management.domain.models import DomainError
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.documents import export_workbook
from airfare_management.infrastructure.hrms_schema import (
    HrmsAppraisalCycleRow,
    HrmsAppraisalRow,
    HrmsCandidateRow,
    HrmsJobRow,
    HrmsLeaveBalanceRow,
    HrmsLeaveRequestRow,
    HrmsLeaveTypeRow,
    HrmsOnboardingTaskRow,
    HrmsOrgUnitRow,
    HrmsPositionRow,
    HrmsResignationRow,
)
from airfare_management.infrastructure.schema import CompanyRow, new_id, utc_now
from airfare_management.infrastructure.time_tracking_schema import (
    TtEmployeeShiftRow,
)


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class OrgUnitIn(ApiModel):
    company_id: CompanyId
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=200)
    parent_id: str | None = None


class PositionIn(ApiModel):
    company_id: CompanyId
    code: str = Field(min_length=1, max_length=30)
    title: str = Field(min_length=1, max_length=200)
    org_unit_id: str | None = None


class LeaveTypeIn(ApiModel):
    company_id: CompanyId
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=120)
    paid: bool = True
    annual_days: int = Field(default=30, ge=0, le=365)


class LeaveRequestIn(ApiModel):
    company_id: CompanyId
    employee_id: UUID
    leave_type_id: str
    date_from: date
    date_to: date
    note: str = Field(default="", max_length=500)
    reason: str = Field(default="", max_length=500)


class DecideIn(ApiModel):
    """Accept approve/reject or approved/rejected (UI convenience)."""

    decision: str = Field(min_length=1, max_length=40)
    note: str = Field(default="", max_length=500)


class ResignationDecideIn(ApiModel):
    decision: Literal[
        "approve",
        "reject",
        "approved",
        "rejected",
        "manager_approved",
        "hr_completed",
    ]
    note: str = Field(default="", max_length=500)


class ResignationIn(ApiModel):
    company_id: CompanyId
    employee_id: UUID
    last_working_day: date
    reason: str = Field(default="", max_length=2000)


class JobIn(ApiModel):
    company_id: CompanyId
    title: str = Field(min_length=1, max_length=200)
    department: str = Field(default="", max_length=100)
    description: str = Field(default="", max_length=4000)


class CandidateIn(ApiModel):
    job_id: str
    full_name: str = Field(min_length=1, max_length=200)
    email: str = Field(default="", max_length=200)
    phone: str = Field(default="", max_length=40)
    notes: str = Field(default="", max_length=2000)


class CandidateStageIn(ApiModel):
    stage: Literal["applied", "screen", "interview", "offer", "hired", "rejected"]


class AppraisalCycleIn(ApiModel):
    company_id: CompanyId
    name: str = Field(min_length=1, max_length=120)
    cycle_year: int = Field(ge=2000, le=2200)


class AppraisalIn(ApiModel):
    cycle_id: str
    employee_id: UUID
    goals: str = Field(default="", max_length=4000)
    self_rating: int | None = Field(default=None, ge=1, le=5)
    manager_rating: int | None = Field(default=None, ge=1, le=5)
    feedback: str = Field(default="", max_length=4000)
    status: Literal["draft", "submitted", "completed"] = "draft"


HR_ROLES = ("admin", "hr", "manager", "SYSTEM_ADMIN", "HR_MANAGER")
EDIT_ROLES = ("admin", "hr", "SYSTEM_ADMIN", "HR_MANAGER")
# SoD: bare "manager" must not complete HR exit — do not expand manager→HR_MANAGER here.
_HR_EXIT_POWER = frozenset({"admin", "hr", "SYSTEM_ADMIN", "HR_MANAGER"})


def _normalize_leave_decision(decision: str) -> Literal["approve", "reject"]:
    """Leave only — do not accept resignation tokens (manager_approved / hr_completed)."""
    d = decision.strip().lower()
    if d in ("approve", "approved"):
        return "approve"
    if d in ("reject", "rejected"):
        return "reject"
    raise DomainError("invalid_decision", f"Unknown leave decision: {decision}")


def _normalize_yes_no(decision: str) -> Literal["approve", "reject"]:
    """Backward-compatible alias used by unit tests; prefer _normalize_leave_decision."""
    d = decision.strip().lower()
    if d in ("approve", "approved", "manager_approved", "hr_completed"):
        return "approve"
    if d in ("reject", "rejected"):
        return "reject"
    raise DomainError("invalid_decision", f"Unknown decision: {decision}")


def _gate_company(session: Session, claims: Claims, company_id: str | CompanyId) -> str:
    return enforce_company_scope(
        session,
        roles=claims.roles,
        user_id=str(claims.subject),
        company_id=str(company_id),
    )


def _has_hr_exit_power(claims: Claims) -> bool:
    return bool(set(claims.roles) & _HR_EXIT_POWER)


def _validate_leave_request(
    *,
    session: Session,
    leave_type: HrmsLeaveTypeRow,
    employee_id: UUID,
    date_from: date,
    date_to: date,
    reason: str,
) -> Decimal:
    if date_to < date_from:
        raise DomainError("invalid_range", "Leave end must be on or after start.")
    days = inclusive_days(date_from, date_to)
    if days <= 0:
        raise DomainError("invalid_range", "Leave request must cover at least one day.")
    if (
        getattr(leave_type, "max_days_per_request", 0) > 0
        and days > Decimal(getattr(leave_type, "max_days_per_request", 0))
    ):
        raise DomainError(
            "policy_violation",
            f"{leave_type.name} allows max {leave_type.max_days_per_request} day(s) per request.",
        )
    if not bool(getattr(leave_type, "allow_backdated", False)) and date_from < date.today():
        raise DomainError(
            "policy_violation",
            f"{leave_type.name} cannot be requested for past dates.",
        )
    min_notice = int(getattr(leave_type, "min_notice_days", 0) or 0)
    if min_notice > 0 and date_from < date.today().fromordinal(date.today().toordinal() + min_notice):
        raise DomainError(
            "policy_violation",
            f"{leave_type.name} needs at least {min_notice} day(s) notice.",
        )
    overlap = session.scalar(
        select(HrmsLeaveRequestRow).where(
            HrmsLeaveRequestRow.employee_id == employee_id,
            HrmsLeaveRequestRow.status.in_(("pending", "approved")),
            HrmsLeaveRequestRow.date_from <= date_to,
            HrmsLeaveRequestRow.date_to >= date_from,
        )
    )
    if overlap is not None:
        raise DomainError(
            "overlap",
            "Employee already has a pending or approved leave covering those dates.",
        )
    code = (leave_type.code or "").upper()
    if code == "SICK" and days > Decimal(2) and not reason.strip():
        raise DomainError(
            "policy_violation",
            "Sick leave longer than 2 days requires a note / medical remark.",
        )
    return days


def create_hrms_router(
    database: Callable[[], Generator[Session, None, None]],
    authorized: Callable[..., Callable[[Claims], Claims]],
) -> APIRouter:
    router = APIRouter(prefix="/v1/hrms", tags=["hrms"])
    auth = authorized(*HR_ROLES)
    edit = authorized(*EDIT_ROLES)

    @router.get("/people-home")
    def people_home(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> dict[str, Any]:
        cid = _gate_company(session, claims, company_id)
        today = date.today()
        ensure_default_leave_types(session, cid)
        out = whos_out(session, company_id=cid, on_date=today)
        emp_ids = {r.employee_id for r in out}
        names = {
            e.id: e
            for e in session.scalars(
                select(EmployeeRow).where(EmployeeRow.id.in_(emp_ids))
            ).all()
        } if emp_ids else {}
        pending_leave = session.scalars(
            select(HrmsLeaveRequestRow).where(
                HrmsLeaveRequestRow.company_id == cid,
                HrmsLeaveRequestRow.status == "pending",
            )
        ).all()
        pending_exit = session.scalars(
            select(HrmsResignationRow).where(
                HrmsResignationRow.company_id == cid,
                HrmsResignationRow.status.in_(("pending_manager", "pending_hr")),
            )
        ).all()
        from sqlalchemy import func

        headcount = session.scalar(
            select(func.count()).select_from(EmployeeRow).where(
                EmployeeRow.company_id == cid,
                EmployeeRow.deleted_at.is_(None),
                EmployeeRow.active == True,  # noqa: E712
            )
        ) or 0
        assigned = session.scalar(
            select(func.count()).select_from(TtEmployeeShiftRow).where(
                TtEmployeeShiftRow.company_id == cid,
                TtEmployeeShiftRow.deleted_at.is_(None),
            )
        ) or 0
        open_jobs = session.scalar(
            select(func.count()).select_from(HrmsJobRow).where(
                HrmsJobRow.company_id == cid,
                HrmsJobRow.status == "open",
            )
        ) or 0
        return {
            "company_id": cid,
            "as_of": today.isoformat(),
            "headcount": int(headcount),
            "shift_assignments": int(assigned),
            "open_jobs": int(open_jobs),
            "whos_out": [
                {
                    "employee_id": str(r.employee_id),
                    "employee_code": getattr(names.get(r.employee_id), "code", ""),
                    "employee_name": getattr(names.get(r.employee_id), "full_name", ""),
                    "date_from": r.date_from.isoformat(),
                    "date_to": r.date_to.isoformat(),
                    "leave_type_id": r.leave_type_id,
                }
                for r in out
            ],
            "pending_leave": len(list(pending_leave)),
            "pending_resignations": len(list(pending_exit)),
            "pending_approvals": len(list(pending_leave)) + len(list(pending_exit)),
        }

    # —— Org ——
    @router.get("/org-units")
    def list_org_units(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> list[dict[str, Any]]:
        cid = _gate_company(session, claims, company_id)
        rows = session.scalars(
            select(HrmsOrgUnitRow)
            .where(HrmsOrgUnitRow.company_id == cid)
            .order_by(HrmsOrgUnitRow.code)
        )
        return [
            {"id": r.id, "code": r.code, "name": r.name, "parent_id": r.parent_id}
            for r in rows
        ]

    @router.post("/org-units", status_code=201)
    def create_org_unit(
        payload: OrgUnitIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
    ) -> dict[str, Any]:
        cid = _gate_company(session, claims, payload.company_id)
        row = HrmsOrgUnitRow(
            id=new_id(),
            company_id=cid,
            code=payload.code.upper(),
            name=payload.name,
            parent_id=payload.parent_id,
        )
        session.add(row)
        session.flush()
        return {"id": row.id}

    @router.get("/positions")
    def list_positions(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> list[dict[str, Any]]:
        cid = _gate_company(session, claims, company_id)
        rows = session.scalars(
            select(HrmsPositionRow)
            .where(HrmsPositionRow.company_id == cid)
            .order_by(HrmsPositionRow.code)
        )
        return [
            {
                "id": r.id,
                "code": r.code,
                "title": r.title,
                "org_unit_id": r.org_unit_id,
            }
            for r in rows
        ]

    @router.post("/positions", status_code=201)
    def create_position(
        payload: PositionIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
    ) -> dict[str, Any]:
        cid = _gate_company(session, claims, payload.company_id)
        row = HrmsPositionRow(
            id=new_id(),
            company_id=cid,
            code=payload.code.upper(),
            title=payload.title,
            org_unit_id=payload.org_unit_id,
        )
        session.add(row)
        session.flush()
        return {"id": row.id}

    @router.get("/org-chart")
    def org_chart(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> dict[str, Any]:
        cid = _gate_company(session, claims, company_id)
        units = list(
            session.scalars(select(HrmsOrgUnitRow).where(HrmsOrgUnitRow.company_id == cid)).all()
        )
        positions = list(
            session.scalars(select(HrmsPositionRow).where(HrmsPositionRow.company_id == cid)).all()
        )
        employees = list(
            session.scalars(
                select(EmployeeRow).where(
                    EmployeeRow.company_id == cid,
                    EmployeeRow.deleted_at.is_(None),
                    EmployeeRow.active == True,  # noqa: E712
                )
            ).all()
        )
        return {
            "units": [{"id": u.id, "code": u.code, "name": u.name, "parent_id": u.parent_id} for u in units],
            "positions": [
                {"id": p.id, "code": p.code, "title": p.title, "org_unit_id": p.org_unit_id}
                for p in positions
            ],
            "employees": [
                {
                    "id": str(e.id),
                    "code": e.code,
                    "full_name": e.full_name,
                    "position_id": getattr(e, "position_id", None),
                    "reporting_officer_id": e.reporting_officer_id,
                    "designation": e.designation,
                    "department": e.department,
                }
                for e in employees
            ],
        }

    # —— Leave ——
    @router.get("/leave-types")
    def list_leave_types(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> list[dict[str, Any]]:
        cid = _gate_company(session, claims, company_id)
        rows = ensure_default_leave_types(session, cid)
        return [
            {
                "id": r.id,
                "code": r.code,
                "name": r.name,
                "days_per_year": r.days_per_year,
                "annual_days": r.days_per_year,
                "is_paid": r.is_paid,
                "paid": r.is_paid,
                "accrual_mode": getattr(r, "accrual_mode", "upfront"),
                "min_notice_days": int(getattr(r, "min_notice_days", 0) or 0),
                "max_days_per_request": int(getattr(r, "max_days_per_request", 0) or 0),
                "allow_negative_balance": bool(getattr(r, "allow_negative_balance", False)),
                "allow_backdated": bool(getattr(r, "allow_backdated", False)),
            }
            for r in rows
        ]

    @router.post("/leave-types", status_code=201)
    def create_leave_type(
        payload: LeaveTypeIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
    ) -> dict[str, Any]:
        cid = _gate_company(session, claims, payload.company_id)
        existing = session.scalar(
            select(HrmsLeaveTypeRow).where(
                HrmsLeaveTypeRow.company_id == cid,
                HrmsLeaveTypeRow.code == payload.code.strip().upper(),
            )
        )
        if existing:
            existing.name = payload.name
            existing.days_per_year = payload.annual_days
            existing.is_paid = payload.paid
            existing.is_active = True
            existing.accrual_mode = "manual" if payload.annual_days == 0 else "upfront"
            if payload.annual_days == 0:
                existing.allow_negative_balance = True
            session.flush()
            return {"id": existing.id, "code": existing.code}
        row = HrmsLeaveTypeRow(
            id=new_id(),
            company_id=cid,
            code=payload.code.strip().upper(),
            name=payload.name,
            days_per_year=payload.annual_days,
            is_paid=payload.paid,
            accrual_mode="manual" if payload.annual_days == 0 else "upfront",
            min_notice_days=0,
            max_days_per_request=0,
            allow_negative_balance=payload.annual_days == 0,
            allow_backdated=False,
        )
        session.add(row)
        session.flush()
        return {"id": row.id, "code": row.code}

    @router.get("/leave-balances")
    def leave_balances(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
        employee_id: UUID,
        year: int | None = None,
    ) -> list[dict[str, Any]]:
        cid = _gate_company(session, claims, company_id)
        emp = session.get(EmployeeRow, employee_id)
        if emp is None or emp.company_id != cid:
            raise DomainError("not_found", "Employee not found in this company.")
        y = year or date.today().year
        types = ensure_default_leave_types(session, cid)
        out = []
        for lt in types:
            bal = ensure_leave_balance(session, employee_id=employee_id, leave_type=lt, year=y)
            out.append(
                {
                    "leave_type_id": lt.id,
                    "code": lt.code,
                    "name": lt.name,
                    "year": y,
                    "entitled": float(bal.entitled),
                    "used": float(bal.used),
                    "remaining": float(bal.entitled - bal.used),
                }
            )
        return out

    @router.get("/leave-requests")
    def list_leave_requests(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        cid = _gate_company(session, claims, company_id)
        q = select(HrmsLeaveRequestRow).where(HrmsLeaveRequestRow.company_id == cid)
        if status:
            q = q.where(HrmsLeaveRequestRow.status == status)
        rows = session.scalars(q.order_by(HrmsLeaveRequestRow.created_at.desc())).all()
        emps = {
            e.id: e
            for e in session.scalars(
                select(EmployeeRow).where(EmployeeRow.id.in_({r.employee_id for r in rows} or {UUID(int=0)}))
            ).all()
        } if rows else {}
        return [
            {
                "id": r.id,
                "employee_id": str(r.employee_id),
                "employee_code": getattr(emps.get(r.employee_id), "code", ""),
                "employee_name": getattr(emps.get(r.employee_id), "full_name", ""),
                "leave_type_id": r.leave_type_id,
                "date_from": r.date_from.isoformat(),
                "date_to": r.date_to.isoformat(),
                "days": float(r.days),
                "status": r.status,
                "note": r.note,
                "reason": r.note,
            }
            for r in rows
        ]

    @router.post("/leave-requests", status_code=201)
    def create_leave_request(
        payload: LeaveRequestIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
    ) -> dict[str, Any]:
        cid = _gate_company(session, claims, payload.company_id)
        emp = session.get(EmployeeRow, payload.employee_id)
        if emp is None or emp.company_id != cid or emp.deleted_at is not None:
            raise DomainError("not_found", "Employee not found in this company.")
        lt = session.get(HrmsLeaveTypeRow, payload.leave_type_id)
        if lt is None or lt.company_id != cid:
            raise DomainError("not_found", "Leave type not found.")
        days = _validate_leave_request(
            session=session,
            leave_type=lt,
            employee_id=payload.employee_id,
            date_from=payload.date_from,
            date_to=payload.date_to,
            reason=(payload.note or payload.reason or ""),
        )
        bal = ensure_leave_balance(
            session,
            employee_id=payload.employee_id,
            leave_type=lt,
            year=payload.date_from.year,
        )
        if (
            lt.days_per_year > 0
            and not bool(getattr(lt, "allow_negative_balance", False))
            and bal.used + days > bal.entitled
        ):
            raise DomainError(
                "insufficient_balance",
                f"Not enough {lt.name} balance ({float(bal.entitled - bal.used)} left).",
            )
        row = HrmsLeaveRequestRow(
            id=new_id(),
            company_id=cid,
            employee_id=payload.employee_id,
            leave_type_id=payload.leave_type_id,
            date_from=payload.date_from,
            date_to=payload.date_to,
            days=days,
            status="pending",
            note=(payload.note or payload.reason or "").strip(),
        )
        session.add(row)
        session.flush()
        return {"id": row.id, "days": float(days)}

    @router.post("/leave-requests/{request_id}/decide")
    def decide_leave(
        request_id: str,
        payload: DecideIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
    ) -> dict[str, Any]:
        row = session.get(HrmsLeaveRequestRow, request_id)
        if row is None or row.status != "pending":
            raise DomainError("not_found", "Pending leave request not found.")
        _gate_company(session, claims, row.company_id)
        verdict = _normalize_leave_decision(payload.decision)
        row.status = "approved" if verdict == "approve" else "rejected"
        row.decided_by = str(claims.subject)
        row.decided_at = utc_now()
        if payload.note:
            row.note = (row.note + " | " + payload.note).strip(" |")
        if row.status == "approved":
            from airfare_management.application.tt_workplace import (
                absence_type_for_leave_code,
                apply_leave_to_attendance,
            )

            lt = session.get(HrmsLeaveTypeRow, row.leave_type_id)
            if lt:
                bal = ensure_leave_balance(
                    session,
                    employee_id=row.employee_id,
                    leave_type=lt,
                    year=row.date_from.year,
                )
                bal.used = Decimal(bal.used) + Decimal(row.days)
            # Fail closed: leave approval must write tt_absence and recompute On Leave.
            apply_leave_to_attendance(
                session,
                company_id=row.company_id,
                employee_id=str(row.employee_id),
                date_from=row.date_from,
                date_to=row.date_to,
                absence_type=absence_type_for_leave_code(lt.code if lt else None),
                note=f"HRMS leave {row.id}",
                actor=str(claims.subject),
            )
        session.flush()
        return {"id": row.id, "status": row.status}

    @router.get("/whos-out")
    def whos_out_api(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
        on_date: date | None = None,
    ) -> dict[str, Any]:
        cid = _gate_company(session, claims, company_id)
        day = on_date or date.today()
        rows = whos_out(session, company_id=cid, on_date=day)
        types = {t.id: t for t in ensure_default_leave_types(session, cid)}
        emps = {
            e.id: e
            for e in session.scalars(
                select(EmployeeRow).where(EmployeeRow.id.in_({r.employee_id for r in rows} or {UUID(int=0)}))
            ).all()
        } if rows else {}
        people = [
            {
                "employee_id": str(r.employee_id),
                "employee_code": getattr(emps.get(r.employee_id), "code", ""),
                "employee_name": getattr(emps.get(r.employee_id), "full_name", ""),
                "date_from": r.date_from.isoformat(),
                "date_to": r.date_to.isoformat(),
                "leave_type": getattr(types.get(r.leave_type_id), "name", "Leave"),
            }
            for r in rows
        ]
        return {"as_of": day.isoformat(), "people": people}

    # —— Exit ——
    @router.get("/resignations")
    def list_resignations(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> list[dict[str, Any]]:
        cid = _gate_company(session, claims, company_id)
        rows = session.scalars(
            select(HrmsResignationRow)
            .where(HrmsResignationRow.company_id == cid)
            .order_by(HrmsResignationRow.created_at.desc())
        ).all()
        emps = {
            e.id: e
            for e in session.scalars(
                select(EmployeeRow).where(EmployeeRow.id.in_({r.employee_id for r in rows} or {UUID(int=0)}))
            ).all()
        } if rows else {}
        return [
            {
                "id": r.id,
                "employee_id": str(r.employee_id),
                "employee_code": getattr(emps.get(r.employee_id), "code", ""),
                "employee_name": getattr(emps.get(r.employee_id), "full_name", ""),
                "last_working_day": r.last_working_day.isoformat(),
                "reason": r.reason,
                "status": r.status,
            }
            for r in rows
        ]

    @router.post("/resignations", status_code=201)
    def create_resignation(
        payload: ResignationIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
    ) -> dict[str, Any]:
        cid = _gate_company(session, claims, payload.company_id)
        emp = session.get(EmployeeRow, payload.employee_id)
        if emp is None or emp.company_id != cid or emp.deleted_at is not None:
            raise DomainError("not_found", "Employee not found in this company.")
        row = HrmsResignationRow(
            id=new_id(),
            company_id=cid,
            employee_id=payload.employee_id,
            last_working_day=payload.last_working_day,
            reason=payload.reason,
            status="pending_manager",
        )
        session.add(row)
        session.flush()
        return {"id": row.id}

    @router.post("/resignations/{resignation_id}/decide")
    def decide_resignation(
        resignation_id: str,
        payload: ResignationDecideIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
    ) -> dict[str, Any]:
        """SoD: any HR role may manager-approve; HR exit completion needs HR/admin power.

        Client ``as_role`` is ignored — role is derived from claims + decision + status.
        """
        row = session.get(HrmsResignationRow, resignation_id)
        if row is None:
            raise DomainError("not_found", "Resignation not found.")
        _gate_company(session, claims, row.company_id)
        decision = payload.decision.strip().lower()
        wants_hr = decision in ("hr_completed",) or (
            decision in ("approve", "approved") and row.status == "pending_hr"
        )
        wants_mgr = decision in ("manager_approved",) or (
            decision in ("approve", "approved") and row.status == "pending_manager"
        )
        is_reject = decision in ("reject", "rejected")

        if wants_hr or (is_reject and row.status == "pending_hr"):
            if not _has_hr_exit_power(claims):
                raise DomainError(
                    "forbidden",
                    "HR completion / HR reject requires HR or admin role.",
                )
            role: Literal["manager", "hr"] = "hr"
        elif wants_mgr or (is_reject and row.status == "pending_manager"):
            role = "manager"
        else:
            raise DomainError("invalid_decision", f"Cannot apply {decision} while status is {row.status}.")

        if is_reject:
            row.status = "rejected"
            if role == "hr":
                row.hr_note = payload.note
            else:
                row.manager_note = payload.note
        elif role == "manager" and row.status == "pending_manager":
            row.status = "pending_hr"
            row.manager_note = payload.note
        elif role == "hr" and row.status == "pending_hr":
            row.status = "approved"
            row.hr_note = payload.note
            emp = session.get(EmployeeRow, row.employee_id)
            if emp:
                emp.active = False
                emp.employment_status = "terminated"
                emp.updated_at = datetime.now(UTC)
        else:
            raise DomainError("invalid_state", f"Cannot decide as {role} while status is {row.status}.")
        row.updated_at = utc_now()
        session.flush()
        return {"id": row.id, "status": row.status}

    # —— MSS inbox ——
    @router.get("/mss-inbox")
    def mss_inbox(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> dict[str, Any]:
        cid = _gate_company(session, claims, company_id)
        leaves = list(
            session.scalars(
                select(HrmsLeaveRequestRow).where(
                    HrmsLeaveRequestRow.company_id == cid,
                    HrmsLeaveRequestRow.status == "pending",
                )
            ).all()
        )
        resignations = list(
            session.scalars(
                select(HrmsResignationRow).where(
                    HrmsResignationRow.company_id == cid,
                    HrmsResignationRow.status.in_(("pending_manager", "pending_hr")),
                )
            ).all()
        )
        emp_ids = {r.employee_id for r in leaves} | {r.employee_id for r in resignations}
        emps = {
            e.id: e
            for e in session.scalars(select(EmployeeRow).where(EmployeeRow.id.in_(emp_ids or {UUID(int=0)}))).all()
        } if emp_ids else {}
        return {
            "leave": [
                {
                    "id": r.id,
                    "employee_id": str(r.employee_id),
                    "employee_code": getattr(emps.get(r.employee_id), "code", ""),
                    "employee_name": getattr(emps.get(r.employee_id), "full_name", ""),
                    "date_from": r.date_from.isoformat(),
                    "date_to": r.date_to.isoformat(),
                    "days": float(r.days),
                    "reason": r.note,
                    "status": r.status,
                }
                for r in leaves
            ],
            "resignations": [
                {
                    "id": r.id,
                    "employee_id": str(r.employee_id),
                    "employee_code": getattr(emps.get(r.employee_id), "code", ""),
                    "employee_name": getattr(emps.get(r.employee_id), "full_name", ""),
                    "last_working_day": r.last_working_day.isoformat(),
                    "reason": r.reason,
                    "status": r.status,
                }
                for r in resignations
            ],
            "counts": {"leave": len(leaves), "resignations": len(resignations)},
        }

    # —— Payroll export ——
    @router.get("/payroll-export")
    def payroll_export(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
        company_id: CompanyId,
        format: Literal["json", "xlsx"] = "json",
    ) -> Any:
        cid = _gate_company(session, claims, company_id)
        rows = session.scalars(
            select(EmployeeRow).where(
                EmployeeRow.company_id == cid,
                EmployeeRow.deleted_at.is_(None),
                EmployeeRow.active == True,  # noqa: E712
            ).order_by(EmployeeRow.code)
        ).all()
        records = []
        for e in rows:
            basic = float(e.basic_salary or 0)
            hra = float(getattr(e, "hra", None) or 0)
            sda = float(getattr(e, "special_duty_allowance", None) or 0)
            total = float(e.monthly_salary) if e.monthly_salary is not None else basic + hra + sda
            records.append(
                {
                    "code": e.code,
                    "full_name": e.full_name,
                    "basic_salary": basic,
                    "hra": hra,
                    "special_duty_allowance": sda,
                    "monthly_total": total,
                    "sio_number": getattr(e, "sio_number", "") or "",
                    "bank_iban": getattr(e, "bank_iban", "") or "",
                    "cpr_no": e.cpr_no or "",
                    "department": e.department or "",
                    "designation": e.designation or "",
                }
            )
        if format == "xlsx":
            cols = (
                "code",
                "full_name",
                "basic_salary",
                "hra",
                "special_duty_allowance",
                "monthly_total",
                "sio_number",
                "bank_iban",
                "cpr_no",
                "department",
                "designation",
            )
            data = export_workbook("PayrollExport", cols, records)
            return Response(
                content=data,
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": 'attachment; filename="payroll-export.xlsx"'},
            )
        company = session.get(CompanyRow, cid)
        return {
            "company_id": cid,
            "company_name": company.name if company else "",
            "as_of": date.today().isoformat(),
            "count": len(records),
            "rows": records,
        }

    # —— Talent ——
    @router.get("/jobs")
    def list_jobs(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> list[dict[str, Any]]:
        cid = _gate_company(session, claims, company_id)
        rows = session.scalars(
            select(HrmsJobRow)
            .where(HrmsJobRow.company_id == cid)
            .order_by(HrmsJobRow.created_at.desc())
        )
        return [
            {
                "id": r.id,
                "title": r.title,
                "department": r.department,
                "status": r.status,
                "description": r.description,
            }
            for r in rows
        ]

    @router.post("/jobs", status_code=201)
    def create_job(
        payload: JobIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
    ) -> dict[str, Any]:
        cid = _gate_company(session, claims, payload.company_id)
        row = HrmsJobRow(
            id=new_id(),
            company_id=cid,
            title=payload.title,
            department=payload.department,
            description=payload.description,
            status="open",
        )
        session.add(row)
        session.flush()
        return {"id": row.id}

    @router.get("/candidates")
    def list_candidates(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        job_id: str | None = None,
        company_id: CompanyId | None = None,
    ) -> list[dict[str, Any]]:
        q = select(HrmsCandidateRow)
        if job_id:
            job = session.get(HrmsJobRow, job_id)
            if job is None:
                return []
            _gate_company(session, claims, job.company_id)
            q = q.where(HrmsCandidateRow.job_id == job_id)
        elif company_id:
            cid = _gate_company(session, claims, company_id)
            job_ids = [
                j.id
                for j in session.scalars(
                    select(HrmsJobRow).where(HrmsJobRow.company_id == cid)
                ).all()
            ]
            if not job_ids:
                return []
            q = q.where(HrmsCandidateRow.job_id.in_(job_ids))
        else:
            return []
        rows = session.scalars(q.order_by(HrmsCandidateRow.created_at.desc())).all()
        return [
            {
                "id": r.id,
                "job_id": r.job_id,
                "full_name": r.full_name,
                "email": r.email,
                "phone": r.phone,
                "stage": r.stage,
                "notes": r.notes,
                "hired_employee_id": str(r.hired_employee_id) if r.hired_employee_id else None,
            }
            for r in rows
        ]

    @router.post("/candidates", status_code=201)
    def create_candidate(
        payload: CandidateIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
    ) -> dict[str, Any]:
        job = session.get(HrmsJobRow, payload.job_id)
        if job is None:
            raise DomainError("not_found", "Job not found.")
        _gate_company(session, claims, job.company_id)
        row = HrmsCandidateRow(
            id=new_id(),
            job_id=payload.job_id,
            full_name=payload.full_name,
            email=payload.email,
            phone=payload.phone,
            notes=payload.notes,
            stage="applied",
        )
        session.add(row)
        session.flush()
        return {"id": row.id}

    @router.post("/candidates/{candidate_id}/stage")
    def set_candidate_stage(
        candidate_id: str,
        payload: CandidateStageIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
    ) -> dict[str, Any]:
        row = session.get(HrmsCandidateRow, candidate_id)
        if row is None:
            raise DomainError("not_found", "Candidate not found.")
        job = session.get(HrmsJobRow, row.job_id)
        if job is None:
            raise DomainError("not_found", "Job not found.")
        _gate_company(session, claims, job.company_id)
        row.stage = payload.stage
        session.flush()
        return {"id": row.id, "stage": row.stage}

    @router.get("/onboarding/{employee_id}")
    def get_onboarding(
        employee_id: UUID,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
    ) -> list[dict[str, Any]]:
        emp = session.get(EmployeeRow, employee_id)
        if emp is None or emp.deleted_at is not None:
            raise DomainError("not_found", "Employee not found.")
        _gate_company(session, claims, emp.company_id)
        rows = seed_onboarding(session, employee_id)
        return [
            {"id": r.id, "title": r.title, "is_done": r.is_done, "sort_order": r.sort_order}
            for r in sorted(rows, key=lambda x: x.sort_order)
        ]

    @router.post("/onboarding/{task_id}/toggle")
    def toggle_onboarding(
        task_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
    ) -> dict[str, Any]:
        row = session.get(HrmsOnboardingTaskRow, task_id)
        if row is None:
            raise DomainError("not_found", "Task not found.")
        emp = session.get(EmployeeRow, row.employee_id)
        if emp is None:
            raise DomainError("not_found", "Employee not found.")
        _gate_company(session, claims, emp.company_id)
        row.is_done = not row.is_done
        session.flush()
        return {"id": row.id, "is_done": row.is_done}

    @router.get("/appraisal-cycles")
    def list_cycles(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> list[dict[str, Any]]:
        cid = _gate_company(session, claims, company_id)
        rows = session.scalars(
            select(HrmsAppraisalCycleRow)
            .where(HrmsAppraisalCycleRow.company_id == cid)
            .order_by(HrmsAppraisalCycleRow.cycle_year.desc())
        )
        return [
            {"id": r.id, "name": r.name, "cycle_year": r.cycle_year, "status": r.status}
            for r in rows
        ]

    @router.post("/appraisal-cycles", status_code=201)
    def create_cycle(
        payload: AppraisalCycleIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit)],
    ) -> dict[str, Any]:
        cid = _gate_company(session, claims, payload.company_id)
        row = HrmsAppraisalCycleRow(
            id=new_id(),
            company_id=cid,
            name=payload.name,
            cycle_year=payload.cycle_year,
            status="open",
        )
        session.add(row)
        session.flush()
        return {"id": row.id}

    @router.get("/appraisals")
    def list_appraisals(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        cycle_id: str | None = None,
        company_id: CompanyId | None = None,
    ) -> list[dict[str, Any]]:
        q = select(HrmsAppraisalRow)
        if cycle_id:
            cycle = session.get(HrmsAppraisalCycleRow, cycle_id)
            if cycle is None:
                return []
            _gate_company(session, claims, cycle.company_id)
            q = q.where(HrmsAppraisalRow.cycle_id == cycle_id)
        elif company_id:
            cid = _gate_company(session, claims, company_id)
            cycle_ids = [
                c.id
                for c in session.scalars(
                    select(HrmsAppraisalCycleRow).where(
                        HrmsAppraisalCycleRow.company_id == cid
                    )
                ).all()
            ]
            if not cycle_ids:
                return []
            q = q.where(HrmsAppraisalRow.cycle_id.in_(cycle_ids))
        else:
            return []
        rows = session.scalars(q).all()
        return [
            {
                "id": r.id,
                "cycle_id": r.cycle_id,
                "employee_id": str(r.employee_id),
                "goals": r.goals,
                "self_rating": r.self_rating,
                "manager_rating": r.manager_rating,
                "status": r.status,
                "feedback": r.feedback,
            }
            for r in rows
        ]

    @router.post("/appraisals", status_code=201)
    def upsert_appraisal(
        payload: AppraisalIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
    ) -> dict[str, Any]:
        cycle = session.get(HrmsAppraisalCycleRow, payload.cycle_id)
        if cycle is None:
            raise DomainError("not_found", "Appraisal cycle not found.")
        cid = _gate_company(session, claims, cycle.company_id)
        emp = session.get(EmployeeRow, payload.employee_id)
        if emp is None or emp.company_id != cid:
            raise DomainError("not_found", "Employee not found in this company.")
        row = session.scalar(
            select(HrmsAppraisalRow).where(
                HrmsAppraisalRow.cycle_id == payload.cycle_id,
                HrmsAppraisalRow.employee_id == payload.employee_id,
            )
        )
        if row is None:
            row = HrmsAppraisalRow(
                id=new_id(),
                cycle_id=payload.cycle_id,
                employee_id=payload.employee_id,
            )
            session.add(row)
        row.goals = payload.goals
        row.self_rating = payload.self_rating
        row.manager_rating = payload.manager_rating
        row.feedback = payload.feedback
        row.status = payload.status
        row.updated_at = utc_now()
        session.flush()
        return {"id": row.id, "status": row.status}

    return router
