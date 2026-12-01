"""SAP TMW-style workplace: absences, evaluation messages, corrections, period board."""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from airfare_management.domain.models import DomainError
from airfare_management.domain.time_attendance import OFF_STATUSES, normalize_direction, wall_clock
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.schema import new_id, utc_now
from airfare_management.infrastructure.time_tracking_schema import (
    TtAbsenceRow,
    TtAttendanceDayRow,
    TtCorrectionRequestRow,
    TtEmployeeShiftRow,
    TtEvalMessageRow,
    TtOtRequestRow,
    TtPunchAuditRow,
    TtPunchRawRow,
)

LOGGER = logging.getLogger("airfare.tt_workplace")

ABSENCE_TYPES = ("annual", "sick", "unpaid", "other", "airfare_leave")
EVAL_CODES = (
    "MISSING_IN",
    "MISSING_OUT",
    "UNAUTHORIZED_ABSENT",
    "LATE",
    "EARLY_OUT",
    "UNPAIRED",
    "NO_SHIFT",
)

STATUS_TO_CODES: dict[str, list[tuple[str, str, str]]] = {
    "Absent": [("UNAUTHORIZED_ABSENT", "error", "Unauthorized absence — no punch on assigned shift")],
    "Absent (Pending)": [("MISSING_IN", "warning", "Still awaiting clock-in (within late window)")],
    "Missing Punch": [("MISSING_OUT", "error", "Clocked in but no clock-out")],
    "Late": [("LATE", "warning", "Clocked in after late rule")],
    "No Shift": [("NO_SHIFT", "info", "Active employee has no shift assignment for this day")],
}


def employee_ids_with_approved_absence(
    session: Session, *, company_id: str, work_date: date
) -> set[str]:
    rows = session.scalars(
        select(TtAbsenceRow.employee_id).where(
            TtAbsenceRow.company_id == company_id,
            TtAbsenceRow.status == "approved",
            TtAbsenceRow.date_from <= work_date,
            TtAbsenceRow.date_to >= work_date,
        )
    )
    return {str(eid) for eid in rows}


def create_absence(
    session: Session,
    *,
    company_id: str,
    employee_id: str,
    date_from: date,
    date_to: date,
    absence_type: str,
    note: str,
    actor: str,
) -> TtAbsenceRow:
    if date_to < date_from:
        raise DomainError("invalid_range", "Leave end cannot be before leave start.")
    kind = (absence_type or "other").strip().lower()
    if kind not in ABSENCE_TYPES:
        raise DomainError("invalid_absence_type", f"Type must be one of: {', '.join(ABSENCE_TYPES)}")
    eid = UUID(str(employee_id))
    emp = session.get(EmployeeRow, eid)
    if emp is None or emp.deleted_at is not None or emp.company_id != company_id:
        raise DomainError("not_found", "Employee not found.")
    now = utc_now()
    row = TtAbsenceRow(
        id=new_id(),
        company_id=company_id,
        employee_id=eid,
        date_from=date_from,
        date_to=date_to,
        absence_type=kind,
        status="approved",
        note=(note or "").strip()[:500],
        created_by=actor[:100],
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.flush()
    return row


def recompute_date_range(
    session: Session, *, company_id: str, date_from: date, date_to: date
) -> int:
    """Recompute attendance for each day in an inclusive leave/absence window."""
    from airfare_management.application.time_tracking_service import recompute_company_day

    if date_to < date_from:
        return 0
    total = 0
    day = date_from
    # Cap runaway ranges (e.g. bad data) — one year max per apply.
    limit = date_from + timedelta(days=366)
    while day <= date_to and day <= limit:
        total += recompute_company_day(session, company_id=company_id, work_date=day)
        day += timedelta(days=1)
    return total


def apply_leave_to_attendance(
    session: Session,
    *,
    company_id: str,
    employee_id: str,
    date_from: date,
    date_to: date,
    absence_type: str,
    note: str,
    actor: str,
) -> TtAbsenceRow:
    """Approve leave into tt_absence and flip covered days to On Leave via recompute."""
    existing = session.scalar(
        select(TtAbsenceRow).where(
            TtAbsenceRow.company_id == company_id,
            TtAbsenceRow.employee_id == UUID(str(employee_id)),
            TtAbsenceRow.status == "approved",
            TtAbsenceRow.date_from == date_from,
            TtAbsenceRow.date_to == date_to,
            TtAbsenceRow.note == (note or "").strip()[:500],
        )
    )
    if existing is not None:
        recompute_date_range(
            session, company_id=company_id, date_from=date_from, date_to=date_to
        )
        return existing
    row = create_absence(
        session,
        company_id=company_id,
        employee_id=employee_id,
        date_from=date_from,
        date_to=date_to,
        absence_type=absence_type,
        note=note,
        actor=actor,
    )
    recompute_date_range(session, company_id=company_id, date_from=date_from, date_to=date_to)
    return row


def absence_type_for_leave_code(code: str | None) -> str:
    raw = (code or "").strip().upper()
    if raw in {"ANNUAL", "AL", "VACATION"}:
        return "annual"
    if raw in {"SICK", "SL", "MEDICAL"}:
        return "sick"
    if raw in {"UNPAID", "UL", "LWP"}:
        return "unpaid"
    if raw in {"AIRFARE", "TICKET", "TRAVEL"}:
        return "airfare_leave"
    return "other"


def cancel_absence(session: Session, *, absence_id: str, company_id: str, actor: str) -> TtAbsenceRow:
    row = session.get(TtAbsenceRow, absence_id)
    if row is None or row.company_id != company_id:
        raise DomainError("not_found", "Absence not found.")
    row.status = "cancelled"
    row.updated_at = utc_now()
    row.note = f"{row.note} [cancelled by {actor}]".strip()[:500]
    recompute_date_range(
        session, company_id=company_id, date_from=row.date_from, date_to=row.date_to
    )
    return row


def list_absences(
    session: Session,
    *,
    company_id: str,
    date_from: date | None = None,
    date_to: date | None = None,
    status: str = "approved",
    limit: int = 200,
) -> list[dict[str, Any]]:
    q = select(TtAbsenceRow, EmployeeRow).join(
        EmployeeRow, EmployeeRow.id == TtAbsenceRow.employee_id
    ).where(TtAbsenceRow.company_id == company_id)
    if status:
        q = q.where(TtAbsenceRow.status == status)
    if date_from:
        q = q.where(TtAbsenceRow.date_to >= date_from)
    if date_to:
        q = q.where(TtAbsenceRow.date_from <= date_to)
    rows = session.execute(
        q.order_by(TtAbsenceRow.date_from.desc()).limit(limit)
    ).all()
    return [
        {
            "id": a.id,
            "employee_id": a.employee_id,
            "employee_code": emp.code,
            "employee_name": emp.full_name,
            "date_from": a.date_from.isoformat(),
            "date_to": a.date_to.isoformat(),
            "absence_type": a.absence_type,
            "status": a.status,
            "note": a.note,
            "created_by": a.created_by,
            "created_at": a.created_at.isoformat() if a.created_at else None,
        }
        for a, emp in rows
    ]


def sync_eval_messages_for_day(
    session: Session,
    *,
    company_id: str,
    work_date: date,
    day_rows: list[TtAttendanceDayRow] | None = None,
) -> int:
    """Upsert open evaluation messages from attendance statuses; auto-resolve cleared ones."""
    days = day_rows or list(
        session.scalars(
            select(TtAttendanceDayRow).where(
                TtAttendanceDayRow.company_id == company_id,
                TtAttendanceDayRow.work_date == work_date,
            )
        )
    )
    wanted: dict[tuple[str, str], tuple[str, str]] = {}
    for day in days:
        status = day.status or ""
        specs = list(STATUS_TO_CODES.get(status, []))
        if status not in OFF_STATUSES and int(day.early_out_minutes or 0) > 0 and day.first_in and day.last_out:
            specs.append(
                ("EARLY_OUT", "warning", f"Left {int(day.early_out_minutes)} min before shift end")
            )
        if status == "Missing Punch" and day.first_in is None and day.last_out is not None:
            specs = [("UNPAIRED", "error", "OUT without IN — unpaired punch")]
        for code, sev, text in specs:
            wanted[(str(day.employee_id), code)] = (sev, text)

    open_rows = list(
        session.scalars(
            select(TtEvalMessageRow).where(
                TtEvalMessageRow.company_id == company_id,
                TtEvalMessageRow.work_date == work_date,
                TtEvalMessageRow.status == "open",
            )
        )
    )
    open_map = {(r.employee_id, r.code): r for r in open_rows}
    now = utc_now()
    touched = 0
    for key, (sev, text) in wanted.items():
        existing = open_map.get(key)
        if existing:
            if existing.message != text or existing.severity != sev:
                existing.message = text
                existing.severity = sev
                touched += 1
            continue
        session.add(
            TtEvalMessageRow(
                id=new_id(),
                company_id=company_id,
                employee_id=key[0],
                work_date=work_date,
                code=key[1],
                severity=sev,
                message=text[:500],
                status="open",
                created_at=now,
            )
        )
        touched += 1
    for key, row in open_map.items():
        if key not in wanted:
            row.status = "done"
            row.resolved_at = now
            row.resolved_by = "system"
            touched += 1
    return touched


def list_exceptions(
    session: Session,
    *,
    company_id: str,
    status: str = "open",
    work_date: date | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    q = (
        select(TtEvalMessageRow, EmployeeRow)
        .join(EmployeeRow, EmployeeRow.id == TtEvalMessageRow.employee_id)
        .where(TtEvalMessageRow.company_id == company_id)
    )
    if status:
        q = q.where(TtEvalMessageRow.status == status)
    if work_date:
        q = q.where(TtEvalMessageRow.work_date == work_date)
    rows = session.execute(
        q.order_by(TtEvalMessageRow.work_date.desc(), TtEvalMessageRow.severity.desc()).limit(limit)
    ).all()
    return [
        {
            "id": m.id,
            "employee_id": m.employee_id,
            "employee_code": emp.code,
            "employee_name": emp.full_name,
            "work_date": m.work_date.isoformat(),
            "code": m.code,
            "severity": m.severity,
            "message": m.message,
            "status": m.status,
            "created_at": m.created_at.isoformat() if m.created_at else None,
        }
        for m, emp in rows
    ]


def mark_exception_done(
    session: Session, *, message_id: str, company_id: str, actor: str
) -> TtEvalMessageRow:
    row = session.get(TtEvalMessageRow, message_id)
    if row is None or row.company_id != company_id:
        raise DomainError("not_found", "Exception not found.")
    row.status = "done"
    row.resolved_at = utc_now()
    row.resolved_by = actor[:100]
    return row


def create_correction(
    session: Session,
    *,
    company_id: str,
    employee_id: str,
    work_date: date,
    kind: str,
    payload: dict[str, Any],
    reason: str,
    requester: str,
) -> TtCorrectionRequestRow:
    if kind not in ("edit_punch", "add_punch", "delete_punch"):
        raise DomainError("invalid_kind", "kind must be edit_punch, add_punch, or delete_punch")
    if len((reason or "").strip()) < 3:
        raise DomainError("reason_required", "Reason must be at least 3 characters.")
    eid = UUID(str(employee_id))
    emp = session.get(EmployeeRow, eid)
    if emp is None or emp.company_id != company_id or emp.deleted_at is not None:
        raise DomainError("not_found", "Employee not found.")
    row = TtCorrectionRequestRow(
        id=new_id(),
        company_id=company_id,
        employee_id=eid,
        work_date=work_date,
        kind=kind,
        payload_json=json.dumps(payload or {}),
        reason=reason.strip()[:500],
        status="pending",
        requester=requester[:100],
        created_at=utc_now(),
    )
    session.add(row)
    session.flush()
    return row


def list_corrections(
    session: Session,
    *,
    company_id: str,
    status: str = "pending",
    employee_id: str | UUID | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    q = (
        select(TtCorrectionRequestRow, EmployeeRow)
        .join(EmployeeRow, EmployeeRow.id == TtCorrectionRequestRow.employee_id)
        .where(TtCorrectionRequestRow.company_id == company_id)
    )
    if status:
        q = q.where(TtCorrectionRequestRow.status == status)
    if employee_id:
        q = q.where(TtCorrectionRequestRow.employee_id == UUID(str(employee_id)))
    rows = session.execute(
        q.order_by(TtCorrectionRequestRow.created_at.desc()).limit(limit)
    ).all()
    return [
        {
            "id": c.id,
            "employee_id": c.employee_id,
            "employee_code": emp.code,
            "employee_name": emp.full_name,
            "work_date": c.work_date.isoformat(),
            "kind": c.kind,
            "payload": json.loads(c.payload_json or "{}"),
            "reason": c.reason,
            "status": c.status,
            "requester": c.requester,
            "approver": c.approver,
            "decision_note": c.decision_note,
            "created_at": c.created_at.isoformat() if c.created_at else None,
            "decided_at": c.decided_at.isoformat() if c.decided_at else None,
        }
        for c, emp in rows
    ]


def create_ot_request(
    session: Session,
    *,
    company_id: str,
    employee_id: str,
    work_date: date,
    requested_minutes: int,
    reason: str,
    requester: str,
) -> TtOtRequestRow:
    if int(requested_minutes) < 1:
        raise DomainError("invalid_ot", "Requested overtime must be at least 1 minute.")
    if len((reason or "").strip()) < 3:
        raise DomainError("reason_required", "Reason must be at least 3 characters.")
    eid = UUID(str(employee_id))
    emp = session.get(EmployeeRow, eid)
    if emp is None or emp.company_id != company_id or emp.deleted_at is not None:
        raise DomainError("not_found", "Employee not found.")
    pending = session.scalar(
        select(TtOtRequestRow).where(
            TtOtRequestRow.company_id == company_id,
            TtOtRequestRow.employee_id == eid,
            TtOtRequestRow.work_date == work_date,
            TtOtRequestRow.status == "pending",
        )
    )
    if pending is not None:
        raise DomainError("already_pending", "An overtime request is already pending for this day.")
    day = session.scalar(
        select(TtAttendanceDayRow).where(
            TtAttendanceDayRow.company_id == company_id,
            TtAttendanceDayRow.employee_id == eid,
            TtAttendanceDayRow.work_date == work_date,
        )
    )
    calculated = int(day.overtime_minutes or 0) if day else 0
    row = TtOtRequestRow(
        id=new_id(),
        company_id=company_id,
        employee_id=eid,
        work_date=work_date,
        calculated_minutes=calculated,
        requested_minutes=int(requested_minutes),
        approved_minutes=0,
        status="pending",
        reason=reason.strip()[:500],
        requester=requester[:100],
        created_at=utc_now(),
    )
    session.add(row)
    session.flush()
    return row


def list_ot_requests(
    session: Session,
    *,
    company_id: str,
    status: str = "pending",
    employee_id: str | UUID | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    q = (
        select(TtOtRequestRow, EmployeeRow)
        .join(EmployeeRow, EmployeeRow.id == TtOtRequestRow.employee_id)
        .where(TtOtRequestRow.company_id == company_id)
    )
    if status:
        q = q.where(TtOtRequestRow.status == status)
    if employee_id:
        q = q.where(TtOtRequestRow.employee_id == UUID(str(employee_id)))
    rows = session.execute(q.order_by(TtOtRequestRow.created_at.desc()).limit(limit)).all()
    return [
        {
            "id": o.id,
            "employee_id": o.employee_id,
            "employee_code": emp.code,
            "employee_name": emp.full_name,
            "work_date": o.work_date.isoformat(),
            "calculated_minutes": int(o.calculated_minutes or 0),
            "requested_minutes": int(o.requested_minutes or 0),
            "approved_minutes": int(o.approved_minutes or 0),
            "reason": o.reason,
            "status": o.status,
            "requester": o.requester,
            "approver": o.approver,
            "decision_note": o.decision_note,
            "created_at": o.created_at.isoformat() if o.created_at else None,
            "decided_at": o.decided_at.isoformat() if o.decided_at else None,
        }
        for o, emp in rows
    ]


def decide_ot_request(
    session: Session,
    *,
    request_id: str,
    company_id: str,
    decision: Literal["approve", "reject"],
    actor: str,
    note: str = "",
    approved_minutes: int | None = None,
) -> TtOtRequestRow:
    row = session.get(TtOtRequestRow, request_id)
    if row is None or row.company_id != company_id:
        raise DomainError("not_found", "Overtime request not found.")
    if row.status != "pending":
        raise DomainError("already_decided", f"Overtime request is already {row.status}.")
    row.approver = actor[:100]
    row.decision_note = (note or "").strip()[:500]
    row.decided_at = utc_now()
    if decision == "reject":
        row.status = "rejected"
        row.approved_minutes = 0
        return row
    minutes = (
        int(approved_minutes)
        if approved_minutes is not None
        else int(row.requested_minutes or row.calculated_minutes or 0)
    )
    if minutes < 1:
        raise DomainError("invalid_ot", "Approved overtime must be at least 1 minute.")
    row.approved_minutes = minutes
    row.status = "approved"
    # Durable payable OT — approved_overtime_minutes survives recompute; calculated OT stays separate.
    day = session.scalar(
        select(TtAttendanceDayRow).where(
            TtAttendanceDayRow.company_id == company_id,
            TtAttendanceDayRow.employee_id == row.employee_id,
            TtAttendanceDayRow.work_date == row.work_date,
        )
    )
    if day is not None:
        prev = int(getattr(day, "approved_overtime_minutes", 0) or 0)
        day.approved_overtime_minutes = max(prev, minutes)
        day.computed_at = utc_now()
    return row


def decide_correction(
    session: Session,
    *,
    correction_id: str,
    company_id: str,
    decision: Literal["approve", "reject"],
    actor: str,
    note: str = "",
) -> TtCorrectionRequestRow:
    from airfare_management.application.time_tracking_service import (
        _payload_hash,
        recompute_company_day,
    )

    row = session.get(TtCorrectionRequestRow, correction_id)
    if row is None or row.company_id != company_id:
        raise DomainError("not_found", "Correction not found.")
    if row.status != "pending":
        raise DomainError("already_decided", f"Correction is already {row.status}.")
    now = utc_now()
    row.approver = actor[:100]
    row.decision_note = (note or "").strip()[:500]
    row.decided_at = now
    if decision == "reject":
        row.status = "rejected"
        return row

    payload = json.loads(row.payload_json or "{}")
    if row.kind == "add_punch":
        emp = session.get(EmployeeRow, row.employee_id)
        event_time = wall_clock(datetime.fromisoformat(str(payload["event_time"])))
        direction = normalize_direction(str(payload.get("direction") or "IN"))
        # Negative source ids reserved for manual corrections (biometric IDs are positive).
        source_id = -abs(int(now.timestamp() * 1000) % 2_000_000_000) - (hash(row.id) % 997)
        punch = TtPunchRawRow(
            id=new_id(),
            company_id=company_id,
            source_punch_id=int(source_id),
            employee_code=(emp.code if emp else "") or "?",
            employee_id=row.employee_id,
            event_time=event_time,
            event_date=event_time.date(),
            direction=direction,
            payload_hash=_payload_hash(event_time, direction),
            is_manual=True,
            created_at=now,
            updated_at=now,
        )
        session.add(punch)
        session.add(
            TtPunchAuditRow(
                id=new_id(),
                company_id=company_id,
                punch_id=punch.id,
                actor=actor[:100],
                reason=f"correction:{row.id} {row.reason}"[:500],
                before_json="{}",
                after_json=json.dumps(
                    {"event_time": event_time.isoformat(), "direction": direction}
                ),
                created_at=now,
            )
        )
    elif row.kind == "edit_punch":
        punch = session.get(TtPunchRawRow, str(payload.get("punch_id") or ""))
        if punch is None or punch.company_id != company_id:
            raise DomainError("not_found", "Punch to edit not found.")
        before = {"event_time": punch.event_time.isoformat(), "direction": punch.direction}
        punch.event_time = wall_clock(datetime.fromisoformat(str(payload["event_time"])))
        punch.event_date = punch.event_time.date()
        punch.direction = normalize_direction(str(payload.get("direction") or punch.direction))
        punch.payload_hash = _payload_hash(punch.event_time, punch.direction)
        punch.is_manual = True
        punch.updated_at = now
        session.add(
            TtPunchAuditRow(
                id=new_id(),
                company_id=company_id,
                punch_id=punch.id,
                actor=actor[:100],
                reason=f"correction:{row.id} {row.reason}"[:500],
                before_json=json.dumps(before),
                after_json=json.dumps(
                    {"event_time": punch.event_time.isoformat(), "direction": punch.direction}
                ),
                created_at=now,
            )
        )
    elif row.kind == "delete_punch":
        punch = session.get(TtPunchRawRow, str(payload.get("punch_id") or ""))
        if punch is None or punch.company_id != company_id:
            raise DomainError("not_found", "Punch to delete not found.")
        before = {"event_time": punch.event_time.isoformat(), "direction": punch.direction}
        session.add(
            TtPunchAuditRow(
                id=new_id(),
                company_id=company_id,
                punch_id=punch.id,
                actor=actor[:100],
                reason=f"correction-delete:{row.id} {row.reason}"[:500],
                before_json=json.dumps(before),
                after_json=json.dumps({"deleted": True}),
                created_at=now,
            )
        )
        session.delete(punch)
    else:
        raise DomainError("invalid_kind", "Unknown correction kind.")

    row.status = "approved"
    recompute_company_day(session, company_id=company_id, work_date=row.work_date)
    return row


def week_start_for(day: date, *, first_weekday: int = 6) -> date:
    """Default week starts Sunday (6) — Bahrain/factory common; Monday=0 if preferred later."""
    delta = (day.weekday() - first_weekday) % 7
    return day - timedelta(days=delta)


def period_board(
    session: Session,
    *,
    company_id: str,
    week_start: date | None = None,
) -> dict[str, Any]:
    start = week_start or week_start_for(date.today())
    end = start + timedelta(days=6)
    days = list(
        session.scalars(
            select(TtAttendanceDayRow).where(
                TtAttendanceDayRow.company_id == company_id,
                TtAttendanceDayRow.work_date >= start,
                TtAttendanceDayRow.work_date <= end,
            )
        )
    )
    emp_ids = {d.employee_id for d in days}
    emps = {
        e.id: e
        for e in session.scalars(
            select(EmployeeRow).where(
                EmployeeRow.company_id == company_id,
                EmployeeRow.deleted_at.is_(None),
                EmployeeRow.active == True,  # noqa: E712
            )
        )
    }
    by_emp: dict[str, dict[str, Any]] = {}
    for eid, emp in emps.items():
        by_emp[eid] = {
            "employee_id": eid,
            "employee_code": emp.code,
            "employee_name": emp.full_name,
            "department": emp.department or "",
            "days": {},
            "worked_minutes": 0,
            "late_minutes": 0,
            "overtime_minutes": 0,
            "absent_days": 0,
        }
    for d in days:
        bucket = by_emp.get(d.employee_id)
        if not bucket:
            continue
        key = d.work_date.isoformat()
        bucket["days"][key] = {
            "status": d.status,
            "late_minutes": int(d.late_minutes or 0),
            "worked_minutes": int(d.worked_minutes or 0),
            "overtime_minutes": int(d.overtime_minutes or 0),
        }
        bucket["worked_minutes"] += int(d.worked_minutes or 0)
        bucket["late_minutes"] += int(d.late_minutes or 0)
        bucket["overtime_minutes"] += int(d.overtime_minutes or 0)
        if d.status in ("Absent", "Absent (Pending)"):
            bucket["absent_days"] += 1
    rows = sorted(by_emp.values(), key=lambda r: r["employee_code"])
    # Only employees with activity or assignment presence this week
    active_rows = [r for r in rows if r["days"] or r["employee_id"] in emp_ids]
    return {
        "week_start": start.isoformat(),
        "week_end": end.isoformat(),
        "dates": [(start + timedelta(days=i)).isoformat() for i in range(7)],
        "rows": active_rows if active_rows else rows[:200],
        "count": len(active_rows) if active_rows else min(len(rows), 200),
    }


def workplace_health_extra(session: Session, *, company_id: str) -> dict[str, Any]:
    today = date.today()
    open_ex = session.scalar(
        select(func.count())
        .select_from(TtEvalMessageRow)
        .where(
            TtEvalMessageRow.company_id == company_id,
            TtEvalMessageRow.status == "open",
        )
    ) or 0
    pending_corr = session.scalar(
        select(func.count())
        .select_from(TtCorrectionRequestRow)
        .where(
            TtCorrectionRequestRow.company_id == company_id,
            TtCorrectionRequestRow.status == "pending",
        )
    ) or 0
    pending_ot = session.scalar(
        select(func.count())
        .select_from(TtOtRequestRow)
        .where(
            TtOtRequestRow.company_id == company_id,
            TtOtRequestRow.status == "pending",
        )
    ) or 0
    on_leave = session.scalar(
        select(func.count())
        .select_from(TtAttendanceDayRow)
        .where(
            TtAttendanceDayRow.company_id == company_id,
            TtAttendanceDayRow.work_date == today,
            TtAttendanceDayRow.status == "On Leave",
        )
    ) or 0
    active_emps = list(
        session.scalars(
            select(EmployeeRow.id).where(
                EmployeeRow.company_id == company_id,
                EmployeeRow.deleted_at.is_(None),
                EmployeeRow.active == True,  # noqa: E712
            )
        )
    )
    assigned = {
        str(r)
        for r in session.scalars(
            select(TtEmployeeShiftRow.employee_id).where(
                TtEmployeeShiftRow.company_id == company_id,
                TtEmployeeShiftRow.effective_from <= today,
                or_(
                    TtEmployeeShiftRow.effective_to.is_(None),
                    TtEmployeeShiftRow.effective_to >= today,
                ),
            )
        )
    }
    missing_shift = sum(1 for eid in active_emps if str(eid) not in assigned)
    status_counts: dict[str, int] = {}
    for st, n in session.execute(
        select(TtAttendanceDayRow.status, func.count())
        .where(
            TtAttendanceDayRow.company_id == company_id,
            TtAttendanceDayRow.work_date == today,
        )
        .group_by(TtAttendanceDayRow.status)
    ):
        status_counts[str(st or "")] = int(n)
    return {
        "open_exceptions": int(open_ex),
        "pending_corrections": int(pending_corr),
        "pending_ot_requests": int(pending_ot),
        "missing_shift_assignments": int(missing_shift),
        "on_leave_today": int(on_leave),
        "today_status_counts": status_counts,
    }
