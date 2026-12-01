"""Sidebar badges: role scoping, hidden screens, non-zero only, expiry bands."""

from __future__ import annotations

from collections.abc import Set
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from airfare_management.application.nav_badges import compute_badges
from airfare_management.infrastructure.database import Base, EmployeeRow
from airfare_management.infrastructure.schema import EssRequestRow, TicketRow

TODAY = date(2026, 10, 31)


def _session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine)


def _badges(
    session: Session,
    roles: Set[str],
    hidden: Set[str] = frozenset(),
    own: UUID | None = None,
) -> dict[str, dict[str, Any]]:
    return compute_badges(session, roles=roles, hidden=hidden, own_employee_id=own, today=TODAY)


def _employee(session: Session, code: str, **fields: object) -> EmployeeRow:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    row = EmployeeRow(
        id=uuid4(),
        code=code,
        full_name=f"Employee {code}",
        company_id=str(uuid4()),
        join_date=date(2020, 1, 1),
        created_at=now,
        updated_at=now,
        **fields,
    )
    session.add(row)
    session.flush()
    return row


def _ess(session: Session, employee: EmployeeRow, status: str) -> None:
    session.add(
        EssRequestRow(
            employee_id=employee.id,
            request_type="airfare",
            travel_date=TODAY + timedelta(days=30),
            origin_code="BAH",
            destination_code="BOM",
            status=status,
        )
    )


def _ticket(session: Session, employee: EmployeeRow, status: str) -> None:
    session.add(
        TicketRow(
            employee_id=employee.id,
            travel_date=TODAY,
            origin_code="BAH",
            destination_code="BOM",
            ticket_cost=Decimal("100"),
            entitlement=Decimal("100"),
            company_paid=Decimal("100"),
            status=status,
        )
    )


def _seed(session: Session) -> tuple[EmployeeRow, EmployeeRow]:
    alice = _employee(
        session,
        "E1",
        passport_expiry=TODAY - timedelta(days=3),
        visa_expiry=TODAY + timedelta(days=10),
    )
    bob = _employee(session, "E2", passport_expiry=TODAY + timedelta(days=200))
    _employee(session, "E3", passport_expiry=TODAY - timedelta(days=1), active=False)
    _ess(session, alice, "submitted")
    _ess(session, alice, "approved")
    _ess(session, bob, "submitted")
    _ess(session, bob, "allocated")
    _ess(session, bob, "rejected")
    _ticket(session, alice, "submitted")
    _ticket(session, bob, "approved")
    session.commit()
    return alice, bob


def test_hr_staff_see_every_badge_with_counts() -> None:
    """HR sees company-wide open ESS, submitted tickets and document expiry."""
    with _session() as session:
        _seed(session)
        badges = _badges(session, {"hr"})
    assert badges["/ess"] == {"count": 3, "tone": "warning", "kind": "ess_action"}
    assert badges["/allocation"] == {"count": 1, "tone": "info", "kind": "tickets_submitted"}
    assert badges["/employees"] == {
        "count": 2,
        "tone": "danger",
        "kind": "documents_expiring",
        "expired": 1,
        "due": 1,
    }


def test_employee_sees_only_own_open_requests() -> None:
    """Employees only count their own submitted/approved requests."""
    with _session() as session:
        _, bob = _seed(session)
        mine = _badges(session, {"employee"}, own=bob.id)
        unlinked = _badges(session, {"employee"})
    assert mine == {"/ess": {"count": 1, "tone": "info", "kind": "ess_open"}}
    assert unlinked == {}


def test_hidden_screens_never_get_badges() -> None:
    """Screens denied to the user are skipped even for admins."""
    with _session() as session:
        _seed(session)
        badges = _badges(session, {"admin"}, hidden={"/ess", "/employees"})
    assert set(badges) == {"/allocation"}


def test_finance_gets_ticket_badge_but_not_documents() -> None:
    """Finance approves tickets but does not manage employee documents."""
    with _session() as session:
        _seed(session)
        badges = _badges(session, {"finance"})
    assert set(badges) == {"/allocation"}


def test_zero_counts_are_omitted_and_warning_without_expired() -> None:
    """Empty data yields no badges; due-only expiry is a warning."""
    with _session() as session:
        assert _badges(session, {"admin"}) == {}
        _employee(session, "E9", visa_expiry=TODAY + timedelta(days=30))
        session.commit()
        badges = _badges(session, {"admin"})
    assert badges == {
        "/employees": {
            "count": 1,
            "tone": "warning",
            "kind": "documents_expiring",
            "expired": 0,
            "due": 1,
        }
    }
