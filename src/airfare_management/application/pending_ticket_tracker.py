"""New Ticket (Pending) desk — same shape as Leave Tracker for the dashboard.

Statuses: submitted (Waiting for approval), approved (Waiting for payment), rejected.

Window: travel_date from (today - past_days) through (today + ahead_days).
Backdated applications (old travel dates) must still appear — this desk is for open
workflow, not "upcoming travel only".
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from airfare_management.application.reporting import (
    _emp_identity,
    _leave_end_or_one_way_purpose,
    _ticket_leave_remaining,
    _travel_one_way_status,
)
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.schema import LeaveReturnRow, TicketRow

PENDING_STATUSES = ("submitted", "approved", "rejected")
STATUS_ORDER = {
    "submitted": 0,
    "approved": 1,
    "rejected": 2,
}
OPEN_STATUSES = ("submitted", "approved")


def pending_ticket_tracker(
    session: Session,
    today: date,
    *,
    ahead_days: int = 365,
    past_days: int = 365,
) -> dict[str, Any]:
    """Pending tickets in the travel window (past + ahead).

    Open queue (submitted / approved) is oldest-first — Concur / Jupityr approval
    pattern so the longest wait clears first. Rejected stays newest-first.
    """
    start = today - timedelta(days=max(0, past_days))
    horizon = today + timedelta(days=max(0, ahead_days))
    rows = session.execute(
        select(TicketRow, EmployeeRow)
        .join(EmployeeRow, EmployeeRow.id == TicketRow.employee_id)
        .where(
            TicketRow.deleted_at.is_(None),
            TicketRow.status.in_(PENDING_STATUSES),
            TicketRow.travel_date >= start,
            TicketRow.travel_date <= horizon,
            EmployeeRow.deleted_at.is_(None),
        )
        .order_by(TicketRow.created_at.asc(), TicketRow.travel_date.asc())
    ).all()
    returns = {
        item.ticket_id: item
        for item in session.scalars(
            select(LeaveReturnRow).where(
                LeaveReturnRow.deleted_at.is_(None),
                LeaveReturnRow.ticket_id.in_([ticket.id for ticket, _ in rows] or [""]),
            )
        )
    }
    items: list[dict[str, Any]] = []
    for ticket, employee in rows:
        code, name, _dept, _emp_dept, sub = _emp_identity(employee)
        back = returns.get(ticket.id)
        leave_start, end = ticket.leave_start_date, ticket.leave_end_date
        travel = ticket.travel_date
        trip_label, one_way_status = _travel_one_way_status(
            getattr(ticket, "trip_type", None), getattr(ticket, "notes", None)
        )
        leave_key, _remaining = _ticket_leave_remaining(
            leave_start,
            end,
            back,
            today,
            one_way_status=one_way_status,
            travel_date=travel,
        )
        duration: int | str = ""
        if travel is not None and end is not None and end >= travel:
            duration = (end - travel).days + 1
        app_status = (ticket.status or "").strip().lower()
        if app_status not in STATUS_ORDER:
            continue
        created = getattr(ticket, "created_at", None)
        if created is None:
            created_iso = ""
        elif hasattr(created, "isoformat"):
            created_iso = created.isoformat()
        else:
            created_iso = str(created)
        waiting_days = 0
        if created is not None:
            created_day = created.date() if hasattr(created, "date") else None
            if created_day is None and created_iso:
                try:
                    created_day = date.fromisoformat(created_iso[:10])
                except ValueError:
                    created_day = None
            if created_day is not None:
                waiting_days = max(0, (today - created_day).days)
        items.append(
            {
                "ticket_id": ticket.id,
                "ticket_code": ticket.ticket_code,
                "employee_id": str(employee.id),
                "employee_code": code,
                "employee_name": name,
                "sub_section": sub,
                "trip_type": trip_label,
                "travel_date": travel.isoformat() if travel else "",
                "created_at": created_iso,
                "waiting_days": waiting_days,
                "leave_end_date": _leave_end_or_one_way_purpose(end, one_way_status),
                "one_way_status": one_way_status or "",
                "duration": duration,
                "leave_status": leave_key or "",
                "application_status": app_status,
                "version": int(getattr(ticket, "version", 1) or 1),
            }
        )

    # Status buckets; open queue oldest-first (clear backlog), rejected newest-first.
    by_status: dict[str, list[dict[str, Any]]] = {s: [] for s in STATUS_ORDER}
    for item in items:
        by_status[item["application_status"]].append(item)
    ordered: list[dict[str, Any]] = []
    for status in STATUS_ORDER:
        bucket = by_status[status]
        if status in OPEN_STATUSES:
            bucket.sort(key=lambda item: (item.get("created_at") or "", item["travel_date"] or ""))
        else:
            bucket.sort(key=lambda item: item.get("created_at") or "", reverse=True)
        ordered.extend(bucket)
    items = ordered

    counts = {status: 0 for status in STATUS_ORDER}
    for item in items:
        counts[item["application_status"]] += 1
    return {
        "as_of": today.isoformat(),
        "past_days": max(0, past_days),
        "ahead_days": max(0, ahead_days),
        "counts": counts,
        "items": items,
    }
