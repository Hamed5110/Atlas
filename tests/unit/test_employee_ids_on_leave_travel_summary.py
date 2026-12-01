"""Attendance on-leave must follow Travel Summary open leave cases."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from airfare_management.application.leave_tracker import employee_ids_on_leave
from airfare_management.infrastructure.database import Base, EmployeeRow
from airfare_management.infrastructure.schema import LeaveReturnRow, TicketRow

COMPANY = "0002"
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine)


def _emp(session: Session, *, code: str) -> EmployeeRow:
    row = EmployeeRow(
        id=uuid4(),
        code=code,
        full_name=f"Emp {code}",
        company_id=COMPANY,
        join_date=date(2020, 1, 1),
        active=True,
        created_at=NOW,
        updated_at=NOW,
    )
    session.add(row)
    session.flush()
    return row


def _paid_ticket(
    session: Session,
    *,
    employee_id,
    travel: date,
    leave_start: date | None,
    leave_end: date | None,
) -> TicketRow:
    ticket = TicketRow(
        employee_id=employee_id,
        travel_date=travel,
        origin_code="BAH",
        destination_code="DXB",
        ticket_cost=Decimal("100"),
        entitlement=Decimal("100"),
        company_paid=Decimal("100"),
        status="paid",
        leave_start_date=leave_start,
        leave_end_date=leave_end,
    )
    session.add(ticket)
    session.flush()
    return ticket


def test_on_leave_includes_overdue_until_mark_returned() -> None:
    """Harnek-style: leave_end passed, no return → still On Leave (not Absent)."""
    with _session() as session:
        emp = _emp(session, code="0004")
        start = date(2026, 8, 28)
        end = date(2026, 11, 25)
        _paid_ticket(
            session,
            employee_id=emp.id,
            travel=start,
            leave_start=start,
            leave_end=end,
        )
        session.commit()

        assert str(emp.id) in employee_ids_on_leave(
            session, company_id=COMPANY, work_date=date(2026, 11, 20)
        )
        assert str(emp.id) in employee_ids_on_leave(
            session, company_id=COMPANY, work_date=date(2026, 11, 30)
        )
        assert str(emp.id) not in employee_ids_on_leave(
            session, company_id=COMPANY, work_date=date(2026, 8, 1)
        )


def test_on_leave_stops_on_actual_return_date() -> None:
    with _session() as session:
        emp = _emp(session, code="0005")
        start = date(2026, 8, 1)
        end = date(2026, 8, 20)
        ticket = _paid_ticket(
            session,
            employee_id=emp.id,
            travel=start,
            leave_start=start,
            leave_end=end,
        )
        session.add(
            LeaveReturnRow(
                ticket_id=ticket.id,
                employee_id=emp.id,
                actual_return_date=date(2026, 8, 25),
                outcome="returned",
                note="",
            )
        )
        session.commit()

        assert str(emp.id) in employee_ids_on_leave(
            session, company_id=COMPANY, work_date=date(2026, 8, 24)
        )
        assert str(emp.id) not in employee_ids_on_leave(
            session, company_id=COMPANY, work_date=date(2026, 8, 25)
        )


def test_cancelled_leave_not_on_leave() -> None:
    with _session() as session:
        emp = _emp(session, code="0006")
        start = date.today() - timedelta(days=5)
        end = date.today() + timedelta(days=5)
        ticket = _paid_ticket(
            session,
            employee_id=emp.id,
            travel=start,
            leave_start=start,
            leave_end=end,
        )
        session.add(
            LeaveReturnRow(
                ticket_id=ticket.id,
                employee_id=emp.id,
                actual_return_date=date.today(),
                outcome="cancelled",
                note="trip off",
            )
        )
        session.commit()
        assert str(emp.id) not in employee_ids_on_leave(
            session, company_id=COMPANY, work_date=date.today()
        )
