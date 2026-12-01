"""Leave tracker: who is on leave, who is due back, returned, or employee-cancelled.

Leave dates come from tickets (``leave_start_date`` / ``leave_end_date``); the end date
is the last day of leave, so the employee is due back the next day. HR records the
actual return — or an **employee cancel** when they will not return / trip is off —
in ``leave_returns`` (``outcome`` = returned | cancelled).

One-way desk rules (allocation purposes):

- **Return booked later** (outbound): stays on the dashboard as **on leave** with
  leave-end purpose text; only **Employee cancel** (no Mark returned). Remains in
  Travel Summary as On leave until cancelled or superseded.
- **Return back ticket** (inbound): appears on the dashboard with **Mark returned**
  and **Employee cancel**. When this ticket exists, the prior outbound
  "return booked later" for the same employee is hidden from the dashboard only
  (register / history keep both tickets).

Research: Rework/Actec-style leave case closure — return is deliberate; cancel voids
an open/active leave so overdue cases do not sit forever without a disposition.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from airfare_management.application.reporting import (
    _leave_end_or_one_way_purpose,
    _travel_one_way_status,
)
from airfare_management.domain.models import DomainError
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.schema import LeaveReturnRow, TicketRow

# Leave tracking turns ON only after Mark paid (not while waiting for approval/payment).
LIVE_STATUSES = ("paid",)
# A return-back ticket in workflow also supersedes the outbound on the dashboard.
SUPERSEDE_STATUSES = ("submitted", "approved", "paid")
OUTCOME_RETURNED = "returned"
OUTCOME_CANCELLED = "cancelled"
LeaveOutcome = Literal["returned", "cancelled"]
PURPOSE_RETURN_LATER = "Return booked later"
PURPOSE_RETURN_BACK = "Return back ticket"
PURPOSE_CANCELLATION = "Cancellation"
STATUS_ORDER = {
    "overdue": 0,
    "due_back": 1,
    "on_leave": 2,
    "upcoming": 3,
    "returned": 4,
    "cancelled": 5,
}
OPEN_LOOKBACK_DAYS = 365
CLOSED_OUTCOMES = {OUTCOME_RETURNED, OUTCOME_CANCELLED}


def _active_return(session: Session, ticket_id: str) -> LeaveReturnRow | None:
    return session.scalar(
        select(LeaveReturnRow).where(
            LeaveReturnRow.ticket_id == ticket_id, LeaveReturnRow.deleted_at.is_(None)
        )
    )


def _one_way_purpose(ticket: TicketRow) -> str:
    _trip, purpose = _travel_one_way_status(
        getattr(ticket, "trip_type", None), getattr(ticket, "notes", None)
    )
    return (purpose or "").strip()


def _window_dates(ticket: TicketRow) -> tuple[date | None, date | None]:
    """Leave window, or travel_date stand-in for one-way purpose tickets."""
    start, end = ticket.leave_start_date, ticket.leave_end_date
    if start is not None and end is not None:
        return start, end
    purpose = _one_way_purpose(ticket)
    if purpose in {PURPOSE_RETURN_LATER, PURPOSE_RETURN_BACK, PURPOSE_CANCELLATION}:
        travel = ticket.travel_date
        if travel is not None:
            return travel, travel
    return start, end


def _employee_has_return_back(
    session: Session,
    *,
    employee_id: object,
    after_travel: date | None,
    exclude_ticket_id: str | None = None,
) -> bool:
    """True when a return-back ticket exists for this employee (dashboard supersede)."""
    rows = session.scalars(
        select(TicketRow).where(
            TicketRow.employee_id == employee_id,
            TicketRow.deleted_at.is_(None),
            TicketRow.status.in_(SUPERSEDE_STATUSES),
        )
    ).all()
    for ticket in rows:
        if exclude_ticket_id and ticket.id == exclude_ticket_id:
            continue
        if _one_way_purpose(ticket) != PURPOSE_RETURN_BACK:
            continue
        if after_travel is not None and ticket.travel_date is not None:
            if ticket.travel_date < after_travel:
                continue
        return True
    return False


def leave_tracker(
    session: Session, today: date, *, past_days: int = 60, ahead_days: int = 30
) -> dict[str, Any]:
    """Open leaves until the return is recorded, plus recent returns and upcoming leaves.

    A leave with no recorded return stays listed (up to ``OPEN_LOOKBACK_DAYS``) so an
    overdue employee never drops off silently; returned leaves follow ``past_days``.

    One-way **return booked later** stays as on leave (cancel only) until cancelled or
    a later **return back ticket** appears (then the outbound is hidden from this desk).
    """
    returned_since = today - timedelta(days=past_days)
    lookback = today - timedelta(days=max(past_days, OPEN_LOOKBACK_DAYS))
    horizon = today + timedelta(days=ahead_days)
    rows = session.execute(
        select(TicketRow, EmployeeRow)
        .join(EmployeeRow, EmployeeRow.id == TicketRow.employee_id)
        .where(
            TicketRow.deleted_at.is_(None),
            TicketRow.status.in_(LIVE_STATUSES),
            EmployeeRow.deleted_at.is_(None),
            or_(
                # Classic leave window
                (
                    TicketRow.leave_start_date.is_not(None)
                    & TicketRow.leave_end_date.is_not(None)
                    & (TicketRow.leave_end_date >= lookback)
                    & (TicketRow.leave_start_date <= horizon)
                ),
                # One-way purpose tickets (may have empty leave dates)
                (
                    TicketRow.travel_date.is_not(None)
                    & (TicketRow.travel_date >= lookback)
                    & (TicketRow.travel_date <= horizon)
                ),
            ),
        )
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
        purpose = _one_way_purpose(ticket)
        start, end = _window_dates(ticket)
        if start is None or end is None:
            continue
        # Round-trip / dated leave: require real leave columns (travel-only rows skipped).
        if not purpose and (ticket.leave_start_date is None or ticket.leave_end_date is None):
            continue
        # Outbound return-booked-later drops off dashboard once return-back exists.
        if purpose == PURPOSE_RETURN_LATER and _employee_has_return_back(
            session,
            employee_id=ticket.employee_id,
            after_travel=ticket.travel_date,
            exclude_ticket_id=ticket.id,
        ):
            continue

        due_back = end + timedelta(days=1)
        back = returns.get(ticket.id)
        if back is not None and end < returned_since:
            continue
        days_late: int | None = None
        outcome = OUTCOME_RETURNED
        can_mark_returned = purpose != PURPOSE_RETURN_LATER
        if back is not None:
            outcome = (getattr(back, "outcome", None) or OUTCOME_RETURNED).strip().lower()
            if outcome not in CLOSED_OUTCOMES:
                outcome = OUTCOME_RETURNED
            if outcome == OUTCOME_CANCELLED:
                status = "cancelled"
            else:
                status = "returned"
                days_late = (back.actual_return_date - due_back).days
        elif purpose == PURPOSE_RETURN_LATER:
            # Stay on leave until cancel or superseded by return-back ticket.
            status = "on_leave" if today >= start else "upcoming"
        elif today < start:
            status = "upcoming"
        elif today <= end:
            status = "on_leave"
        elif today == due_back:
            status = "due_back"
        else:
            status = "overdue"
            days_late = (today - due_back).days

        leave_end_display = _leave_end_or_one_way_purpose(
            ticket.leave_end_date if ticket.leave_end_date is not None else None,
            purpose,
        )
        items.append(
            {
                "ticket_id": ticket.id,
                "ticket_code": ticket.ticket_code,
                "employee_id": str(employee.id),
                "employee_code": employee.code,
                "employee_name": employee.full_name,
                "travel_date": ticket.travel_date.isoformat(),
                "leave_start_date": start.isoformat(),
                "leave_end_date": end.isoformat(),
                "leave_end_display": leave_end_display or end.isoformat(),
                "one_way_status": purpose,
                "can_mark_returned": can_mark_returned,
                "due_back_date": due_back.isoformat(),
                "status": status,
                "outcome": outcome if back is not None else None,
                "days_late": days_late,
                "leave_days": (end - start).days + 1,
                "actual_return_date": (
                    back.actual_return_date.isoformat() if back is not None else None
                ),
                "return_note": back.note if back is not None else "",
            }
        )
    items.sort(
        key=lambda item: (
            STATUS_ORDER[item["status"]],
            -(item["days_late"] or 0) if item["status"] == "overdue" else 0,
            item["leave_start_date"] if item["status"] == "upcoming" else item["leave_end_date"],
        )
    )
    counts = {status: 0 for status in STATUS_ORDER}
    for item in items:
        counts[item["status"]] += 1
    return {"as_of": today.isoformat(), "counts": counts, "items": items}


def employee_ids_on_leave(
    session: Session,
    *,
    company_id: str,
    work_date: date,
) -> set[str]:
    """Employees who Travel Summary still treats as open leave on ``work_date``.

    Matches Leave Tracker / Travel Summary: paid tickets with an open leave case
    (no Mark returned / Employee cancel). Coverage is:

    - classic leave_start..leave_end, **including due_back / overdue** days after
      leave_end until a leave_returns row closes the case (so attendance is
      ``On Leave``, not unauthorized ``Absent``)
    - one-way purpose windows from ``_window_dates`` (return booked later / back)

    SAP/SF pattern: planned Time Off collides with attendance so those days are
    not unauthorized absence.
    """
    lookback = work_date - timedelta(days=OPEN_LOOKBACK_DAYS)
    tickets = list(
        session.scalars(
            select(TicketRow)
            .join(EmployeeRow, EmployeeRow.id == TicketRow.employee_id)
            .where(
                EmployeeRow.company_id == company_id,
                EmployeeRow.deleted_at.is_(None),
                TicketRow.deleted_at.is_(None),
                TicketRow.status.in_(LIVE_STATUSES),
                or_(
                    (
                        TicketRow.leave_start_date.is_not(None)
                        & TicketRow.leave_end_date.is_not(None)
                        & (TicketRow.leave_start_date <= work_date)
                        & (TicketRow.leave_end_date >= lookback)
                    ),
                    (
                        TicketRow.travel_date.is_not(None)
                        & (TicketRow.travel_date <= work_date)
                        & (TicketRow.travel_date >= lookback)
                    ),
                ),
            )
        )
    )
    out: set[str] = set()
    for ticket in tickets:
        purpose = _one_way_purpose(ticket)
        start, end = _window_dates(ticket)
        if start is None or end is None:
            continue
        # Round-trip / dated leave: require real leave columns (same as tracker).
        if not purpose and (ticket.leave_start_date is None or ticket.leave_end_date is None):
            continue
        if work_date < start:
            continue
        back = _active_return(session, ticket.id)
        if back is not None:
            outcome = (getattr(back, "outcome", None) or OUTCOME_RETURNED).strip().lower()
            if outcome == OUTCOME_CANCELLED:
                continue
            # Mark returned: still On Leave for days before the actual return date.
            if work_date >= back.actual_return_date:
                continue
        # Open Travel Summary case (on_leave / due_back / overdue): not Absent
        # until Mark returned or Employee cancel.
        emp_id = str(getattr(ticket, "employee_id", "") or "")
        if emp_id:
            out.add(emp_id)
    return out


def record_leave_return(
    session: Session,
    ticket_id: str,
    actual_return_date: date,
    *,
    today: date,
    note: str = "",
    actor: str | None = None,
    outcome: LeaveOutcome = OUTCOME_RETURNED,
) -> LeaveReturnRow:
    """Close an open leave: mark returned, or employee-cancelled (will not return)."""
    ticket = session.get(TicketRow, ticket_id)
    if ticket is None or ticket.deleted_at is not None or ticket.status not in LIVE_STATUSES:
        raise DomainError("not_found", "Ticket not found.")
    purpose = _one_way_purpose(ticket)
    start, end = _window_dates(ticket)
    if start is None or end is None:
        raise DomainError(
            "leave_dates_missing", "This ticket has no leave dates; add them on the ticket first."
        )
    if outcome not in CLOSED_OUTCOMES:
        raise DomainError("invalid_leave_outcome", "Outcome must be returned or cancelled.")
    if purpose == PURPOSE_RETURN_LATER and outcome == OUTCOME_RETURNED:
        raise DomainError(
            "return_back_required",
            "This is a return-booked-later outbound. Issue a return-back ticket, "
            "then mark that ticket returned — or use Employee cancel if the trip is off.",
        )
    if actual_return_date > today:
        raise DomainError(
            "return_in_future",
            "The date cannot be in the future."
            if outcome == OUTCOME_CANCELLED
            else "The return date cannot be in the future.",
        )
    cleaned = note.strip()[:500]
    if outcome == OUTCOME_CANCELLED:
        if len(cleaned) < 3:
            raise DomainError(
                "cancel_reason_required",
                "Enter a short reason for employee cancel (trip cancelled, will not return, etc.).",
            )
        # Cancel closes the case; date is the decision day (may be before leave start).
    elif purpose in {PURPOSE_RETURN_BACK, PURPOSE_CANCELLATION}:
        # Return-back / cancellation may close on the travel day itself.
        if actual_return_date < start:
            raise DomainError(
                "return_before_leave",
                f"The return date must be on or after the travel date ({start:%d %b %Y}).",
            )
    elif actual_return_date <= start:
        raise DomainError(
            "return_before_leave",
            f"The return date must be after the leave start ({start:%d %b %Y}).",
        )
    item = _active_return(session, ticket.id)
    if item is None:
        item = LeaveReturnRow(
            ticket_id=ticket.id,
            employee_id=UUID(str(ticket.employee_id)),
            actual_return_date=actual_return_date,
            outcome=outcome,
            note=cleaned,
            created_by=actor,
        )
        session.add(item)
    else:
        item.actual_return_date = actual_return_date
        item.outcome = outcome
        item.note = cleaned
        item.updated_by = actor
        item.version += 1
    # Closing the inbound return-back also closes prior outbound return-booked-later
    # leave cases for the same employee (summary / register stay coherent).
    if purpose == PURPOSE_RETURN_BACK and outcome == OUTCOME_RETURNED:
        _close_superseded_return_later(
            session,
            employee_id=ticket.employee_id,
            before_travel=ticket.travel_date,
            actual_return_date=actual_return_date,
            note=cleaned or "Closed by return-back ticket",
            actor=actor,
            exclude_ticket_id=ticket.id,
        )
    session.flush()
    return item


def _close_superseded_return_later(
    session: Session,
    *,
    employee_id: object,
    before_travel: date | None,
    actual_return_date: date,
    note: str,
    actor: str | None,
    exclude_ticket_id: str | None,
) -> None:
    rows = session.scalars(
        select(TicketRow).where(
            TicketRow.employee_id == employee_id,
            TicketRow.deleted_at.is_(None),
            TicketRow.status.in_(LIVE_STATUSES),
        )
    ).all()
    for prior in rows:
        if exclude_ticket_id and prior.id == exclude_ticket_id:
            continue
        if _one_way_purpose(prior) != PURPOSE_RETURN_LATER:
            continue
        if (
            before_travel is not None
            and prior.travel_date is not None
            and prior.travel_date > before_travel
        ):
            continue
        existing = _active_return(session, prior.id)
        if existing is not None:
            continue
        session.add(
            LeaveReturnRow(
                ticket_id=prior.id,
                employee_id=UUID(str(prior.employee_id)),
                actual_return_date=actual_return_date,
                outcome=OUTCOME_RETURNED,
                note=note[:500],
                created_by=actor,
            )
        )


def undo_leave_return(session: Session, ticket_id: str, *, actor: str | None = None) -> None:
    """Remove the recorded return/cancel so the leave shows as open again."""
    item = _active_return(session, ticket_id)
    if item is None:
        raise DomainError("not_found", "No return or cancel is recorded for this ticket.")
    item.deleted_at = datetime.now(UTC)
    item.updated_by = actor
    session.flush()
