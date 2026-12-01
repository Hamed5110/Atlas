"""Sidebar badge counts: work waiting for the signed-in user, keyed by screen path."""

from __future__ import annotations

from collections.abc import Set
from datetime import date, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.schema import EssRequestRow, TicketRow

ESS_STAFF = frozenset({"admin", "hr", "manager", "SYSTEM_ADMIN", "HR_MANAGER"})
TICKET_APPROVERS = frozenset(
    {"admin", "hr", "finance", "manager", "SYSTEM_ADMIN", "HR_MANAGER", "FINANCE_MANAGER"}
)
EMPLOYEE_VIEWERS = frozenset({"admin", "hr", "manager", "auditor", "SYSTEM_ADMIN", "HR_MANAGER"})
EXPIRY_WINDOW_DAYS = 30
OPEN_ESS_STATUSES = ("submitted", "approved")


def _count(session: Session, query: Select[tuple[int]]) -> int:
    return int(session.scalar(query) or 0)


def _ess_badge(
    session: Session, roles: Set[str], own_employee_id: UUID | None
) -> dict[str, Any] | None:
    query = (
        select(func.count())
        .select_from(EssRequestRow)
        .where(EssRequestRow.deleted_at.is_(None), EssRequestRow.status.in_(OPEN_ESS_STATUSES))
    )
    if roles & ESS_STAFF:
        count = _count(session, query)
        return {"count": count, "tone": "warning", "kind": "ess_action"} if count else None
    if own_employee_id is None:
        return None
    count = _count(session, query.where(EssRequestRow.employee_id == own_employee_id))
    return {"count": count, "tone": "info", "kind": "ess_open"} if count else None


def _ticket_badge(session: Session) -> dict[str, Any] | None:
    count = _count(
        session,
        select(func.count())
        .select_from(TicketRow)
        .where(TicketRow.deleted_at.is_(None), TicketRow.status == "submitted"),
    )
    return {"count": count, "tone": "info", "kind": "tickets_submitted"} if count else None


def _document_badge(session: Session, today: date) -> dict[str, Any] | None:
    horizon = today + timedelta(days=EXPIRY_WINDOW_DAYS)
    active = (EmployeeRow.deleted_at.is_(None), EmployeeRow.active == True)  # noqa: E712 - MSSQL needs = 1
    expired = due = 0
    for column in (EmployeeRow.passport_expiry, EmployeeRow.visa_expiry):
        base = select(func.count()).select_from(EmployeeRow).where(*active)
        expired += _count(session, base.where(column < today))
        due += _count(session, base.where(column >= today, column <= horizon))
    total = expired + due
    if not total:
        return None
    return {
        "count": total,
        "tone": "danger" if expired else "warning",
        "kind": "documents_expiring",
        "expired": expired,
        "due": due,
    }


def compute_badges(
    session: Session,
    *,
    roles: Set[str],
    hidden: Set[str],
    own_employee_id: UUID | None,
    today: date | None = None,
) -> dict[str, dict[str, Any]]:
    """Non-zero counts only; screens the user cannot open never get a badge."""
    today = today or date.today()
    badges: dict[str, dict[str, Any]] = {}
    if "/ess" not in hidden and (badge := _ess_badge(session, roles, own_employee_id)):
        badges["/ess"] = badge
    if (
        "/allocation" not in hidden
        and roles & TICKET_APPROVERS
        and (badge := _ticket_badge(session))
    ):
        badges["/allocation"] = badge
    if (
        "/employees" not in hidden
        and roles & EMPLOYEE_VIEWERS
        and (badge := _document_badge(session, today))
    ):
        badges["/employees"] = badge
    return badges
