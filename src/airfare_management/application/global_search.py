"""Command-palette search across employees, tickets, loans and ESS requests.

Each group is returned only when the caller's role may see it and its screen is not hidden,
mirroring the dashboard insight scoping.
"""

from __future__ import annotations

import re
from collections.abc import Set
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.orm import Session

from airfare_management.application.nav_badges import (
    EMPLOYEE_VIEWERS,
    ESS_STAFF,
    TICKET_APPROVERS,
)
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.schema import (
    EssRequestRow,
    LoanRow,
    TicketRow,
    format_display_code,
)

FINANCE_VIEWERS = TICKET_APPROVERS | {"auditor"}
MIN_QUERY = 2
DEFAULT_LIMIT = 6
MAX_LIMIT = 20
DISPLAY_NUMBER = re.compile(r"^(?:([A-Za-z]{1,2})-?)?0*(\d{1,9})$")
ROUTE = re.compile(r"^([A-Za-z]{3})\s*(?:-|>|→|\s)\s*([A-Za-z]{3})$")


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _money(value: Decimal | None) -> str:
    return str(Decimal(value or 0).quantize(Decimal("0.001")))


def _visible(path: str, hidden: Set[str], roles: Set[str], allowed: Set[str]) -> bool:
    return path not in hidden and bool(roles & allowed)


def _employee_match(pattern: str) -> ColumnElement[bool]:
    return or_(
        EmployeeRow.code.ilike(pattern, escape="\\"),
        EmployeeRow.full_name.ilike(pattern, escape="\\"),
        EmployeeRow.arabic_name.ilike(pattern, escape="\\"),
    )


def _employees(session: Session, pattern: str, limit: int) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(EmployeeRow)
        .where(
            EmployeeRow.deleted_at.is_(None),
            or_(
                _employee_match(pattern),
                EmployeeRow.cpr_no.ilike(pattern, escape="\\"),
                EmployeeRow.passport_no.ilike(pattern, escape="\\"),
                EmployeeRow.whatsapp_mobile.ilike(pattern, escape="\\"),
                EmployeeRow.email.ilike(pattern, escape="\\"),
            ),
        )
        .order_by(EmployeeRow.active.desc(), EmployeeRow.code)
        .limit(limit)
    ).all()
    return [
        {
            "id": str(row.id),
            "code": row.code,
            "name": row.full_name,
            "department": row.department or "",
            "designation": row.designation or "",
            "active": bool(row.active),
        }
        for row in rows
    ]


def _tickets(
    session: Session, term: str, pattern: str, number: int | None, limit: int
) -> list[dict[str, Any]]:
    filters = [_employee_match(pattern)]
    if number is not None:
        filters.append(TicketRow.ticket_number == number)
    route = ROUTE.match(term)
    if route:
        origin, destination = route.group(1).upper(), route.group(2).upper()
        filters.append(
            (TicketRow.origin_code == origin) & (TicketRow.destination_code == destination)
        )
    rows = session.execute(
        select(TicketRow, EmployeeRow.code, EmployeeRow.full_name)
        .join(EmployeeRow, EmployeeRow.id == TicketRow.employee_id)
        .where(TicketRow.deleted_at.is_(None), or_(*filters))
        .order_by(TicketRow.travel_date.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": ticket.id,
            "code": format_display_code("T", ticket.ticket_number) or ticket.id[:8],
            "employee_code": code,
            "employee_name": name,
            "route": f"{ticket.origin_code}-{ticket.destination_code}",
            "travel_date": ticket.travel_date.isoformat(),
            "status": ticket.status,
            "cost": _money(ticket.ticket_cost),
        }
        for ticket, code, name in rows
    ]


def _loans(session: Session, pattern: str, number: int | None, limit: int) -> list[dict[str, Any]]:
    filters = [_employee_match(pattern)]
    if number is not None:
        filters.append(LoanRow.loan_number == number)
    rows = session.execute(
        select(LoanRow, EmployeeRow.code, EmployeeRow.full_name)
        .join(EmployeeRow, EmployeeRow.id == LoanRow.employee_id)
        .where(LoanRow.deleted_at.is_(None), or_(*filters))
        .order_by(LoanRow.created_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": loan.id,
            "code": format_display_code("L", loan.loan_number) or loan.id[:8],
            "employee_code": code,
            "employee_name": name,
            "outstanding": _money(loan.outstanding),
            "status": loan.status,
        }
        for loan, code, name in rows
    ]


def _ess(session: Session, pattern: str, limit: int) -> list[dict[str, Any]]:
    rows = session.execute(
        select(EssRequestRow, EmployeeRow.code, EmployeeRow.full_name)
        .join(EmployeeRow, EmployeeRow.id == EssRequestRow.employee_id)
        .where(EssRequestRow.deleted_at.is_(None), _employee_match(pattern))
        .order_by(EssRequestRow.travel_date.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": request.id,
            "employee_code": code,
            "employee_name": name,
            "request_type": request.request_type,
            "travel_date": request.travel_date.isoformat(),
            "status": request.status,
        }
        for request, code, name in rows
    ]


def global_search(
    session: Session,
    query: str,
    *,
    roles: Set[str],
    hidden: Set[str],
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Return matching records grouped by type, limited per group."""
    term = " ".join(query.split())
    result: dict[str, Any] = {"query": term}
    if len(term) < MIN_QUERY:
        return result
    limit = max(1, min(limit, MAX_LIMIT))
    pattern = _like(term)
    found = DISPLAY_NUMBER.match(term)
    prefix = (found.group(1) or "").upper() if found else ""
    number = int(found.group(2)) if found else None
    if _visible("/employees", hidden, roles, EMPLOYEE_VIEWERS):
        result["employees"] = _employees(session, pattern, limit)
    if _visible("/allocation", hidden, roles, FINANCE_VIEWERS):
        ticket_number = number if prefix in {"", "T"} else None
        result["tickets"] = _tickets(session, term, pattern, ticket_number, limit)
    if _visible("/loans", hidden, roles, FINANCE_VIEWERS):
        loan_number = number if prefix in {"", "L"} else None
        result["loans"] = _loans(session, pattern, loan_number, limit)
    if _visible("/ess", hidden, roles, ESS_STAFF | {"auditor"}):
        result["ess"] = _ess(session, pattern, limit)
    return result
