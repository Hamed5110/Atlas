"""Dashboard insights: role and hidden-screen scoping plus each aggregate."""

from __future__ import annotations

from collections.abc import Set
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from airfare_management.application.dashboard_insights import compute_insights
from airfare_management.infrastructure.database import Base, EmployeeRow
from airfare_management.infrastructure.schema import (
    EssRequestRow,
    LoanPaymentRow,
    LoanRow,
    TicketRow,
)
from airfare_management.infrastructure.time_tracking_schema import TtAttendanceDayRow

TODAY = date(2026, 10, 31)
COMPANY = str(uuid4())


def _session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine)


def _insights(session: Session, roles: Set[str], hidden: Set[str] = frozenset()) -> dict[str, Any]:
    return compute_insights(session, roles=roles, hidden=hidden, today=TODAY)


def _employee(session: Session, code: str, **fields: object) -> EmployeeRow:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    values: dict[str, object] = {
        "join_date": date(2020, 1, 1),
        "department": "Sales",
        "nationality": "Indian",
        **fields,
    }
    row = EmployeeRow(
        id=uuid4(),
        code=code,
        full_name=f"Employee {code}",
        company_id=COMPANY,
        created_at=now,
        updated_at=now,
        **values,
    )
    session.add(row)
    session.flush()
    return row


def _ticket(
    session: Session, employee: EmployeeRow, travel: date, status: str, cost: str = "100"
) -> None:
    session.add(
        TicketRow(
            employee_id=employee.id,
            travel_date=travel,
            origin_code="BAH",
            destination_code="BOM",
            ticket_cost=Decimal(cost),
            entitlement=Decimal(cost),
            company_paid=Decimal(cost),
            status=status,
        )
    )


def _attendance(session: Session, employee: EmployeeRow, day: date, status: str) -> None:
    session.add(
        TtAttendanceDayRow(
            company_id=COMPANY,
            employee_id=employee.id,
            work_date=day,
            status=status,
            late_minutes=15 if status == "Late" else 0,
            overtime_minutes=30 if status == "Present" else 0,
        )
    )


def _seed(session: Session) -> None:
    alice = _employee(
        session,
        "E1",
        passport_expiry=TODAY - timedelta(days=2),
        visa_expiry=TODAY + timedelta(days=20),
        join_date=TODAY - timedelta(days=10),
    )
    bob = _employee(session, "E2", department="Workshop", nationality="")
    _employee(session, "E3", active=False, passport_expiry=TODAY)
    _ticket(session, alice, date(2026, 3, 10), "paid", "250")
    _ticket(session, alice, date(2026, 10, 1), "approved", "100")
    _ticket(session, bob, date(2026, 10, 5), "draft", "999")
    _ticket(session, bob, date(2025, 9, 1), "paid", "500")
    _ticket(session, bob, TODAY + timedelta(days=5), "approved", "120")
    loan = LoanRow(
        employee_id=bob.id,
        principal=Decimal("600"),
        annual_rate=Decimal("0"),
        installments=6,
        monthly_installment=Decimal("100"),
        outstanding=Decimal("400"),
        first_due_date=date(2026, 8, 1),
    )
    session.add(loan)
    session.flush()
    session.add_all(
        [
            LoanPaymentRow(loan_id=loan.id, amount=Decimal("100"), paid_on=date(2026, 9, 3)),
            LoanPaymentRow(loan_id=loan.id, amount=Decimal("100"), paid_on=date(2026, 10, 3)),
        ]
    )
    session.add(
        EssRequestRow(
            employee_id=alice.id,
            request_type="airfare",
            travel_date=TODAY,
            origin_code="BAH",
            destination_code="BOM",
            status="submitted",
        )
    )
    _attendance(session, alice, TODAY - timedelta(days=1), "Present")
    _attendance(session, bob, TODAY - timedelta(days=1), "Absent")
    _attendance(session, alice, TODAY, "Late")
    _attendance(session, bob, TODAY, "Present")
    _attendance(session, bob, TODAY + timedelta(days=1), "Absent")
    session.commit()


def test_admin_gets_every_section() -> None:
    """Admins see airfare, people, attendance, loans and ESS."""
    with _session() as session:
        _seed(session)
        result = _insights(session, {"admin"})
    assert set(result) == {"as_of", "airfare", "people", "attendance", "loans", "ess"}
    assert result["as_of"] == "2026-10-31"


def test_airfare_months_exclude_drafts_and_old_tickets() -> None:
    """Spend is bucketed into twelve months ending this month; drafts never count."""
    with _session() as session:
        _seed(session)
        airfare = _insights(session, {"finance"})["airfare"]
    months = {item["month"]: item for item in airfare["monthly"]}
    assert len(airfare["monthly"]) == 12
    assert airfare["monthly"][0]["month"] == "2025-11"
    assert months["2026-03"] == {
        "month": "2026-03",
        "tickets": 1,
        "cost": "250.000",
        "company_paid": "250.000",
    }
    assert months["2026-10"]["tickets"] == 1
    assert airfare["spend_ytd"] == "350.000"
    assert "amount_balance" in airfare
    assert Decimal(airfare["amount_balance"]) >= 0
    assert airfare["top_destinations"] == [{"code": "BOM", "count": 3, "amount": "470.000"}]
    assert airfare["upcoming_count"] == 1
    assert airfare["upcoming"][0]["days"] == 5
    statuses = {item["status"]: item["count"] for item in airfare["by_status"]}
    assert statuses == {"paid": 2, "approved": 2, "draft": 1}


def test_people_counts_and_document_bands() -> None:
    """Active headcount groups blanks as Unassigned; inactive staff are not flagged."""
    with _session() as session:
        _seed(session)
        people = _insights(session, {"hr"})["people"]
    assert (people["active"], people["inactive"], people["new_joiners"]) == (2, 1, 1)
    assert {"name": "Unassigned", "count": 1} in people["by_nationality"]
    documents = people["documents"]
    assert (documents["expired"], documents["due"]) == (1, 1)
    assert [item["document"] for item in documents["items"]] == ["passport", "visa"]
    assert documents["items"][0]["days"] == -2


def test_attendance_uses_latest_day_up_to_today() -> None:
    """Future rows are ignored; the rate is attended over scheduled."""
    with _session() as session:
        _seed(session)
        attendance = _insights(session, {"admin"})["attendance"]
    assert [day["date"] for day in attendance["days"]] == ["2026-10-30", "2026-10-31"]
    assert attendance["latest"]["rate"] == 100.0
    assert attendance["late_minutes_7d"] == 15
    assert attendance["overtime_minutes_7d"] == 60


def test_missing_punch_counts_as_attended() -> None:
    """Staff who punched in but not out yet count as attended; absences do not."""
    with _session() as session:
        for code, status in (("E1", "Present"), ("E2", "Missing Punch"), ("E3", "Absent")):
            _attendance(session, _employee(session, code), TODAY, status)
        _attendance(session, _employee(session, "E4"), TODAY, "Weekly Off")
        session.commit()
        latest = _insights(session, {"admin"})["attendance"]["latest"]
    assert latest["rate"] == 66.7
    assert (latest["missing_punch"], latest["absent"]) == (1, 1)


def test_loans_recovery_by_month() -> None:
    """Open loans report principal, outstanding and recovered amounts."""
    with _session() as session:
        _seed(session)
        loans = _insights(session, {"finance"})["loans"]
    assert (loans["open"], loans["outstanding"], loans["recovered"]) == (1, "400.000", "200.000")
    assert loans["open_loans"][0]["outstanding"] == "400.000"
    assert loans["open_loans"][0]["employee_code"] == "E2"
    assert [item["amount"] for item in loans["monthly_recovery"][-2:]] == ["100.000", "100.000"]


def test_roles_and_hidden_screens_scope_sections() -> None:
    """Finance gets money sections only; employees get nothing; hidden screens drop out."""
    with _session() as session:
        _seed(session)
        finance = _insights(session, {"finance"})
        employee = _insights(session, {"employee"})
        hidden = _insights(session, {"admin"}, hidden={"/loans", "/time-tracking"})
    assert set(finance) == {"as_of", "airfare", "loans"}
    assert set(employee) == {"as_of"}
    assert set(hidden) == {"as_of", "airfare", "people", "ess"}


def test_empty_database_returns_zeroes_without_attendance() -> None:
    """No data still renders: zero totals and no attendance section."""
    with _session() as session:
        result = _insights(session, {"admin"})
    assert "attendance" not in result
    assert result["airfare"]["spend_ytd"] == "0.000"
    assert result["airfare"]["amount_balance"] == "0.000"
    assert result["people"]["by_department"] == []
    assert result["ess"] == {"by_status": [], "total": 0}
