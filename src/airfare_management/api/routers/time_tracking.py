"""Time Tracking API — shifts, sync, attendance grid, alerts, report export."""

from collections.abc import Callable, Generator
from datetime import date, datetime, time, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from airfare_management.api.dependencies import Claims
from airfare_management.company_ids import CompanyId, enforce_company_scope
from airfare_management.application.time_tracking_service import (
    ensure_default_alert_rules,
    evaluate_alerts,
    late_after_minutes,
    normalize_whatsapp_number,
    parse_extra_whatsapp_numbers,
    process_alert_queue,
    recompute_company_day,
    run_sync,
    send_tt_test_whatsapp,
    upsert_company_alert_settings,
)
from airfare_management.application.time_tracking_ops import (
    heal_evolution_before_send,
    probe_biometric_connection,
)
from airfare_management.domain.models import DomainError
from airfare_management.domain.time_attendance import (
    DEFAULT_LATE_AFTER_MINUTES,
    WEEKDAY_CODES,
    format_punch_wall_clock,
    format_weekly_off,
    parse_weekly_off,
    wall_clock,
)
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.documents import export_workbook
from airfare_management.application.tt_attendance_report import (
    HCM_ATTENDANCE_COLUMNS,
    attendance_report_row,
    build_hcm_attendance_pdf,
    late_as_clock,
)
from airfare_management.infrastructure.secret_box import encrypt_secret, decrypt_secret
from airfare_management.infrastructure.schema import CompanyRow, new_id, utc_now
from airfare_management.infrastructure.time_tracking_schema import (
    TtAlertLogRow,
    TtAlertQueueRow,
    TtAlertRuleRow,
    TtAttendanceDayRow,
    TtBiometricConnectionRow,
    TtCalendarExceptionRow,
    TtCompanyAlertSettingsRow,
    TtEmployeeShiftRow,
    TtPunchRawRow,
    TtShiftRow,
    TtSyncRunRow,
)

TT_ROLES = ("admin", "hr", "manager", "SYSTEM_ADMIN", "HR_MANAGER", "auditor")
TT_EDIT = ("admin", "hr", "SYSTEM_ADMIN", "HR_MANAGER")
# Managers approve punch corrections + OT; HR/admin also.
TT_APPROVE = ("admin", "hr", "manager", "SYSTEM_ADMIN", "HR_MANAGER")
TT_PRIVILEGED = frozenset(TT_APPROVE)


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ManagerWhatsappIn(ApiModel):
    company_id: CompanyId
    employee_id: str = Field(min_length=1, max_length=64)
    whatsapp: str = Field(default="", max_length=30)


class ShiftIn(ApiModel):
    company_id: CompanyId
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=120)
    start_time: str = Field(pattern=r"^\d{1,2}:\d{2}$")
    end_time: str = Field(pattern=r"^\d{1,2}:\d{2}$")
    grace_minutes: int = Field(default=0, ge=0, le=240)
    half_day_minutes: int = Field(default=180, ge=0, le=720)
    full_day_minutes: int = Field(default=360, ge=1, le=720)
    is_overnight: bool | None = None
    is_active: bool = True
    shift_type: Literal["regular", "route"] = "regular"
    weekly_off_days: list[Literal["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]] = Field(default_factory=list)
    ot_enabled: bool = False
    ot_min_minutes: int = Field(default=30, ge=0, le=720)
    ot_max_minutes: int = Field(default=0, ge=0, le=1440)
    ot_after_minutes: int = Field(default=0, ge=0, le=1440)
    ot_before_shift: bool = False


class EmpShiftIn(ApiModel):
    company_id: CompanyId
    employee_id: UUID
    shift_id: str
    effective_from: date
    effective_to: date | None = None


class BulkEmpShiftIn(ApiModel):
    """Bulk roster assign — Frappe HR / Talenta / Pletrox pattern: one shift → many employees."""

    company_id: CompanyId
    employee_ids: list[UUID] = Field(min_length=1, max_length=500)
    shift_id: str
    effective_from: date
    effective_to: date | None = None


DELETE_ASSIGNMENTS_PHRASE = "DELETE"


class DeleteAssignmentsIn(ApiModel):
    company_id: CompanyId
    scope: Literal["all", "route"]
    confirm: str = Field(max_length=20)


class EmpShiftUpdateIn(ApiModel):
    """Edit one assignment (Workday Mass Change: shift + effective dates; employee locked)."""

    shift_id: str = Field(min_length=1, max_length=36)
    effective_from: date
    effective_to: date | None = None


class ConnectionTestIn(ApiModel):
    company_id: CompanyId | None = None
    host: str = Field(default="", max_length=200)
    port: int = Field(default=1433, ge=1, le=65535)
    database_name: str = Field(default="", max_length=120)
    username: str = Field(default="", max_length=120)
    password: str = Field(default="", max_length=200)
    table_name: str = Field(default="esslpunchlog", max_length=120)
    trust_server_certificate: bool = True


class ConnectionIn(ApiModel):
    company_id: CompanyId
    host: str = Field(min_length=1, max_length=200)
    port: int = Field(default=1433, ge=1, le=65535)
    database_name: str = Field(min_length=1, max_length=120)
    username: str = Field(min_length=1, max_length=120)
    password: str = Field(default="", max_length=200)
    table_name: str = Field(default="esslpunchlog", max_length=120)
    trust_server_certificate: bool = True
    is_active: bool = True
    lookback_hours: int = Field(default=48, ge=1, le=720)


class AlertSettingsIn(ApiModel):
    company_id: CompanyId
    hr_whatsapp: str = Field(default="", max_length=32)
    escalation_whatsapp: str = Field(default="", max_length=32)
    extra_whatsapp: str = Field(default="", max_length=2000)
    digest_time: str = Field(default="09:30", pattern=r"^\d{2}:\d{2}$")
    batch_alerts: bool = True
    timezone: str = Field(default="Asia/Bahrain", max_length=64)
    wa_provider: Literal["evolution"] = "evolution"
    # Extra minutes after shift grace before WA late/no-show (default 15; Sense/OrangeHRM pattern)
    alert_buffer_minutes: int = Field(default=15, ge=0, le=240)
    # Late when clocking in more than this many minutes after shift start (all shifts).
    late_after_minutes: int = Field(default=15, ge=0, le=240)
    early_out_grace_minutes: int = Field(default=15, ge=0, le=240)


class AbsenceIn(ApiModel):
    company_id: CompanyId
    employee_id: str = Field(min_length=1, max_length=64)
    date_from: date
    date_to: date
    absence_type: Literal["annual", "sick", "unpaid", "other", "airfare_leave"] = "other"
    note: str = Field(default="", max_length=500)


class CorrectionIn(ApiModel):
    company_id: CompanyId
    employee_id: str = Field(min_length=1, max_length=64)
    work_date: date
    kind: Literal["edit_punch", "add_punch", "delete_punch"]
    payload: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(min_length=3, max_length=500)


class CorrectionDecideIn(ApiModel):
    decision: Literal["approve", "reject"]
    note: str = Field(default="", max_length=500)


class OtRequestIn(ApiModel):
    company_id: CompanyId
    employee_id: str = Field(min_length=1, max_length=64)
    work_date: date
    requested_minutes: int = Field(ge=1, le=1440)
    reason: str = Field(min_length=3, max_length=500)


class OtDecideIn(ApiModel):
    decision: Literal["approve", "reject"]
    note: str = Field(default="", max_length=500)
    approved_minutes: int | None = Field(default=None, ge=1, le=1440)


class SendReportsIn(ApiModel):
    """Manual Late / Absent / Present / Full WhatsApp digests for a day or date range.

    Status logic: Late→Late only, Absent→Absent only, Present→Present only,
    Full→all statuses. ``normal`` is accepted as an alias of ``present``.
    ``send_by`` / ``group_by`` apply to Late, Absent, Present, and Full.
    """

    company_id: CompanyId
    work_date: date | None = None
    date_from: date | None = None
    date_to: date | None = None
    reports: list[Literal["late", "absent", "present", "normal", "full"]] = Field(
        default_factory=lambda: ["late", "absent", "present"]
    )
    send_by: Literal["pdf", "chat", "chat_pdf"] = "pdf"
    group_by: Literal["subsection", "company", "reporting_manager", "employee"] = "subsection"
    send_to: Literal["hr", "managers", "both"] = "hr"
    recipients: list[Literal["hr", "managers", "extra", "employees"]] | None = None
    include_managers: bool = False
    only_new: bool = False
    extra_whatsapp: str | None = Field(default=None, max_length=2000)
    sub_section: str = Field(default="", max_length=2000)  # comma multi-select
    department: str = Field(default="", max_length=2000)
    emp_department: str = Field(default="", max_length=2000)
    company_ids: str = Field(
        default="",
        max_length=2000,
        description="Comma list of employee home company ids.",
    )
    employee_id: str = Field(default="", max_length=64)
    status: str = Field(default="", max_length=500)  # comma multi-select


class AutoSyncControlIn(ApiModel):
    company_id: CompanyId
    action: Literal["start", "stop"]
    minutes: int = Field(default=15, ge=1, le=1440)


class AutoWaWindowIn(ApiModel):
    """Daily send window: Time start – Time stop, send every N minutes."""

    start: str = Field(default="", max_length=5, pattern=r"^$|^\d{2}:\d{2}$")
    stop: str = Field(default="", max_length=5, pattern=r"^$|^\d{2}:\d{2}$")
    minutes: int = Field(default=15, ge=1, le=1440)


class AutoWhatsAppControlIn(ApiModel):
    company_id: CompanyId
    action: Literal["start", "stop"]
    minutes: int = Field(default=15, ge=1, le=1440)
    reports: list[Literal["late", "absent", "present", "normal", "full"]] = Field(
        default_factory=lambda: ["late", "absent", "present"]
    )
    recipients: list[Literal["hr", "managers", "extra", "employees"]] = Field(
        default_factory=lambda: ["hr", "extra"]
    )
    send_by: Literal["pdf", "chat", "chat_pdf"] = "pdf"
    group_by: Literal["subsection", "company", "reporting_manager", "employee"] = "subsection"
    only_new: bool = False
    # Auto-only filters (independent of manual Send WhatsApp filters). Empty = All.
    company_ids: str = Field(default="", max_length=2000)
    sub_section: str = Field(default="", max_length=2000)
    department: str = Field(default="", max_length=2000)
    emp_department: str = Field(default="", max_length=2000)
    employee_id: str = Field(default="", max_length=64)
    # Up to 2 windows. Empty / incomplete rows ignored → always-on every minutes.
    windows: list[AutoWaWindowIn] = Field(default_factory=list, max_length=2)


class TestSendIn(ApiModel):
    """Optional form snapshot for test-send. Any provided field overrides DB before send."""

    company_id: CompanyId | None = None
    hr_whatsapp: str | None = Field(default=None, max_length=32)
    escalation_whatsapp: str | None = Field(default=None, max_length=32)
    digest_time: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    batch_alerts: bool | None = None
    timezone: str | None = Field(default=None, max_length=64)
    alert_buffer_minutes: int | None = Field(default=None, ge=0, le=240)
    late_after_minutes: int | None = Field(default=None, ge=0, le=240)


class PunchEditIn(ApiModel):
    event_time: datetime
    direction: Literal["IN", "OUT"]
    reason: str = Field(min_length=3, max_length=500)


class CalendarIn(ApiModel):
    """HCM Events dialog: Start Date + End By (inclusive). One row per day for attendance."""

    company_id: CompanyId
    exception_date: date  # start
    date_to: date | None = None  # end by; omit / same as start = single day
    exception_type: Literal["holiday", "weekly_off"] = "holiday"
    label: str = Field(default="", max_length=200)
    color: str = Field(default="", max_length=20)  # UI hint only; not stored yet


def _workplace_health(session: Session, company_id: str) -> dict[str, Any]:
    from airfare_management.application.tt_workplace import workplace_health_extra

    try:
        return workplace_health_extra(session, company_id=company_id)
    except Exception:  # noqa: BLE001 — new tables may not exist until create_all
        return {
            "open_exceptions": 0,
            "pending_corrections": 0,
            "pending_ot_requests": 0,
            "missing_shift_assignments": 0,
            "on_leave_today": 0,
            "today_status_counts": {},
        }


def _norm_time(value: str) -> str:
    h, m = value.split(":")
    return f"{int(h):02d}:{int(m):02d}"


def _shift_rules(payload: ShiftIn) -> dict[str, Any]:
    return {
        "shift_type": payload.shift_type,
        "weekly_off_days": format_weekly_off(WEEKDAY_CODES.index(d) for d in payload.weekly_off_days),
        "ot_enabled": payload.ot_enabled,
        "ot_min_minutes": payload.ot_min_minutes,
        "ot_max_minutes": payload.ot_max_minutes,
        "ot_after_minutes": payload.ot_after_minutes,
        "ot_before_shift": payload.ot_before_shift,
    }


def _require_active_company(
    session: Session,
    company_id: CompanyId | str,
    claims: Claims | None = None,
) -> CompanyRow:
    """Identity + membership gate — biometric settings only for a real, active company."""
    cid = str(company_id)
    if claims is not None:
        cid = enforce_company_scope(
            session,
            roles=claims.roles,
            user_id=str(claims.subject),
            company_id=cid,
        )
    company = session.get(CompanyRow, cid)
    if company is None or company.deleted_at is not None:
        raise DomainError("company_not_found", "Company was not found.")
    if not company.active:
        raise DomainError("company_inactive", "Company is inactive; choose an active company.")
    return company


def _linked_employee_id(session: Session, claims: Claims) -> UUID | None:
    from airfare_management.infrastructure.schema import UserRow

    user = session.get(UserRow, str(claims.subject))
    if user is None or user.employee_id is None:
        return None
    return user.employee_id


def _require_self_or_privileged(
    session: Session, claims: Claims, employee_id: str | UUID
) -> None:
    """ESS may act only on their linked employee; managers/HR may act for anyone."""
    if claims.roles.intersection(TT_PRIVILEGED):
        return
    linked = _linked_employee_id(session, claims)
    if linked is None or str(linked) != str(employee_id):
        raise DomainError(
            "forbidden",
            "Employees may submit punch/OT requests only for their own profile.",
        )


def create_time_tracking_router(
    database: Callable[[], Generator[Session, None, None]],
    authorized: Callable[..., Callable[[Claims], Claims]],
    authenticated: Callable[[], Claims] | None = None,
) -> APIRouter:
    router = APIRouter(tags=["time-tracking"])
    auth = authorized(*TT_ROLES)
    edit_auth = authorized(*TT_EDIT)
    approve_auth = authorized(*TT_APPROVE)
    # ESS employees (linked account) + staff can request corrections / OT.
    request_auth = authenticated or auth

    @router.get("/v1/time-tracking/shifts")
    def list_shifts(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> list[dict[str, Any]]:
        rows = session.scalars(
            select(TtShiftRow).where(
                TtShiftRow.company_id == str(company_id),
                TtShiftRow.deleted_at.is_(None),
            ).order_by(TtShiftRow.code)
        )
        return [
            {
                "id": r.id,
                "company_id": r.company_id,
                "code": r.code,
                "name": r.name,
                "start_time": r.start_time,
                "end_time": r.end_time,
                "grace_minutes": r.grace_minutes,
                "half_day_minutes": r.half_day_minutes,
                "full_day_minutes": int(getattr(r, "full_day_minutes", None) or r.half_day_minutes or 360),
                "is_overnight": r.is_overnight,
                "is_active": r.is_active,
                "shift_type": r.shift_type or "regular",
                "weekly_off_days": [WEEKDAY_CODES[i] for i in sorted(parse_weekly_off(r.weekly_off_days))],
                "ot_enabled": bool(r.ot_enabled),
                "ot_min_minutes": r.ot_min_minutes,
                "ot_max_minutes": r.ot_max_minutes,
                "ot_after_minutes": r.ot_after_minutes,
                "ot_before_shift": bool(r.ot_before_shift),
            }
            for r in rows
        ]

    @router.post("/v1/time-tracking/shifts", status_code=201)
    def create_shift(
        payload: ShiftIn,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        start = _norm_time(payload.start_time)
        end = _norm_time(payload.end_time)
        overnight = payload.is_overnight if payload.is_overnight is not None else end <= start
        cid = str(payload.company_id)
        now = utc_now()
        row = TtShiftRow(
            id=new_id(),
            company_id=cid,
            code=payload.code.upper(),
            name=payload.name,
            start_time=start,
            end_time=end,
            grace_minutes=payload.grace_minutes,
            half_day_minutes=payload.half_day_minutes,
            full_day_minutes=payload.full_day_minutes,
            is_overnight=overnight,
            is_active=payload.is_active,
            created_at=now,
            updated_at=now,
            **_shift_rules(payload),
        )
        session.add(row)
        session.flush()
        return {"id": row.id, "code": row.code}

    @router.put("/v1/time-tracking/shifts/{shift_id}")
    def update_shift(
        shift_id: str,
        payload: ShiftIn,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        row = session.get(TtShiftRow, shift_id)
        if row is None or row.deleted_at is not None:
            raise DomainError("not_found", "Shift not found.")
        start = _norm_time(payload.start_time)
        end = _norm_time(payload.end_time)
        overnight = payload.is_overnight if payload.is_overnight is not None else end <= start
        row.code = payload.code.upper()
        row.name = payload.name
        row.start_time = start
        row.end_time = end
        row.grace_minutes = payload.grace_minutes
        row.half_day_minutes = payload.half_day_minutes
        row.full_day_minutes = payload.full_day_minutes
        row.is_overnight = overnight
        row.is_active = payload.is_active
        for key, value in _shift_rules(payload).items():
            setattr(row, key, value)
        row.updated_at = utc_now()
        return {"id": row.id, "ok": True}

    @router.delete("/v1/time-tracking/shifts/{shift_id}")
    def deactivate_shift(
        shift_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        row = session.get(TtShiftRow, shift_id)
        if row is None or row.deleted_at is not None:
            raise DomainError("not_found", "Shift not found.")
        now = utc_now()
        row.is_active = False
        row.deleted_at = now
        row.updated_at = now
        return {"id": row.id, "ok": True, "deactivated": True}

    @router.get("/v1/time-tracking/employee-shifts")
    def list_employee_shifts(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
        employee_id: UUID | None = None,
    ) -> list[dict[str, Any]]:
        q = (
            select(TtEmployeeShiftRow, EmployeeRow, TtShiftRow)
            .join(EmployeeRow, EmployeeRow.id == TtEmployeeShiftRow.employee_id)
            .join(TtShiftRow, TtShiftRow.id == TtEmployeeShiftRow.shift_id)
            .where(
                TtEmployeeShiftRow.company_id == str(company_id),
                TtEmployeeShiftRow.deleted_at.is_(None),
                EmployeeRow.deleted_at.is_(None),
            )
        )
        if employee_id:
            q = q.where(TtEmployeeShiftRow.employee_id == employee_id)
        rows = session.execute(q.order_by(EmployeeRow.code, TtEmployeeShiftRow.effective_from)).all()
        return [
            {
                "id": es.id,
                "company_id": es.company_id,
                "employee_id": str(es.employee_id),
                "employee_code": emp.code,
                "employee_name": emp.full_name,
                "shift_id": es.shift_id,
                "shift_code": shift.code,
                "shift_name": shift.name,
                "shift_type": shift.shift_type or "regular",
                "effective_from": es.effective_from.isoformat(),
                "effective_to": es.effective_to.isoformat() if es.effective_to else None,
            }
            for es, emp, shift in rows
        ]

    @router.post("/v1/time-tracking/employee-shifts", status_code=201)
    def assign_shift(
        payload: EmpShiftIn,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        shift = session.get(TtShiftRow, payload.shift_id)
        if (
            shift is None
            or shift.deleted_at
            or not shift.is_active
            or shift.company_id != str(payload.company_id)
        ):
            raise DomainError("invalid_shift", "Active shift required.")
        emp = session.get(EmployeeRow, payload.employee_id)
        if emp is None or emp.deleted_at or emp.company_id != str(payload.company_id):
            raise DomainError("invalid_employee", "Employee not found for this company.")
        if payload.effective_to is not None and payload.effective_to < payload.effective_from:
            raise DomainError("invalid_range", "effective_to must be on or after effective_from.")
        now = utc_now()
        row = TtEmployeeShiftRow(
            id=new_id(),
            company_id=str(payload.company_id),
            employee_id=payload.employee_id,
            shift_id=payload.shift_id,
            effective_from=payload.effective_from,
            effective_to=payload.effective_to,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        session.flush()
        return {"id": row.id}

    @router.post("/v1/time-tracking/employee-shifts/bulk", status_code=201)
    def assign_shifts_bulk(
        payload: BulkEmpShiftIn,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        """Assign one shift to many employees (big-screen multi-select roster)."""
        # De-dupe while preserving order
        seen: set[str] = set()
        emp_ids: list[UUID] = []
        for eid in payload.employee_ids:
            key = str(eid)
            if key in seen:
                continue
            seen.add(key)
            emp_ids.append(eid)
        if not emp_ids:
            raise DomainError("no_employees", "Select at least one employee.")
        shift = session.get(TtShiftRow, payload.shift_id)
        if (
            shift is None
            or shift.deleted_at
            or not shift.is_active
            or shift.company_id != str(payload.company_id)
        ):
            raise DomainError("invalid_shift", "Active shift required.")
        if payload.effective_to is not None and payload.effective_to < payload.effective_from:
            raise DomainError("invalid_range", "effective_to must be on or after effective_from.")
        cid = str(payload.company_id)
        now = utc_now()
        created: list[str] = []
        skipped: list[dict[str, str]] = []
        for eid in emp_ids:
            emp = session.get(EmployeeRow, eid)
            if emp is None or emp.deleted_at or emp.company_id != cid:
                skipped.append({"employee_id": str(eid), "reason": "invalid_employee"})
                continue
            row = TtEmployeeShiftRow(
                id=new_id(),
                company_id=cid,
                employee_id=eid,
                shift_id=payload.shift_id,
                effective_from=payload.effective_from,
                effective_to=payload.effective_to,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            created.append(row.id)
        session.flush()
        if not created:
            raise DomainError("no_valid_employees", "No valid employees to assign.")
        return {
            "ok": True,
            "assigned": len(created),
            "skipped": len(skipped),
            "ids": created,
            "skipped_detail": skipped[:50],
        }

    @router.put("/v1/time-tracking/employee-shifts/{assignment_id}")
    def update_employee_shift(
        assignment_id: str,
        payload: EmpShiftUpdateIn,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        """Edit assignment shift and effective dates (employee locked — Workday mass-change pattern)."""
        row = session.get(TtEmployeeShiftRow, assignment_id)
        if row is None or row.deleted_at:
            raise DomainError("not_found", "Assignment not found.")
        shift = session.get(TtShiftRow, payload.shift_id)
        if (
            shift is None
            or shift.deleted_at
            or not shift.is_active
            or shift.company_id != row.company_id
        ):
            raise DomainError("invalid_shift", "Active shift required.")
        if payload.effective_to is not None and payload.effective_to < payload.effective_from:
            raise DomainError("invalid_range", "effective_to must be on or after effective_from.")
        now = utc_now()
        row.shift_id = payload.shift_id
        row.effective_from = payload.effective_from
        row.effective_to = payload.effective_to
        row.updated_at = now
        session.flush()
        return {
            "id": row.id,
            "ok": True,
            "shift_id": row.shift_id,
            "effective_from": row.effective_from.isoformat(),
            "effective_to": row.effective_to.isoformat() if row.effective_to else None,
        }

    @router.delete("/v1/time-tracking/employee-shifts/{assignment_id}")
    def unassign_shift(
        assignment_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        row = session.get(TtEmployeeShiftRow, assignment_id)
        if row is None or row.deleted_at:
            raise DomainError("not_found", "Assignment not found.")
        now = utc_now()
        row.deleted_at = now
        row.updated_at = now
        return {"id": row.id, "ok": True, "removed": True}

    @router.post("/v1/time-tracking/employee-shifts/delete-all")
    def delete_all_assignments(
        payload: DeleteAssignmentsIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        """Soft-delete every live assignment of the company, or only the route-shift days."""
        company = _require_active_company(session, payload.company_id, claims)
        if payload.confirm.strip().upper() != DELETE_ASSIGNMENTS_PHRASE:
            raise DomainError("confirmation_required", f"Type {DELETE_ASSIGNMENTS_PHRASE} to confirm.")
        q = select(TtEmployeeShiftRow).where(
            TtEmployeeShiftRow.company_id == company.id,
            TtEmployeeShiftRow.deleted_at.is_(None),
        )
        if payload.scope == "route":
            route_ids = select(TtShiftRow.id).where(
                TtShiftRow.company_id == company.id,
                TtShiftRow.shift_type == "route",
            )
            q = q.where(TtEmployeeShiftRow.shift_id.in_(route_ids))
        now = utc_now()
        removed = 0
        for row in session.scalars(q):
            row.deleted_at = now
            row.updated_at = now
            removed += 1
        session.flush()
        return {"ok": True, "scope": payload.scope, "removed": removed}

    @router.get("/v1/time-tracking/connection")
    def get_connection(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
        company_id: CompanyId,
    ) -> dict[str, Any]:
        company = _require_active_company(session, company_id, claims)
        row = session.scalar(
            select(TtBiometricConnectionRow).where(
                TtBiometricConnectionRow.company_id == str(company_id)
            )
        )
        identity = {
            "company_id": company.id,
            "company_code": company.code,
            "company_name": company.name,
        }
        if row is None:
            return {"configured": False, **identity}
        return {
            "configured": True,
            **identity,
            "host": row.host,
            "port": row.port,
            "database_name": row.database_name,
            "username": row.username,
            "password_set": bool(row.password_encrypted),
            "table_name": row.table_name,
            "is_active": row.is_active,
            "lookback_hours": row.lookback_hours,
            "last_watermark": row.last_watermark,
            "last_success_at": row.last_success_at.isoformat() if row.last_success_at else None,
            "consecutive_failures": row.consecutive_failures,
        }

    @router.put("/v1/time-tracking/connection")
    def upsert_connection(
        payload: ConnectionIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        company = _require_active_company(session, payload.company_id, claims)
        cid = company.id
        if not payload.host.strip() or not payload.database_name.strip() or not payload.username.strip():
            raise DomainError(
                "connection_incomplete",
                "Host, database name, and username are required.",
            )
        row = session.scalar(
            select(TtBiometricConnectionRow).where(TtBiometricConnectionRow.company_id == cid)
        )
        now = utc_now()
        if row is None:
            if not payload.password:
                raise DomainError("password_required", "Password required for new biometric connection.")
            row = TtBiometricConnectionRow(
                id=new_id(),
                company_id=cid,
                host=payload.host,
                port=payload.port,
                database_name=payload.database_name,
                username=payload.username,
                password_encrypted=encrypt_secret(payload.password),
                table_name=payload.table_name,
                trust_server_certificate=payload.trust_server_certificate,
                is_active=payload.is_active,
                lookback_hours=payload.lookback_hours,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
        else:
            row.host = payload.host
            row.port = payload.port
            row.database_name = payload.database_name
            row.username = payload.username
            if payload.password and payload.password != "********":
                row.password_encrypted = encrypt_secret(payload.password)
            row.table_name = payload.table_name
            row.trust_server_certificate = payload.trust_server_certificate
            row.is_active = payload.is_active
            row.lookback_hours = payload.lookback_hours
            row.updated_at = now
        ensure_default_alert_rules(session, cid)
        return {"ok": True, "company_id": cid}

    @router.post("/v1/time-tracking/connection/test")
    def test_connection(
        payload: ConnectionTestIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        """Validate external MSSQL without persisting — clear ok/error for admins."""
        # Prefer explicit form credentials when a real password is typed
        if payload.host and payload.password and payload.password != "********":
            if payload.company_id:
                _require_active_company(session, payload.company_id, claims)
            return probe_biometric_connection(
                host=payload.host,
                port=payload.port,
                database_name=payload.database_name,
                username=payload.username,
                password=payload.password,
                table_name=payload.table_name,
                trust_server_certificate=payload.trust_server_certificate,
            )
        if payload.company_id:
            cid = _require_active_company(session, payload.company_id, claims).id
            row = session.scalar(
                select(TtBiometricConnectionRow).where(
                    TtBiometricConnectionRow.company_id == cid
                )
            )
            if row is None:
                raise DomainError(
                    "not_configured",
                    "No saved connection for company; enter host/db/user/password and Test again.",
                )
            host = payload.host or row.host
            return probe_biometric_connection(
                host=host,
                port=payload.port or row.port,
                database_name=payload.database_name or row.database_name,
                username=payload.username or row.username,
                password=decrypt_secret(row.password_encrypted)
                if (not payload.password or payload.password == "********")
                else payload.password,
                table_name=payload.table_name or row.table_name,
                trust_server_certificate=payload.trust_server_certificate,
            )
        raise DomainError("invalid_request", "Provide company_id or full connection fields.")

    @router.get("/v1/time-tracking/sync-runs")
    def list_sync_runs(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
        limit: int = Query(default=50, ge=1, le=200),
    ) -> list[dict[str, Any]]:
        cid = _require_active_company(session, company_id, claims).id
        rows = session.scalars(
            select(TtSyncRunRow)
            .where(TtSyncRunRow.company_id == cid)
            .order_by(TtSyncRunRow.started_at.desc())
            .limit(limit)
        )
        return [
            {
                "id": r.id,
                "started_at": r.started_at.isoformat() if r.started_at else None,
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
                "trigger": r.trigger,
                "status": r.status,
                "fetched": r.fetched,
                "inserted": r.inserted,
                "updated": r.updated,
                "skipped": r.skipped,
                "rejected": r.rejected,
                "watermark_before": r.watermark_before,
                "watermark_after": r.watermark_after,
                "error_message": r.error_message,
            }
            for r in rows
        ]

    @router.get("/v1/time-tracking/alert-logs")
    def list_alert_logs(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        cid = _require_active_company(session, company_id, claims).id
        rows = session.scalars(
            select(TtAlertLogRow)
            .where(TtAlertLogRow.company_id == cid)
            .order_by(TtAlertLogRow.created_at.desc())
            .limit(limit)
        )
        return [
            {
                "id": r.id,
                "employee_id": str(r.employee_id),
                "work_date": r.work_date.isoformat(),
                "alert_type": r.alert_type,
                "recipient": r.recipient,
                "recipient_role": r.recipient_role,
                "status": r.status,
                "fallback_used": r.fallback_used,
                "error_message": r.error_message,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]

    @router.post("/v1/time-tracking/whatsapp/heal")
    def heal_whatsapp(
        _: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        """Run Evolution self-heal (connectionState → connect) for TT alerts."""
        return heal_evolution_before_send()

    @router.put("/v1/time-tracking/alert-settings")
    def put_alert_settings(
        payload: AlertSettingsIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        cid = _require_active_company(session, payload.company_id, claims).id
        row, recipient_sync = upsert_company_alert_settings(
            session,
            company_id=cid,
            hr_whatsapp=payload.hr_whatsapp,
            escalation_whatsapp=payload.escalation_whatsapp,
            digest_time=payload.digest_time,
            batch_alerts=payload.batch_alerts,
            timezone=payload.timezone,
            alert_buffer_minutes=int(payload.alert_buffer_minutes),
            late_after_minutes=int(payload.late_after_minutes),
            early_out_grace_minutes=int(payload.early_out_grace_minutes),
            extra_whatsapp=payload.extra_whatsapp,
        )
        session.commit()
        return {
            "ok": True,
            "alert_buffer_minutes": 0,
            "late_after_minutes": row.late_after_minutes,
            "early_out_grace_minutes": 0,
            "hr_whatsapp": normalize_whatsapp_number(row.hr_whatsapp),
            "escalation_whatsapp": normalize_whatsapp_number(row.escalation_whatsapp),
            "extra_whatsapp": getattr(row, "extra_whatsapp", "") or "",
            "extra_numbers": parse_extra_whatsapp_numbers(getattr(row, "extra_whatsapp", "") or ""),
            "recipient_sync": recipient_sync,
        }

    @router.get("/v1/time-tracking/alert-settings")
    def get_alert_settings(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> dict[str, Any]:
        cid = _require_active_company(session, company_id, claims).id
        row = session.scalar(
            select(TtCompanyAlertSettingsRow).where(
                TtCompanyAlertSettingsRow.company_id == cid
            )
        )
        if row is None:
            return {
                "hr_whatsapp": "",
                "escalation_whatsapp": "",
                "extra_whatsapp": "",
                "extra_numbers": [],
                "digest_time": "09:30",
                "batch_alerts": True,
                "timezone": "Asia/Bahrain",
                "wa_provider": "evolution",
                "alert_buffer_minutes": 0,
                "late_after_minutes": DEFAULT_LATE_AFTER_MINUTES,
                "early_out_grace_minutes": 0,
            }
        extra = getattr(row, "extra_whatsapp", "") or ""
        return {
            "hr_whatsapp": row.hr_whatsapp,
            "escalation_whatsapp": row.escalation_whatsapp,
            "extra_whatsapp": extra,
            "extra_numbers": parse_extra_whatsapp_numbers(extra),
            "digest_time": row.digest_time,
            "batch_alerts": row.batch_alerts,
            "timezone": row.timezone,
            "wa_provider": "evolution",
            "alert_buffer_minutes": 0,
            "late_after_minutes": late_after_minutes(row),
            "early_out_grace_minutes": 0,
        }

    @router.get("/v1/time-tracking/managers")
    def list_reporting_managers(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> list[dict[str, Any]]:
        """Reporting managers (from employee 'Reporting to') with team size + WhatsApp.

        Managers are resolved against the full People master (any company).
        """
        from airfare_management.application.tt_wa_text_report import build_manager_index

        cid = _require_active_company(session, company_id, claims).id
        index = build_manager_index(session, cid)
        teams: dict[str, dict[str, Any]] = {}
        for emp in session.scalars(
            select(EmployeeRow).where(
                EmployeeRow.company_id == cid,
                EmployeeRow.deleted_at.is_(None),
                EmployeeRow.active == True,  # noqa: E712
            )
        ):
            name, mgr = index.lookup(emp)
            if not name:
                continue
            # Key by resolved master id when known so display name/code stay stable.
            if mgr is not None:
                key = f"id:{mgr.id}"
                display = " ".join((mgr.full_name or name).split())
            else:
                key = f"name:{name.upper()}"
                display = name
            row = teams.setdefault(
                key,
                {
                    "manager": display,
                    "employee_id": str(mgr.id) if mgr else None,
                    "code": mgr.code if mgr else "",
                    "company_id": str(mgr.company_id) if mgr else "",
                    "whatsapp": normalize_whatsapp_number(mgr.whatsapp_mobile or "") if mgr else "",
                    "team_size": 0,
                    "from_master": mgr is not None,
                },
            )
            row["team_size"] += 1
        return sorted(teams.values(), key=lambda r: (-r["team_size"], r["manager"]))

    @router.put("/v1/time-tracking/managers/whatsapp")
    def set_manager_whatsapp(
        payload: ManagerWhatsappIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        _require_active_company(session, payload.company_id, claims)
        try:
            emp = session.get(EmployeeRow, UUID(payload.employee_id))
        except ValueError:
            emp = None
        # Manager may belong to another company on People master — still allow WA update.
        if emp is None or emp.deleted_at is not None:
            raise DomainError("not_found", "Manager employee not found in People master.")
        number = normalize_whatsapp_number(payload.whatsapp)
        if number and not 8 <= len(number) <= 15:
            raise DomainError(
                "invalid_whatsapp",
                "WhatsApp must be 8-15 digits with country code, e.g. 97333334444.",
            )
        emp.whatsapp_mobile = number
        emp.updated_at = utc_now()
        session.commit()
        return {
            "ok": True,
            "employee_id": emp.id,
            "whatsapp": number,
            "company_id": emp.company_id,
            "code": emp.code,
        }

    @router.get("/v1/time-tracking/calendar/month")
    def calendar_month(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
        year: int | None = None,
        month: int | None = None,
    ) -> dict[str, Any]:
        """HCM-style month board: shift weekly offs painted + stored holidays/offs."""
        from airfare_management.application.tt_calendar_board import month_board

        today = date.today()
        y = int(year or today.year)
        m = int(month or today.month)
        try:
            return month_board(session, company_id=str(company_id), year=y, month=m)
        except ValueError as exc:
            raise DomainError("invalid_month", str(exc)) from exc

    @router.get("/v1/time-tracking/calendar")
    def list_calendar(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
        year: int | None = None,
    ) -> list[dict[str, Any]]:
        q = select(TtCalendarExceptionRow).where(
            TtCalendarExceptionRow.company_id == str(company_id)
        )
        if year:
            q = q.where(
                TtCalendarExceptionRow.exception_date >= date(year, 1, 1),
                TtCalendarExceptionRow.exception_date <= date(year, 12, 31),
            )
        rows = session.scalars(q.order_by(TtCalendarExceptionRow.exception_date))
        return [
            {
                "id": r.id,
                "exception_date": r.exception_date.isoformat(),
                "exception_type": r.exception_type,
                "label": r.label,
            }
            for r in rows
        ]

    @router.post("/v1/time-tracking/calendar", status_code=201)
    def add_calendar(
        payload: CalendarIn,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        """Create holiday/off for Start→End (inclusive). Attendance uses one exception per day.

        Stored exceptions win over shift weekly-offs on the same date. Weekly offs without
        an End date stay on Shift Master ``weekly_off_days`` (linked via shift assignments).
        """
        start = payload.exception_date
        end = payload.date_to or start
        if end < start:
            raise DomainError("invalid_range", "End date must be on or after the start date.")
        span = (end - start).days + 1
        if span > 92:
            raise DomainError("range_too_long", "Holiday range cannot exceed 92 days.")
        cid = str(payload.company_id)
        label = (payload.label or "").strip() or (
            "Weekly Off" if payload.exception_type == "weekly_off" else "Holiday"
        )
        created: list[str] = []
        updated = 0
        day = start
        while day <= end:
            existing = session.scalar(
                select(TtCalendarExceptionRow).where(
                    TtCalendarExceptionRow.company_id == cid,
                    TtCalendarExceptionRow.exception_date == day,
                )
            )
            if existing is not None:
                existing.exception_type = payload.exception_type
                existing.label = label
                updated += 1
                created.append(existing.id)
            else:
                row = TtCalendarExceptionRow(
                    id=new_id(),
                    company_id=cid,
                    exception_date=day,
                    exception_type=payload.exception_type,
                    label=label,
                    created_at=utc_now(),
                )
                session.add(row)
                session.flush()
                created.append(row.id)
            day = day + timedelta(days=1)
        # Calendar drives attendance status — recompute so Holiday/Weekly Off land immediately.
        from airfare_management.application.tt_workplace import recompute_date_range

        recomputed = recompute_date_range(
            session, company_id=cid, date_from=start, date_to=end
        )
        return {
            "id": created[0] if created else None,
            "ids": created,
            "days": span,
            "updated": updated,
            "recomputed": recomputed,
            "date_from": start.isoformat(),
            "date_to": end.isoformat(),
            "label": label,
            "exception_type": payload.exception_type,
        }

    @router.delete("/v1/time-tracking/calendar/{exception_id}")
    def delete_calendar(
        exception_id: str,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        row = session.get(TtCalendarExceptionRow, exception_id)
        if row is None:
            raise DomainError("not_found", "Calendar exception not found.")
        cid = row.company_id
        work_date = row.exception_date
        session.delete(row)
        from airfare_management.application.tt_workplace import recompute_date_range

        recomputed = recompute_date_range(
            session, company_id=cid, date_from=work_date, date_to=work_date
        )
        return {"ok": True, "recomputed": recomputed}

    @router.post("/v1/time-tracking/sync")
    def sync_now(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(edit_auth)],
        company_id: CompanyId,
    ) -> dict[str, Any]:
        result = run_sync(session, company_id=str(company_id), trigger="manual")
        if not result.get("ok"):
            err = str(result.get("error") or "sync_failed")
            if err == "no_active_connection":
                raise DomainError(
                    "not_configured",
                    "No biometric connection saved. Open Time Tracking > Biometric tab, enter host/database/user/password, click Test Connection, then Save.",
                )
            raise DomainError("sync_failed", err[:500])
        return result

    @router.post("/v1/time-tracking/recompute")
    def recompute(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(edit_auth)],
        company_id: CompanyId,
        work_date: date = Query(default_factory=date.today),
    ) -> dict[str, Any]:
        n = recompute_company_day(session, company_id=str(company_id), work_date=work_date)
        evaluate_alerts(session, company_id=str(company_id), work_date=work_date)
        session.commit()
        return {"ok": True, "rows": n}

    @router.get("/v1/time-tracking/health")
    def health(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> dict[str, Any]:
        cid = str(company_id)
        conn = session.scalar(
            select(TtBiometricConnectionRow).where(TtBiometricConnectionRow.company_id == cid)
        )
        alerts_today = session.scalar(
            select(func.count())
            .select_from(TtAlertLogRow)
            .where(
                TtAlertLogRow.company_id == cid,
                TtAlertLogRow.created_at >= datetime.combine(date.today(), time.min),
                TtAlertLogRow.status == "sent",
            )
        ) or 0
        failures = session.scalar(
            select(func.count())
            .select_from(TtAlertLogRow)
            .where(TtAlertLogRow.company_id == cid, TtAlertLogRow.status == "failed")
        ) or 0
        queue_depth = session.scalar(
            select(func.count())
            .select_from(TtAlertQueueRow)
            .where(TtAlertQueueRow.company_id == cid, TtAlertQueueRow.status == "pending")
        ) or 0
        last_run = session.scalar(
            select(TtSyncRunRow)
            .where(TtSyncRunRow.company_id == cid)
            .order_by(TtSyncRunRow.started_at.desc())
            .limit(1)
        )
        last_sched = session.scalar(
            select(TtSyncRunRow)
            .where(TtSyncRunRow.company_id == cid, TtSyncRunRow.trigger == "schedule")
            .order_by(TtSyncRunRow.started_at.desc())
            .limit(1)
        )
        from airfare_management.application.tt_scheduler import get_scheduler_status

        sched = get_scheduler_status()
        return {
            "last_success_at": conn.last_success_at.isoformat() if conn and conn.last_success_at else None,
            "last_watermark": conn.last_watermark if conn else 0,
            "consecutive_failures": conn.consecutive_failures if conn else 0,
            "alerts_sent_today": int(alerts_today),
            "alert_failures": int(failures),
            "queue_depth": int(queue_depth),
            "last_run_status": last_run.status if last_run else None,
            "last_run_at": last_run.started_at.isoformat() if last_run else None,
            "last_scheduled_at": last_sched.started_at.isoformat() if last_sched else None,
            "last_scheduled_status": last_sched.status if last_sched else None,
            "scheduler": sched,
            "next_run_hint": sched.get("next_run_hint")
            or "Every 15 minutes via in-process scheduler (or Celery beat if configured)",
            **_workplace_health(session, cid),
        }

    @router.get("/v1/time-tracking/days")
    def list_days(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
        date_from: date | None = None,
        date_to: date | None = None,
        department: str = "",
        sub_section: str = "",
        company_ids: str = Query(
            default="",
            description="Comma list of employee home company ids (Travel Summary multi-select).",
        ),
        employee_id: UUID | None = None,
        status: str = "",
        limit: int = Query(default=2000, ge=1, le=5000),
        ensure_master: bool = Query(
            default=True,
            description="Recompute from People master (all companies) so every active employee appears.",
        ),
    ) -> dict[str, Any]:
        from airfare_management.application.time_tracking_service import (
            _master_employees_for_attendance,
        )

        cid = str(company_id)
        df = date_from or date.today()
        dt = date_to or df
        if dt < df:
            df, dt = dt, df
        span = (dt - df).days + 1
        if span > 31:
            raise DomainError("range_too_long", "Attendance date range cannot exceed 31 days.")

        # Ensure day rows exist for every active master employee (any home company).
        if ensure_master and span <= 14:
            day = df
            while day <= dt:
                recompute_company_day(session, company_id=cid, work_date=day)
                day += timedelta(days=1)
            session.commit()

        q = (
            select(TtAttendanceDayRow, EmployeeRow, TtShiftRow)
            .join(EmployeeRow, EmployeeRow.id == TtAttendanceDayRow.employee_id)
            .outerjoin(TtShiftRow, TtShiftRow.id == TtAttendanceDayRow.shift_id)
            .where(
                TtAttendanceDayRow.company_id == cid,
                TtAttendanceDayRow.work_date >= df,
                TtAttendanceDayRow.work_date <= dt,
                EmployeeRow.deleted_at.is_(None),
            )
        )
        from airfare_management.application.tt_alert_dispatch import (
            _csv_filter_parts,
            _master_aliases,
        )
        from sqlalchemy import func

        # Travel Summary–style multi-select: comma lists expand via Lookups aliases.
        dept_aliases = _master_aliases(session, "departments", department)
        sub_aliases = _master_aliases(session, "sub_sections", sub_section)
        status_parts = _csv_filter_parts(status)
        home_company_ids = set(_csv_filter_parts(company_ids))
        if dept_aliases:
            q = q.where(func.lower(EmployeeRow.department).in_(sorted(dept_aliases)))
        if sub_aliases:
            q = q.where(func.lower(EmployeeRow.sub_section).in_(sorted(sub_aliases)))
        if home_company_ids:
            q = q.where(EmployeeRow.company_id.in_(sorted(home_company_ids)))
        if employee_id:
            q = q.where(TtAttendanceDayRow.employee_id == employee_id)
        if status_parts:
            q = q.where(TtAttendanceDayRow.status.in_(status_parts))
        rows = session.execute(
            q.order_by(TtAttendanceDayRow.work_date.desc(), EmployeeRow.code).limit(limit)
        ).all()

        company_names = {
            str(c.id): c.name
            for c in session.scalars(select(CompanyRow).where(CompanyRow.deleted_at.is_(None)))
        }

        # Batch-resolve Reporting To across all companies (master).
        mgr_codes = {
            (emp.reporting_officer_id or "").strip()
            for _day, emp, _shift in rows
            if (emp.reporting_officer_id or "").strip()
        }
        mgr_map: dict[str, str] = {}
        if mgr_codes:
            for mgr in session.scalars(
                select(EmployeeRow).where(
                    EmployeeRow.code.in_(sorted(mgr_codes)),
                    EmployeeRow.deleted_at.is_(None),
                )
            ):
                mgr_map[mgr.code] = mgr.full_name

        items = []
        seen: set[tuple[str, str]] = set()
        for day, emp, shift in rows:
            key = (str(day.employee_id), day.work_date.isoformat())
            seen.add(key)
            mgr_code = (emp.reporting_officer_id or "").strip()
            mgr_name = mgr_map.get(mgr_code) or mgr_code
            first_iso = format_punch_wall_clock(day.first_in) if day.first_in else None
            last_iso = format_punch_wall_clock(day.last_out) if day.last_out else None
            items.append(
                {
                    "id": day.id,
                    "employee_id": str(day.employee_id),
                    "employee_code": emp.code,
                    "employee_name": emp.full_name,
                    "company_id": str(emp.company_id or ""),
                    "company_name": company_names.get(str(emp.company_id or ""), ""),
                    "department": emp.department,
                    "emp_department": getattr(emp, "emp_department", None) or "",
                    "sub_section": getattr(emp, "sub_section", None) or "",
                    "nationality": getattr(emp, "nationality", None) or "",
                    "reporting_to": mgr_name,
                    "work_date": day.work_date.isoformat(),
                    "day": day.work_date.strftime("%a"),
                    "shift_code": shift.code if shift else None,
                    "shift_name": shift.name if shift else None,
                    "shift_active": bool(shift.is_active) if shift is not None else None,
                    "first_in": first_iso,
                    "last_out": last_iso,
                    "time_in": (first_iso[11:16] if first_iso and len(first_iso) >= 16 else ""),
                    "time_out": (last_iso[11:16] if last_iso and len(last_iso) >= 16 else ""),
                    "worked_hours": round(day.worked_minutes / 60, 2),
                    "late_minutes": day.late_minutes,
                    "late_clock": late_as_clock(int(day.late_minutes or 0)),
                    "early_out_minutes": day.early_out_minutes,
                    "overtime_minutes": int(day.overtime_minutes or 0),
                    "overtime_hours": round(int(day.overtime_minutes or 0) / 60, 2),
                    "approved_overtime_minutes": int(
                        getattr(day, "approved_overtime_minutes", 0) or 0
                    ),
                    "approved_overtime_hours": round(
                        int(getattr(day, "approved_overtime_minutes", 0) or 0) / 60, 2
                    ),
                    "status": day.status,
                }
            )

        # Safety net: any master employee still missing a day row → synthetic Absent.
        if len(items) < limit and not employee_id:
            from airfare_management.application.tt_alert_dispatch import _emp_field_matches

            masters = _master_employees_for_attendance(session, work_date=dt)
            day = df
            while day <= dt and len(items) < limit:
                for emp in masters:
                    if len(items) >= limit:
                        break
                    if home_company_ids and str(emp.company_id or "") not in home_company_ids:
                        continue
                    if not _emp_field_matches(emp.department, dept_aliases):
                        continue
                    if not _emp_field_matches(getattr(emp, "sub_section", None), sub_aliases):
                        continue
                    key = (str(emp.id), day.isoformat())
                    if key in seen:
                        continue
                    if status_parts and "Absent" not in status_parts:
                        continue
                    seen.add(key)
                    mgr_code = (emp.reporting_officer_id or "").strip()
                    items.append(
                        {
                            "id": f"synthetic-{emp.id}-{day.isoformat()}",
                            "employee_id": str(emp.id),
                            "employee_code": emp.code,
                            "employee_name": emp.full_name,
                            "company_id": str(emp.company_id or ""),
                            "company_name": company_names.get(str(emp.company_id or ""), ""),
                            "department": emp.department,
                            "emp_department": getattr(emp, "emp_department", None) or "",
                            "sub_section": getattr(emp, "sub_section", None) or "",
                            "nationality": getattr(emp, "nationality", None) or "",
                            "reporting_to": mgr_map.get(mgr_code) or mgr_code,
                            "work_date": day.isoformat(),
                            "day": day.strftime("%a"),
                            "shift_code": None,
                            "shift_name": None,
                            "shift_active": None,
                            "first_in": None,
                            "last_out": None,
                            "time_in": "",
                            "time_out": "",
                            "worked_hours": 0,
                            "late_minutes": 0,
                            "late_clock": "00:00",
                            "early_out_minutes": 0,
                            "overtime_minutes": 0,
                            "overtime_hours": 0,
                            "approved_overtime_minutes": 0,
                            "approved_overtime_hours": 0,
                            "status": "Absent",
                        }
                    )
                day += timedelta(days=1)
            items.sort(key=lambda r: (r["work_date"], r["employee_code"]), reverse=True)

        return {"count": len(items), "rows": items, "master_all_companies": True}

    @router.get("/v1/time-tracking/report.xlsx")
    def report_xlsx(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
        date_from: date | None = None,
        date_to: date | None = None,
        department: str = "",
        sub_section: str = "",
        company_ids: str = "",
        status: str = "",
    ) -> Response:
        data = list_days(
            session,
            _,
            company_id,
            date_from=date_from,
            date_to=date_to,
            department=department,
            sub_section=sub_section,
            company_ids=company_ids,
            status=status,
            limit=2000,
        )
        columns = (
            "employee_code",
            "employee_name",
            "work_date",
            "day",
            "shift_code",
            "first_in",
            "last_out",
            "late_clock",
            "status",
            "reporting_to",
            "department",
            "sub_section",
            "nationality",
            "worked_hours",
            "late_minutes",
            "early_out_minutes",
            "overtime_hours",
        )
        records = [{c: r.get(c) for c in columns} for r in data["rows"]]
        # summary by department
        summary: dict[str, dict[str, int]] = {}
        for r in data["rows"]:
            d = r["department"] or "(none)"
            summary.setdefault(d, {"Present": 0, "Late": 0, "Absent": 0, "Missing Punch": 0, "Half Day": 0})
            st = r["status"]
            if st in summary[d]:
                summary[d][st] += 1
            elif st.startswith("Absent"):
                summary[d]["Absent"] += 1
        return Response(
            export_workbook("HCM_Attendance", columns, records),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="hcm-attendance.xlsx"'},
        )

    @router.get("/v1/time-tracking/report.pdf")
    def report_pdf(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
        date_from: date | None = None,
        date_to: date | None = None,
        department: str = "",
        sub_section: str = "",
        company_ids: str = "",
        status: str = "",
    ) -> Response:
        """HCM Attendance Date-Wise PDF from MSSQL (no Emp Department column)."""
        from airfare_management.infrastructure.schema import CompanyRow

        data = list_days(
            session,
            _,
            company_id,
            date_from=date_from,
            date_to=date_to,
            department=department,
            sub_section=sub_section,
            company_ids=company_ids,
            status=status,
            limit=2000,
        )
        company = session.get(CompanyRow, str(company_id))
        company_name = company.name if company else "ATLAS HCM"
        df = date_from or date.today()
        dt = date_to or df
        rows: list[list[str]] = []
        for r in data["rows"]:
            row = attendance_report_row(
                employee_name=r["employee_name"],
                employee_code=r["employee_code"],
                work_date=date.fromisoformat(r["work_date"]),
                shift_code=r.get("shift_code") or "",
                first_in=None,
                last_out=None,
                late_minutes=int(r.get("late_minutes") or 0),
                status=r.get("status") or "",
                reporting_to=r.get("reporting_to") or "",
                department=r.get("department") or "",
                sub_section=r.get("sub_section") or "",
                nationality=r.get("nationality") or "",
            )
            # Indices: TimeIn=5, TimeOut=6, Late=7 (HCM_ATTENDANCE_COLUMNS)
            row[5] = str(r.get("time_in") or "")
            row[6] = str(r.get("time_out") or "")
            row[7] = str(r.get("late_clock") or row[7])
            rows.append(row)
        assert "Emp Department" not in HCM_ATTENDANCE_COLUMNS
        pdf = build_hcm_attendance_pdf(
            title="HCM Attendance Date-Wise Report",
            company_name=company_name,
            rows=rows,
            date_from=df,
            date_to=dt,
        )
        return Response(
            pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": 'attachment; filename="hcm-attendance.pdf"'},
        )

    @router.get("/v1/time-tracking/alert-rules")
    def list_rules(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> list[dict[str, Any]]:
        ensure_default_alert_rules(session, str(company_id))
        rows = session.scalars(
            select(TtAlertRuleRow).where(TtAlertRuleRow.company_id == str(company_id))
        )
        return [
            {
                "id": r.id,
                "alert_type": r.alert_type,
                "anchor": r.anchor,
                "offset_minutes": r.offset_minutes,
                "recipients": r.recipients,
                "template_key": r.template_key,
                "batch_mode": r.batch_mode,
                "is_active": r.is_active,
            }
            for r in rows
        ]

    @router.get("/v1/time-tracking/scheduler")
    def scheduler_status(
        _: Annotated[Claims, Depends(auth)],
    ) -> dict[str, Any]:
        from airfare_management.application.tt_scheduler import get_scheduler_status

        return get_scheduler_status()

    @router.post("/v1/time-tracking/scheduler/tick")
    def scheduler_tick(
        _: Annotated[Claims, Depends(edit_auth)],
        sync: bool = True,
        alerts: bool = True,
    ) -> dict[str, Any]:
        """Manual tick of auto jobs (same code path as the in-process scheduler)."""
        from airfare_management.application.tt_scheduler import (
            run_alert_cycle_once,
            run_scheduled_sync_once,
        )
        from airfare_management.application.tt_auto_jobs import run_due_auto_jobs

        out: dict[str, Any] = {"ok": True}
        if sync:
            out["sync"] = run_scheduled_sync_once()
        if alerts:
            out["alerts"] = run_alert_cycle_once()
        out["auto_jobs"] = run_due_auto_jobs()
        return out

    @router.get("/v1/time-tracking/auto/status")
    def auto_jobs_status(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
    ) -> dict[str, Any]:
        """Server Auto biometric / WhatsApp status (survives browser close)."""
        from airfare_management.application.tt_auto_jobs import get_auto_status

        cid = _require_active_company(session, company_id, claims).id
        return get_auto_status(session, company_id=cid)

    @router.post("/v1/time-tracking/auto/sync")
    def auto_sync_control(
        payload: AutoSyncControlIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        """Start/stop server-side biometric sync timer for a company."""
        from airfare_management.application.tt_auto_jobs import start_auto_sync, stop_auto_sync

        cid = _require_active_company(session, payload.company_id, claims).id
        if payload.action == "start":
            result = start_auto_sync(session, company_id=cid, minutes=payload.minutes)
        else:
            result = stop_auto_sync(session, company_id=cid)
        session.commit()
        return result

    @router.post("/v1/time-tracking/auto/whatsapp")
    def auto_whatsapp_control(
        payload: AutoWhatsAppControlIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        """Start/stop server-side WhatsApp digest timer for a company."""
        from airfare_management.application.tt_auto_jobs import (
            start_auto_whatsapp,
            stop_auto_whatsapp,
        )

        cid = _require_active_company(session, payload.company_id, claims).id
        if payload.action == "start":
            result = start_auto_whatsapp(
                session,
                company_id=cid,
                minutes=payload.minutes,
                reports=list(payload.reports),
                recipients=list(payload.recipients),
                send_by=payload.send_by,
                group_by=payload.group_by,
                only_new=bool(payload.only_new),
                company_ids=payload.company_ids or "",
                sub_section=payload.sub_section or "",
                department=payload.department or "",
                emp_department=payload.emp_department or "",
                employee_id=payload.employee_id or "",
                windows=[w.model_dump() for w in (payload.windows or [])],
            )
        else:
            result = stop_auto_whatsapp(session, company_id=cid)
        session.commit()
        return result

    @router.post("/v1/time-tracking/alerts/process-queue")
    def flush_queue(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
        company_id: CompanyId = Query(...),
    ) -> dict[str, Any]:
        """Manual WhatsApp queue drain for one company (scheduler still drains all)."""
        cid = _require_active_company(session, company_id, claims).id
        stats = process_alert_queue(session, company_id=cid)
        session.commit()
        return stats

    @router.post("/v1/time-tracking/alerts/download-report")
    def download_whatsapp_report_pdf(
        payload: SendReportsIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
    ) -> Response:
        """Download the same grouped PDF used for WhatsApp Late/Absent/Full (no send)."""
        from airfare_management.application.tt_alert_dispatch import (
            build_manual_digest_download_pdf,
        )

        cid = _require_active_company(session, payload.company_id, claims).id
        pdf, fname = build_manual_digest_download_pdf(
            session,
            company_id=cid,
            work_date=payload.work_date,
            date_from=payload.date_from or payload.work_date,
            date_to=payload.date_to or payload.date_from or payload.work_date,
            reports=list(payload.reports),
            group_by=payload.group_by,
            sub_section=payload.sub_section or "",
            department=payload.department or "",
            emp_department=payload.emp_department or "",
            company_ids=payload.company_ids or "",
            employee_id=payload.employee_id or "",
            status=payload.status or "",
        )
        return Response(
            pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )

    @router.post("/v1/time-tracking/alerts/send-reports")
    def send_whatsapp_reports(
        payload: SendReportsIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        """Queue Late / Absent / Normal digests for date_from→date_to with optional filters."""
        from airfare_management.application.tt_alert_dispatch import send_manual_digest_reports

        cid = _require_active_company(session, payload.company_id, claims).id
        result = send_manual_digest_reports(
            session,
            company_id=cid,
            work_date=payload.work_date,
            date_from=payload.date_from or payload.work_date,
            date_to=payload.date_to or payload.date_from or payload.work_date,
            reports=list(payload.reports),
            include_managers=bool(payload.include_managers),
            only_new=bool(payload.only_new),
            extra_whatsapp=payload.extra_whatsapp,
            sub_section=payload.sub_section or "",
            department=payload.department or "",
            emp_department=payload.emp_department or "",
            company_ids=payload.company_ids or "",
            employee_id=payload.employee_id or "",
            status=payload.status or "",
            send_by=payload.send_by,
            group_by=payload.group_by,
            send_to=payload.send_to,
            recipients=list(payload.recipients) if payload.recipients else None,
        )
        # Drain more when a multi-day range queues many messages (this company only).
        days = int(result.get("days") or 1)
        result["queue"] = process_alert_queue(
            session, limit=max(100, days * 40), company_id=cid
        )
        session.commit()
        return result

    @router.post("/v1/time-tracking/alerts/test-send")
    def test_send_whatsapp(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
        company_id: CompanyId = Query(...),
        payload: TestSendIn | None = Body(default=None),
        hr_whatsapp: str | None = Query(
            default=None,
            description="Override HR destination (digits). Wins over stale DB when form number changes.",
        ),
        escalation_whatsapp: str | None = Query(default=None),
    ) -> dict[str, Any]:
        """Send sample attendance WA PDF to HR + reporting manager (live test).

        Destination priority (form always wins over stale DB):
        1) JSON body hr_whatsapp / escalation_whatsapp
        2) Query ?hr_whatsapp= / ?escalation_whatsapp=
        3) Saved tt_company_alert_settings

        Any override is upserted before send so queue + future alerts follow the new number.
        """
        cid = _require_active_company(session, company_id, claims).id
        row = session.scalar(
            select(TtCompanyAlertSettingsRow).where(TtCompanyAlertSettingsRow.company_id == cid)
        )
        body_hr = payload.hr_whatsapp if payload and payload.hr_whatsapp is not None else None
        body_esc = (
            payload.escalation_whatsapp if payload and payload.escalation_whatsapp is not None else None
        )
        # Query wins only when body omitted (belt for old UI / scripts).
        override_hr = body_hr if body_hr is not None else hr_whatsapp
        override_esc = body_esc if body_esc is not None else escalation_whatsapp

        has_form = payload is not None or override_hr is not None or override_esc is not None
        settings = None
        if has_form:
            settings = {
                "hr_whatsapp": (
                    override_hr
                    if override_hr is not None
                    else (row.hr_whatsapp if row else "")
                ),
                "escalation_whatsapp": (
                    override_esc
                    if override_esc is not None
                    else (row.escalation_whatsapp if row else "")
                ),
                "digest_time": (
                    payload.digest_time
                    if payload and payload.digest_time is not None
                    else (row.digest_time if row else "09:30")
                ),
                "batch_alerts": (
                    payload.batch_alerts
                    if payload and payload.batch_alerts is not None
                    else (row.batch_alerts if row else True)
                ),
                "timezone": (
                    payload.timezone
                    if payload and payload.timezone is not None
                    else (row.timezone if row else "Asia/Bahrain")
                ),
                "alert_buffer_minutes": (
                    payload.alert_buffer_minutes
                    if payload and payload.alert_buffer_minutes is not None
                    else int(getattr(row, "alert_buffer_minutes", 15) if row else 15)
                ),
                "late_after_minutes": (
                    payload.late_after_minutes
                    if payload and payload.late_after_minutes is not None
                    else late_after_minutes(row)
                ),
            }
        return send_tt_test_whatsapp(session, company_id=cid, settings=settings)

    @router.patch("/v1/time-tracking/punches/{punch_id}")
    def edit_punch(
        punch_id: str,
        payload: PunchEditIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        import json

        from airfare_management.infrastructure.time_tracking_schema import TtPunchAuditRow
        from airfare_management.application.time_tracking_service import _payload_hash

        punch = session.get(TtPunchRawRow, punch_id)
        if punch is None:
            raise DomainError("not_found", "Punch not found.")
        before = {
            "event_time": punch.event_time.isoformat(),
            "direction": punch.direction,
        }
        punch.event_time = wall_clock(payload.event_time)
        punch.event_date = punch.event_time.date()
        punch.direction = payload.direction
        punch.payload_hash = _payload_hash(punch.event_time, punch.direction)
        punch.is_manual = True
        punch.updated_at = utc_now()
        after = {"event_time": punch.event_time.isoformat(), "direction": punch.direction}
        session.add(
            TtPunchAuditRow(
                id=new_id(),
                company_id=punch.company_id,
                punch_id=punch.id,
                actor=claims.username or str(claims.subject),
                reason=payload.reason,
                before_json=json.dumps(before),
                after_json=json.dumps(after),
                created_at=utc_now(),
            )
        )
        if punch.employee_id:
            recompute_company_day(
                session, company_id=punch.company_id, work_date=punch.event_date
            )
        session.commit()
        return {"ok": True, "punch_id": punch.id}

    @router.get("/v1/time-tracking/absences")
    def get_absences(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
        date_from: date | None = None,
        date_to: date | None = None,
        status: str = "approved",
    ) -> dict[str, Any]:
        from airfare_management.application.tt_workplace import list_absences

        cid = _require_active_company(session, company_id, claims).id
        rows = list_absences(
            session, company_id=cid, date_from=date_from, date_to=date_to, status=status
        )
        return {"count": len(rows), "rows": rows}

    @router.post("/v1/time-tracking/absences")
    def post_absence(
        payload: AbsenceIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
    ) -> dict[str, Any]:
        from airfare_management.application.tt_workplace import apply_leave_to_attendance

        cid = _require_active_company(session, payload.company_id, claims).id
        actor = claims.username or str(claims.subject)
        row = apply_leave_to_attendance(
            session,
            company_id=cid,
            employee_id=payload.employee_id,
            date_from=payload.date_from,
            date_to=payload.date_to,
            absence_type=payload.absence_type,
            note=payload.note,
            actor=actor,
        )
        session.commit()
        return {"ok": True, "id": row.id}

    @router.post("/v1/time-tracking/absences/{absence_id}/cancel")
    def post_cancel_absence(
        absence_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
        company_id: CompanyId = Query(...),
    ) -> dict[str, Any]:
        from airfare_management.application.tt_workplace import cancel_absence

        cid = _require_active_company(session, company_id, claims).id
        row = cancel_absence(
            session,
            absence_id=absence_id,
            company_id=cid,
            actor=claims.username or str(claims.subject),
        )
        session.commit()
        return {"ok": True, "id": row.id, "status": row.status}

    @router.get("/v1/time-tracking/exceptions")
    def get_exceptions(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
        status: str = "open",
        work_date: date | None = None,
    ) -> dict[str, Any]:
        from airfare_management.application.tt_workplace import list_exceptions

        cid = _require_active_company(session, company_id, claims).id
        rows = list_exceptions(session, company_id=cid, status=status, work_date=work_date)
        return {"count": len(rows), "rows": rows}

    @router.post("/v1/time-tracking/exceptions/{message_id}/done")
    def post_exception_done(
        message_id: str,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(edit_auth)],
        company_id: CompanyId = Query(...),
    ) -> dict[str, Any]:
        from airfare_management.application.tt_workplace import mark_exception_done

        cid = _require_active_company(session, company_id, claims).id
        row = mark_exception_done(
            session,
            message_id=message_id,
            company_id=cid,
            actor=claims.username or str(claims.subject),
        )
        session.commit()
        return {"ok": True, "id": row.id, "status": row.status}

    @router.get("/v1/time-tracking/corrections")
    def get_corrections(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(request_auth)],
        company_id: CompanyId,
        status: str = "pending",
    ) -> dict[str, Any]:
        from airfare_management.application.tt_workplace import list_corrections

        cid = _require_active_company(session, company_id, claims).id
        scope = None
        if not claims.roles.intersection(TT_PRIVILEGED | {"auditor"}):
            scope = _linked_employee_id(session, claims)
            if scope is None:
                raise DomainError("forbidden", "No employee profile is linked to this account.")
        rows = list_corrections(
            session, company_id=cid, status=status, employee_id=scope
        )
        return {"count": len(rows), "rows": rows}

    @router.post("/v1/time-tracking/corrections")
    def post_correction(
        payload: CorrectionIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(request_auth)],
    ) -> dict[str, Any]:
        from airfare_management.application.tt_workplace import create_correction

        cid = _require_active_company(session, payload.company_id, claims).id
        _require_self_or_privileged(session, claims, payload.employee_id)
        row = create_correction(
            session,
            company_id=cid,
            employee_id=payload.employee_id,
            work_date=payload.work_date,
            kind=payload.kind,
            payload=payload.payload,
            reason=payload.reason,
            requester=claims.username or str(claims.subject),
        )
        session.commit()
        return {"ok": True, "id": row.id, "status": row.status}

    @router.post("/v1/time-tracking/corrections/{correction_id}/decide")
    def post_correction_decide(
        correction_id: str,
        payload: CorrectionDecideIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(approve_auth)],
        company_id: CompanyId = Query(...),
    ) -> dict[str, Any]:
        from airfare_management.application.tt_workplace import decide_correction

        cid = _require_active_company(session, company_id, claims).id
        row = decide_correction(
            session,
            correction_id=correction_id,
            company_id=cid,
            decision=payload.decision,
            actor=claims.username or str(claims.subject),
            note=payload.note,
        )
        session.commit()
        return {"ok": True, "id": row.id, "status": row.status}

    @router.get("/v1/time-tracking/overtime-requests")
    def get_ot_requests(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(request_auth)],
        company_id: CompanyId,
        status: str = "pending",
    ) -> dict[str, Any]:
        from airfare_management.application.tt_workplace import list_ot_requests

        cid = _require_active_company(session, company_id, claims).id
        scope = None
        if not claims.roles.intersection(TT_PRIVILEGED | {"auditor"}):
            scope = _linked_employee_id(session, claims)
            if scope is None:
                raise DomainError("forbidden", "No employee profile is linked to this account.")
        rows = list_ot_requests(
            session, company_id=cid, status=status, employee_id=scope
        )
        return {"count": len(rows), "rows": rows}

    @router.post("/v1/time-tracking/overtime-requests")
    def post_ot_request(
        payload: OtRequestIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(request_auth)],
    ) -> dict[str, Any]:
        from airfare_management.application.tt_workplace import create_ot_request

        cid = _require_active_company(session, payload.company_id, claims).id
        _require_self_or_privileged(session, claims, payload.employee_id)
        row = create_ot_request(
            session,
            company_id=cid,
            employee_id=payload.employee_id,
            work_date=payload.work_date,
            requested_minutes=payload.requested_minutes,
            reason=payload.reason,
            requester=claims.username or str(claims.subject),
        )
        session.commit()
        return {"ok": True, "id": row.id, "status": row.status}

    @router.post("/v1/time-tracking/overtime-requests/{request_id}/decide")
    def post_ot_decide(
        request_id: str,
        payload: OtDecideIn,
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(approve_auth)],
        company_id: CompanyId = Query(...),
    ) -> dict[str, Any]:
        from airfare_management.application.tt_workplace import decide_ot_request

        cid = _require_active_company(session, company_id, claims).id
        row = decide_ot_request(
            session,
            request_id=request_id,
            company_id=cid,
            decision=payload.decision,
            actor=claims.username or str(claims.subject),
            note=payload.note,
            approved_minutes=payload.approved_minutes,
        )
        session.commit()
        return {
            "ok": True,
            "id": row.id,
            "status": row.status,
            "approved_minutes": int(row.approved_minutes or 0),
        }

    @router.get("/v1/time-tracking/period")
    def get_period(
        session: Annotated[Session, Depends(database)],
        claims: Annotated[Claims, Depends(auth)],
        company_id: CompanyId,
        week_start: date | None = None,
    ) -> dict[str, Any]:
        from airfare_management.application.tt_workplace import period_board

        cid = _require_active_company(session, company_id, claims).id
        return period_board(session, company_id=cid, week_start=week_start)

    return router
