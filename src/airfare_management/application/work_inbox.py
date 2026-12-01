"""One list of work waiting on the signed-in user.

Zoho People (Approvals), greytHR (Action Center) and BambooHR (Inbox) all surface the
records a person should act on, instead of a count on a menu. This collects the same
signals the sidebar badges and the leave tracker already use, scoped by role and by
screens the user is not allowed to open.
"""

from __future__ import annotations

from collections.abc import Set
from datetime import date, timedelta
from typing import Any
from urllib.parse import quote
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from airfare_management.application.leave_tracker import leave_tracker
from airfare_management.application.loan_terms import fallback_plan, plan_summary
from airfare_management.application.nav_badges import (
    EMPLOYEE_VIEWERS,
    ESS_STAFF,
    TICKET_APPROVERS,
)
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.schema import (
    EssRequestRow,
    LoanInstallmentRow,
    LoanRow,
    TicketRow,
)

DOCUMENT_HORIZON_DAYS = 60
DOCUMENT_SOON_DAYS = 30
LOAN_SOON_DAYS = 7
PER_KIND = 20
TOTAL = 40
_SEVERITY = {"danger": 0, "warning": 1, "info": 2}


def _active_employee() -> tuple[Any, ...]:
    return (EmployeeRow.deleted_at.is_(None), EmployeeRow.active == True)  # noqa: E712


def _href(path: str, **query: str) -> str:
    if not query:
        return path
    return path + "?" + "&".join(f"{key}={quote(value)}" for key, value in query.items())


def _item(
    *,
    kind: str,
    severity: str,
    employee: EmployeeRow | None,
    due: date | None,
    href: str,
    entity_id: str,
    document: str | None = None,
    days: int | None = None,
) -> dict[str, Any]:
    return {
        "id": f"{kind}:{entity_id}" + (f":{document}" if document else ""),
        "kind": kind,
        "severity": severity,
        "due": due.isoformat() if due else None,
        "days": days,
        "href": href,
        "employee_code": employee.code if employee else "",
        "employee_name": employee.full_name if employee else "",
        "document": document,
    }


def _documents(session: Session, today: date) -> list[dict[str, Any]]:
    horizon = today + timedelta(days=DOCUMENT_HORIZON_DAYS)
    soon = today + timedelta(days=DOCUMENT_SOON_DAYS)
    rows = session.scalars(
        select(EmployeeRow).where(
            *_active_employee(),
            or_(
                EmployeeRow.passport_expiry <= horizon,
                EmployeeRow.visa_expiry <= horizon,
            ),
        )
    ).all()
    items: list[dict[str, Any]] = []
    for employee in rows:
        for document, expiry in (
            ("passport", employee.passport_expiry),
            ("visa", employee.visa_expiry),
        ):
            if expiry is None or expiry > horizon:
                continue
            if expiry < today:
                kind, severity = "document_expired", "danger"
            elif expiry <= soon:
                kind, severity = "document_due", "warning"
            else:
                kind, severity = "document_due", "info"
            items.append(
                _item(
                    kind=kind,
                    severity=severity,
                    employee=employee,
                    due=expiry,
                    href=_href("/employees", edit=str(employee.id)),
                    entity_id=str(employee.id),
                    document=document,
                    days=(expiry - today).days,
                )
            )
    return items


def _ess(
    session: Session, today: date, *, staff: bool, own_employee_id: UUID | None
) -> list[dict[str, Any]]:
    query = (
        select(EssRequestRow, EmployeeRow)
        .join(EmployeeRow, EmployeeRow.id == EssRequestRow.employee_id)
        .where(
            EssRequestRow.deleted_at.is_(None),
            EmployeeRow.deleted_at.is_(None),
            EssRequestRow.status.in_(("submitted", "approved")),
        )
    )
    if not staff:
        if own_employee_id is None:
            return []
        query = query.where(EssRequestRow.employee_id == own_employee_id)
    items: list[dict[str, Any]] = []
    for request, employee in session.execute(query).all():
        if request.status == "approved" and request.ticket_id:
            continue
        if staff and request.status == "submitted":
            kind, severity, href = (
                "ess_review",
                "warning",
                _href("/ess", request=request.id),
            )
        elif staff:
            kind, severity, href = (
                "ess_ready",
                "info",
                _href("/allocation", ess=request.id),
            )
        else:
            kind, severity, href = "ess_waiting", "info", "/ess"
        items.append(
            _item(
                kind=kind,
                severity=severity,
                employee=employee,
                due=request.travel_date,
                href=href,
                entity_id=request.id,
                days=(request.travel_date - today).days,
            )
        )
    return items


def _tickets(session: Session, today: date) -> list[dict[str, Any]]:
    rows = session.execute(
        select(TicketRow, EmployeeRow)
        .join(EmployeeRow, EmployeeRow.id == TicketRow.employee_id)
        .where(
            TicketRow.deleted_at.is_(None),
            EmployeeRow.deleted_at.is_(None),
            TicketRow.status == "submitted",
        )
    ).all()
    return [
        _item(
            kind="ticket_review",
            severity="warning",
            employee=employee,
            due=ticket.travel_date,
            href=_href("/allocation", ticket=ticket.id, view="documents"),
            entity_id=ticket.id,
            days=(ticket.travel_date - today).days,
        )
        for ticket, employee in rows
    ]


def _leave(session: Session, today: date) -> list[dict[str, Any]]:
    employees = {
        str(row.id): row
        for row in session.scalars(select(EmployeeRow).where(EmployeeRow.deleted_at.is_(None)))
    }
    items: list[dict[str, Any]] = []
    for entry in leave_tracker(session, today)["items"]:
        if entry["status"] not in {"overdue", "due_back"}:
            continue
        employee = employees.get(entry["employee_id"])
        due = date.fromisoformat(entry["due_back_date"])
        overdue = entry["status"] == "overdue"
        items.append(
            _item(
                kind="leave_overdue" if overdue else "leave_due",
                severity="danger" if overdue else "warning",
                employee=employee,
                due=due,
                href=_href("/allocation", ticket=entry["ticket_id"], view="documents"),
                entity_id=entry["ticket_id"],
                days=-(entry["days_late"] or 0) if overdue else 0,
            )
        )
    return items


def _loans(session: Session, today: date) -> list[dict[str, Any]]:
    soon = today + timedelta(days=LOAN_SOON_DAYS)
    rows = session.execute(
        select(LoanRow, EmployeeRow)
        .join(EmployeeRow, EmployeeRow.id == LoanRow.employee_id)
        .where(
            LoanRow.deleted_at.is_(None),
            LoanRow.status != "settled",
            LoanRow.outstanding > 0,
            EmployeeRow.deleted_at.is_(None),
        )
    ).all()
    items: list[dict[str, Any]] = []
    for loan, employee in rows:
        if loan.deferred_until is not None and loan.deferred_until > today:
            continue
        stored = session.scalars(
            select(LoanInstallmentRow)
            .where(
                LoanInstallmentRow.loan_id == loan.id,
                LoanInstallmentRow.deleted_at.is_(None),
            )
            .order_by(LoanInstallmentRow.number)
        ).all()
        summary = plan_summary(loan, stored or fallback_plan(loan))
        due = summary["next_due_date"]
        if due is None or due > soon:
            continue
        overdue = due < today
        items.append(
            _item(
                kind="loan_overdue" if overdue else "loan_due",
                severity="danger" if overdue else "warning",
                employee=employee,
                due=due,
                href=_href("/loans", loan=loan.id),
                entity_id=loan.id,
                days=(due - today).days,
            )
        )
    return items


def work_inbox(
    session: Session,
    *,
    roles: Set[str],
    hidden: Set[str],
    own_employee_id: UUID | None,
    today: date | None = None,
) -> dict[str, Any]:
    """Actionable items this user can open, most urgent first."""
    today = today or date.today()
    groups: list[list[dict[str, Any]]] = []
    if "/ess" not in hidden:
        groups.append(
            _ess(session, today, staff=bool(roles & ESS_STAFF), own_employee_id=own_employee_id)
        )
    if "/allocation" not in hidden and roles & TICKET_APPROVERS:
        groups.append(_tickets(session, today))
    if "/employees" not in hidden and roles & EMPLOYEE_VIEWERS:
        groups.append(_documents(session, today))
    if roles & TICKET_APPROVERS:
        groups.append(_leave(session, today))
    if "/loans" not in hidden and roles & TICKET_APPROVERS:
        groups.append(_loans(session, today))

    collected: list[dict[str, Any]] = []
    for group in groups:
        group.sort(key=lambda item: (item["due"] or "9999-99-99", item["employee_name"]))
        collected.extend(group[:PER_KIND])
    collected.sort(
        key=lambda item: (
            _SEVERITY[item["severity"]],
            item["due"] or "9999-99-99",
            item["employee_name"],
            item["kind"],
        )
    )
    visible = collected[:TOTAL]
    counts = {name: 0 for name in _SEVERITY}
    for item in visible:
        counts[item["severity"]] += 1
    return {
        "as_of": today.isoformat(),
        "total": len(visible),
        "truncated": len(collected) > TOTAL,
        "counts": counts,
        "items": visible,
    }
