"""Ticket register is leave-focused: dates + days remaining, no fare amounts."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from airfare_management.application.reporting import collect_report_rows
from airfare_management.infrastructure.database import Base, EmployeeRow
from airfare_management.infrastructure.schema import LeaveReturnRow, TicketRow

COMPANY = str(uuid4())


def _session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine)


def test_ticket_register_columns_are_leave_focused_without_amounts() -> None:
    today = date.today()
    with _session() as session:
        now = datetime(2026, 1, 1, tzinfo=UTC)
        emp = EmployeeRow(
            id=uuid4(),
            code="E1",
            full_name="Leave Traveler",
            company_id=COMPANY,
            join_date=date(2020, 1, 1),
            department="Ops",
            sub_section="Bay 1",
            created_at=now,
            updated_at=now,
        )
        session.add(emp)
        session.flush()
        # Leave status ON only after Mark paid.
        on_leave_paid = TicketRow(
            employee_id=emp.id,
            travel_date=today - timedelta(days=2),
            origin_code="BAH",
            destination_code="DXB",
            ticket_cost=Decimal("100"),
            entitlement=Decimal("100"),
            company_paid=Decimal("100"),
            status="paid",
            leave_start_date=today - timedelta(days=2),
            leave_end_date=today + timedelta(days=3),
        )
        waiting_payment = TicketRow(
            employee_id=emp.id,
            travel_date=today - timedelta(days=1),
            origin_code="BAH",
            destination_code="CAI",
            ticket_cost=Decimal("90"),
            entitlement=Decimal("90"),
            company_paid=Decimal("90"),
            status="approved",
            leave_start_date=today - timedelta(days=1),
            leave_end_date=today + timedelta(days=5),
        )
        returned_ticket = TicketRow(
            employee_id=emp.id,
            travel_date=today - timedelta(days=20),
            origin_code="BAH",
            destination_code="BOM",
            ticket_cost=Decimal("200"),
            entitlement=Decimal("180"),
            company_paid=Decimal("200"),
            status="paid",
            leave_start_date=today - timedelta(days=20),
            leave_end_date=today - timedelta(days=10),
        )
        session.add_all([on_leave_paid, waiting_payment, returned_ticket])
        session.flush()
        session.add(
            LeaveReturnRow(
                ticket_id=returned_ticket.id,
                employee_id=emp.id,
                actual_return_date=today - timedelta(days=9),
            )
        )
        session.commit()

        columns, rows = collect_report_rows(session, "ticket-register")

    assert "Ticket cost" not in columns
    assert "Company paid" not in columns
    assert "Entitlement" not in columns
    assert "Excess" not in columns
    assert "Leave start date" not in columns
    assert "Department" not in columns
    assert "Emp. Department" not in columns
    assert columns == [
        "Sub Section",
        "Emp Code",
        "Employee Name",
        "Trip type",
        "Travel date",
        "Leave end date",
        "Duration",
        "Leave status",
        "Return / cancel on",
        "Application status",
    ]
    assert "Route" not in columns
    assert "One-way status" not in columns
    assert "Days remaining (back)" not in columns
    assert "Status" not in columns

    by_end = {row[columns.index("Leave end date")]: row for row in rows}
    returned = by_end[(today - timedelta(days=10)).isoformat()]
    assert returned[columns.index("Leave status")] == "Returned"
    # travel−20 → leave end−10 inclusive
    assert returned[columns.index("Duration")] == 11
    assert returned[columns.index("Return / cancel on")]
    assert returned[columns.index("Emp Code")] == "E1"

    paid_open = by_end[(today + timedelta(days=3)).isoformat()]
    assert paid_open[columns.index("Leave status")] == "On leave"
    # travel−2 → leave end+3 inclusive
    assert paid_open[columns.index("Duration")] == 6

    not_paid = by_end[(today + timedelta(days=5)).isoformat()]
    assert not_paid[columns.index("Leave status")] == ""
    # travel−1 → leave end+5 inclusive
    assert not_paid[columns.index("Duration")] == 7
    assert not_paid[columns.index("Return / cancel on")] == ""


def test_ticket_register_one_way_purpose_in_leave_end() -> None:
    """One-way purpose reason fills Leave end date (no return date on FINAL)."""
    today = date.today()
    with _session() as session:
        now = datetime(2026, 1, 1, tzinfo=UTC)
        emp = EmployeeRow(
            id=uuid4(),
            code="E2",
            full_name="One Way Traveler",
            company_id=COMPANY,
            join_date=date(2020, 1, 1),
            department="Ops",
            sub_section="Bay 2",
            created_at=now,
            updated_at=now,
        )
        session.add(emp)
        session.flush()
        final_ticket = TicketRow(
            employee_id=emp.id,
            travel_date=today,
            origin_code="BAH",
            destination_code="DXB",
            ticket_cost=Decimal("100"),
            entitlement=Decimal("100"),
            company_paid=Decimal("100"),
            status="paid",
            notes="Trip: One way only — cancellation (final / no return)\nTrip type: One way only — final / no return",
            leave_start_date=None,
            leave_end_date=None,
        )
        later_ticket = TicketRow(
            employee_id=emp.id,
            travel_date=today,
            origin_code="BAH",
            destination_code="BOM",
            ticket_cost=Decimal("120"),
            entitlement=Decimal("120"),
            company_paid=Decimal("120"),
            status="paid",
            notes="Trip: One way — return booked later\nTrip type: One way — return booked later",
            leave_start_date=today,
            leave_end_date=today + timedelta(days=7),
        )
        session.add_all([final_ticket, later_ticket])
        session.commit()
        columns, rows = collect_report_rows(session, "ticket-register")

    leave_end_i = columns.index("Leave end date")
    trip_i = columns.index("Trip type")
    by_leave_end = {row[leave_end_i]: row for row in rows}
    final_row = by_leave_end["Cancellation"]
    assert final_row[trip_i] == "One way"
    assert "Emp. Department" not in columns
    assert columns.index("Trip type") == 3
    assert columns[-1] == "Application status"
    later_row = by_leave_end["Return booked later"]
    assert later_row[trip_i] == "One way"


def test_ticket_register_filters_by_one_way_purpose() -> None:
    """one_way_purposes keeps Cancellation / Return booked later Leave end labels."""
    today = date.today()
    with _session() as session:
        now = datetime(2026, 1, 1, tzinfo=UTC)
        emp = EmployeeRow(
            id=uuid4(),
            code="E3",
            full_name="Purpose Filter",
            company_id=COMPANY,
            join_date=date(2020, 1, 1),
            department="Ops",
            sub_section="Bay 3",
            created_at=now,
            updated_at=now,
        )
        session.add(emp)
        session.flush()
        session.add_all(
            [
                TicketRow(
                    employee_id=emp.id,
                    travel_date=today,
                    origin_code="BAH",
                    destination_code="DXB",
                    ticket_cost=Decimal("100"),
                    entitlement=Decimal("100"),
                    company_paid=Decimal("100"),
                    status="paid",
                    notes="Trip: One way only — cancellation (final / no return)\nTrip type: One way only — final / no return",
                ),
                TicketRow(
                    employee_id=emp.id,
                    travel_date=today,
                    origin_code="BAH",
                    destination_code="BOM",
                    ticket_cost=Decimal("90"),
                    entitlement=Decimal("90"),
                    company_paid=Decimal("90"),
                    status="paid",
                    notes="Trip: One way — return booked later\nTrip type: One way — return booked later",
                ),
                TicketRow(
                    employee_id=emp.id,
                    travel_date=today,
                    origin_code="BAH",
                    destination_code="CAI",
                    ticket_cost=Decimal("80"),
                    entitlement=Decimal("80"),
                    company_paid=Decimal("80"),
                    status="paid",
                    notes="Trip type: Round trip",
                    leave_start_date=today,
                    leave_end_date=today + timedelta(days=5),
                ),
            ]
        )
        session.commit()
        cols, cancel_only = collect_report_rows(
            session, "ticket-register", one_way_purposes=["cancellation"]
        )
        leave_end_i = cols.index("Leave end date")
        assert len(cancel_only) == 1
        assert cancel_only[0][leave_end_i] == "Cancellation"
        _cols, later_only = collect_report_rows(
            session, "ticket-register", one_way_purposes=["return_booked_later"]
        )
        assert len(later_only) == 1
        assert later_only[0][leave_end_i] == "Return booked later"
        _cols, both = collect_report_rows(
            session,
            "ticket-register",
            one_way_purposes=["cancellation", "return_booked_later"],
        )
        assert len(both) == 2


def test_ticket_leave_remaining_helper() -> None:
    from types import SimpleNamespace

    from airfare_management.application.reporting import _ticket_leave_remaining

    start = date(2026, 11, 20)
    end = date(2026, 11, 25)
    status, days = _ticket_leave_remaining(start, end, None, date(2026, 11, 22))
    assert status == "on_leave"
    assert days == 4  # due back Nov 26
    back = SimpleNamespace(actual_return_date=date(2026, 11, 26))
    status, days = _ticket_leave_remaining(start, end, back, date(2026, 11, 22))  # type: ignore[arg-type]
    assert (status, days) == ("returned", 0)


def test_ticket_register_filters_by_leave_status() -> None:
    """leave_statuses multi-filter keeps only matching Dashboard leave statuses."""
    today = date.today()
    with _session() as session:
        now = datetime(2026, 1, 1, tzinfo=UTC)
        emp = EmployeeRow(
            id=uuid4(),
            code="E2",
            full_name="Filter Traveler",
            company_id=COMPANY,
            join_date=date(2020, 1, 1),
            department="Ops",
            created_at=now,
            updated_at=now,
        )
        session.add(emp)
        session.flush()
        open_leave = TicketRow(
            employee_id=emp.id,
            travel_date=today - timedelta(days=2),
            origin_code="BAH",
            destination_code="DXB",
            ticket_cost=Decimal("100.000"),
            entitlement=Decimal("100.000"),
            company_paid=Decimal("100.000"),
            company_payout=Decimal("100.000"),
            excess_cost=Decimal("0.000"),
            employee_payable=Decimal("0.000"),
            excess_handling="SELF_PAID",
            status="paid",
            leave_start_date=today - timedelta(days=2),
            leave_end_date=today + timedelta(days=5),
        )
        returned = TicketRow(
            employee_id=emp.id,
            travel_date=today - timedelta(days=10),
            origin_code="BAH",
            destination_code="BOM",
            ticket_cost=Decimal("100.000"),
            entitlement=Decimal("100.000"),
            company_paid=Decimal("100.000"),
            company_payout=Decimal("100.000"),
            excess_cost=Decimal("0.000"),
            employee_payable=Decimal("0.000"),
            excess_handling="SELF_PAID",
            status="paid",
            leave_start_date=today - timedelta(days=10),
            leave_end_date=today - timedelta(days=3),
        )
        session.add_all([open_leave, returned])
        session.flush()
        session.add(
            LeaveReturnRow(
                ticket_id=returned.id,
                employee_id=emp.id,
                actual_return_date=today - timedelta(days=2),
            )
        )
        session.commit()

        cols, only_leave = collect_report_rows(
            session, "ticket-register", leave_statuses=["on_leave"]
        )
        ls = cols.index("Leave status")
        assert len(only_leave) == 1
        assert only_leave[0][ls] == "On leave"

        _cols, only_back = collect_report_rows(
            session, "ticket-register", leave_statuses=["Returned"]
        )
        assert len(only_back) == 1
        assert only_back[0][ls] == "Returned"

        _cols, both = collect_report_rows(
            session, "ticket-register", leave_statuses=["on_leave", "returned"]
        )
        assert len(both) == 2
