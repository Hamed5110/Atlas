"""Travel Summary + Ticket Cost report collectors."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from airfare_management.application.reporting import (
    _allocation_ticket_fare,
    _payment_option_label,
    _ticket_cost_pay_breakdown,
    collect_report_rows,
)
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


def _ticket(**kwargs) -> TicketRow:
    defaults = dict(
        employee_id=uuid4(),
        travel_date=date.today(),
        origin_code="BAH",
        destination_code="DXB",
        ticket_cost=Decimal("250.000"),
        entitlement=Decimal("200.000"),
        company_paid=Decimal("200.000"),
        company_payout=Decimal("200.000"),
        excess_cost=Decimal("50.000"),
        employee_payable=Decimal("50.000"),
        excess_handling="SELF_PAID",
        status="paid",
    )
    defaults.update(kwargs)
    return TicketRow(**defaults)


def test_payment_option_labels() -> None:
    assert _payment_option_label("SELF_PAID") == "Self paid"
    assert _payment_option_label("CONVERT_TO_LOAN") == "Make loan"
    assert _payment_option_label("COMPANY_PAID") == "Fully company paid"
    assert _payment_option_label("ENTITLEMENT_AMOUNT") == "Entitlement amount"
    assert _payment_option_label("SELF_PAID_FULL") == "Self paid (full ticket)"


def test_ticket_cost_breakdown_self_paid() -> None:
    pay = _ticket_cost_pay_breakdown(_ticket(excess_handling="SELF_PAID"))
    assert pay["from_entitlement"] == Decimal("200.000")
    assert pay["company_absorbs"] == Decimal("0.000")
    assert pay["company_pays"] == Decimal("0.000")
    assert pay["loan_amount"] == Decimal("0.000")
    assert pay["employee_cash"] == Decimal("50.000")
    assert pay["excess"] == Decimal("0.000")


def test_ticket_cost_breakdown_loan() -> None:
    pay = _ticket_cost_pay_breakdown(
        _ticket(
            excess_handling="CONVERT_TO_LOAN",
            employee_payable=Decimal("50.000"),
            company_payout=Decimal("0"),
        )
    )
    assert pay["payment_option"] == "Make loan"
    assert pay["from_entitlement"] == Decimal("200.000")
    assert pay["company_absorbs"] == Decimal("0.000")
    assert pay["company_pays"] == Decimal("0.000")
    assert pay["net_amount"] == Decimal("200.000")  # deduction + company
    assert pay["loan_amount"] == Decimal("50.000")
    assert pay["employee_cash"] == Decimal("0.000")
    assert pay["excess"] == Decimal("50.000")  # Settlement Loan KPI


def test_ticket_cost_breakdown_company_paid() -> None:
    # Drawn=0 (pot kept); excess_cost marker reconstructs available = 250 − 50.
    pay = _ticket_cost_pay_breakdown(
        _ticket(
            excess_handling="COMPANY_PAID",
            entitlement=Decimal("0"),
            company_paid=Decimal("250.000"),
            company_payout=Decimal("250.000"),
            employee_payable=Decimal("0"),
            excess_cost=Decimal("50.000"),
        )
    )
    assert pay["company_pays"] == Decimal("250.000")
    assert pay["net_amount"] == Decimal("250.000")
    assert pay["from_entitlement"] == Decimal("0.000")
    assert pay["excess"] == Decimal("0.000")
    assert pay["available_fund"] == Decimal("200.000")
    assert pay["company_absorbs"] == Decimal("50.000")
    assert pay["loan_amount"] == Decimal("0.000")
    assert pay["employee_cash"] == Decimal("0.000")


def test_ticket_cost_breakdown_entitlement_amount_recovers_allocation_fare() -> None:
    # Historical issue capped ticket_cost to entitlement; Allocation fare was 150.
    pay = _ticket_cost_pay_breakdown(
        _ticket(
            ticket_cost=Decimal("42.290"),
            entitlement=Decimal("42.290"),
            excess_handling="ENTITLEMENT_AMOUNT",
            company_paid=Decimal("42.290"),
            company_payout=Decimal("42.290"),
            employee_payable=Decimal("0"),
            excess_cost=Decimal("107.710"),
        )
    )
    assert pay["ticket_amount"] == Decimal("150.000")  # matches Allocation fare
    assert pay["available_fund"] == Decimal("42.290")
    # Company pays = top-up; Net = deduction + company = fare
    assert pay["company_pays"] == Decimal("107.710")
    assert pay["from_entitlement"] == Decimal("42.290")
    assert pay["net_amount"] == Decimal("150.000")
    assert pay["loan_amount"] == Decimal("0.000")
    assert pay["employee_cash"] == Decimal("0.000")
    assert pay["excess"] == Decimal("0.000")


def test_ticket_cost_entitlement_amount_keeps_full_stored_fare() -> None:
    # After issue fix: ticket_cost already stores Allocation fare.
    pay = _ticket_cost_pay_breakdown(
        _ticket(
            ticket_cost=Decimal("150.000"),
            entitlement=Decimal("42.290"),
            excess_handling="ENTITLEMENT_AMOUNT",
            company_paid=Decimal("42.290"),
            company_payout=Decimal("42.290"),
            employee_payable=Decimal("0"),
            excess_cost=Decimal("107.710"),
        )
    )
    assert pay["ticket_amount"] == Decimal("150.000")
    assert pay["company_pays"] == Decimal("107.710")
    assert pay["net_amount"] == Decimal("150.000")
    assert pay["employee_cash"] == Decimal("0.000")


def test_allocation_ticket_fare_recovers_capped_entitlement_amount() -> None:
    capped = _ticket(
        ticket_cost=Decimal("67.290"),
        entitlement=Decimal("67.290"),
        excess_handling="ENTITLEMENT_AMOUNT",
        excess_cost=Decimal("432.710"),
        company_payout=Decimal("67.290"),
    )
    assert _allocation_ticket_fare(capped) == Decimal("500.000")
    full = _ticket(
        ticket_cost=Decimal("500.000"),
        entitlement=Decimal("67.290"),
        excess_handling="ENTITLEMENT_AMOUNT",
        excess_cost=Decimal("432.710"),
        company_payout=Decimal("67.290"),
    )
    assert _allocation_ticket_fare(full) == Decimal("500.000")


def test_ticket_cost_make_loan_excess_zero_loan_is_gap() -> None:
    """Make loan: Loan KPI = fare − pot; employee cash 0; company 0."""
    pay = _ticket_cost_pay_breakdown(
        _ticket(
            ticket_cost=Decimal("200.000"),
            entitlement=Decimal("67.290"),
            excess_handling="CONVERT_TO_LOAN",
            company_payout=Decimal("0"),
            employee_payable=Decimal("0"),
            excess_cost=Decimal("132.710"),
        )
    )
    assert pay["excess"] == Decimal("132.710")  # Settlement Loan
    assert pay["company_pays"] == Decimal("0.000")
    assert pay["from_entitlement"] == Decimal("67.290")
    assert pay["net_amount"] == Decimal("67.290")
    assert pay["loan_amount"] == Decimal("132.710")
    assert pay["employee_cash"] == Decimal("0.000")


def test_ticket_cost_breakdown_full_self_paid() -> None:
    pay = _ticket_cost_pay_breakdown(
        _ticket(
            excess_handling="SELF_PAID_FULL",
            entitlement=Decimal("0"),
            company_paid=Decimal("0"),
            company_payout=Decimal("0"),
            employee_payable=Decimal("250.000"),
            excess_cost=Decimal("50.000"),
        )
    )
    assert pay["from_entitlement"] == Decimal("0.000")
    assert pay["company_pays"] == Decimal("0.000")
    assert pay["employee_cash"] == Decimal("250.000")
    assert pay["loan_amount"] == Decimal("0.000")
    assert pay["available_fund"] == Decimal("200.000")
    # Settlement excess is 0 — employee paid the fare; pot was not drawn.
    assert pay["excess"] == Decimal("0.000")


def test_travel_summary_and_ticket_cost_columns() -> None:
    today = date.today()
    with _session() as session:
        now = datetime(2026, 1, 1, tzinfo=UTC)
        emp = EmployeeRow(
            id=uuid4(),
            code="E99",
            full_name="Travel Cost Emp",
            company_id=COMPANY,
            join_date=date(2020, 1, 1),
            department="Ops",
            sub_section="Bay 2",
            created_at=now,
            updated_at=now,
        )
        session.add(emp)
        session.flush()
        ticket = TicketRow(
            employee_id=emp.id,
            travel_date=today - timedelta(days=3),
            origin_code="BAH",
            destination_code="DXB",
            ticket_cost=Decimal("250.000"),
            entitlement=Decimal("200.000"),
            company_paid=Decimal("200.000"),
            company_payout=Decimal("200.000"),
            excess_cost=Decimal("50.000"),
            employee_payable=Decimal("50.000"),
            excess_handling="SELF_PAID",
            status="paid",
            notes="Trip type: Round trip (going and return)",
            leave_start_date=today - timedelta(days=3),
            leave_end_date=today + timedelta(days=2),
        )
        session.add(ticket)
        session.flush()
        session.add(
            LeaveReturnRow(
                ticket_id=ticket.id,
                employee_id=emp.id,
                actual_return_date=today,
            )
        )
        # One-way final → Cancellation; return later → Return booked later; return leg → Return back ticket.
        cancel = TicketRow(
            employee_id=emp.id,
            travel_date=today - timedelta(days=1),
            origin_code="BAH",
            destination_code="DEL",
            ticket_cost=Decimal("100.000"),
            entitlement=Decimal("100.000"),
            company_paid=Decimal("100.000"),
            company_payout=Decimal("100.000"),
            excess_cost=Decimal("0.000"),
            employee_payable=Decimal("0.000"),
            excess_handling="SELF_PAID",
            status="paid",
            notes="Trip: One way only — cancellation (final / no return)\nTrip type: One way only — final / no return",
        )
        later = TicketRow(
            employee_id=emp.id,
            travel_date=today,
            origin_code="BAH",
            destination_code="BOM",
            ticket_cost=Decimal("90.000"),
            entitlement=Decimal("90.000"),
            company_paid=Decimal("90.000"),
            company_payout=Decimal("90.000"),
            excess_cost=Decimal("0.000"),
            employee_payable=Decimal("0.000"),
            excess_handling="SELF_PAID",
            status="submitted",
            notes="Trip: One way — return booked later\nTrip type: One way — return booked later",
        )
        # Pending + upcoming cancellation (New Ticket desk).
        pending_cancel = TicketRow(
            employee_id=emp.id,
            travel_date=today + timedelta(days=2),
            origin_code="BAH",
            destination_code="DEL",
            ticket_cost=Decimal("95.000"),
            entitlement=Decimal("95.000"),
            company_paid=Decimal("95.000"),
            company_payout=Decimal("95.000"),
            excess_cost=Decimal("0.000"),
            employee_payable=Decimal("0.000"),
            excess_handling="SELF_PAID",
            status="submitted",
            notes="Trip: One way only — cancellation (final / no return)\nTrip type: One way only — final / no return",
        )
        return_back = TicketRow(
            employee_id=emp.id,
            travel_date=today + timedelta(days=1),
            origin_code="BOM",
            destination_code="BAH",
            ticket_cost=Decimal("88.000"),
            entitlement=Decimal("88.000"),
            company_paid=Decimal("88.000"),
            company_payout=Decimal("88.000"),
            excess_cost=Decimal("0.000"),
            employee_payable=Decimal("0.000"),
            excess_handling="SELF_PAID",
            status="submitted",
            notes="Trip: One way — return back ticket\nTrip type: One way — return back ticket",
        )
        session.add_all([cancel, later, pending_cancel, return_back])
        session.commit()

        travel_cols, travel_rows = collect_report_rows(session, "travel-summary")
        cost_cols, cost_rows = collect_report_rows(session, "ticket-cost")

    assert travel_cols == [
        "Sub Section",
        "Emp Code",
        "Employee Name",
        "Trip type",
        "Travel date",
        "Leave end date",
        "Duration",
        "Leave status",
        "Application status",
    ]
    # New Ticket: submitted / approved / rejected with travel_date >= today.
    assert len(travel_rows) == 3
    purposes = {row[5] for row in travel_rows}
    assert purposes == {"Cancellation", "Return booked later", "Return back ticket"}
    for row in travel_rows:
        assert row[3] == "One way"
        assert row[8] in {"submitted", "approved", "rejected"}
    assert cost_cols == [
        "Emp Code",
        "Employee Name",
        "Ticket amount",
        "Total available fund",
        "Payment option",
        "Loan amount",
        "Employee pays (cash)",
        "Company pays",
        "Airfare balance deduction",
        "Net amount",
    ]
    assert len(cost_rows) == 5
    row = next(r for r in cost_rows if r[2] == Decimal("250.000"))
    assert row[0] == "E99"
    assert row[3] == Decimal("200.000")
    assert row[4] == "Self paid"
    assert row[5] == Decimal("0.000")  # loan
    assert row[6] == Decimal("50.000")  # employee cash
    assert row[7] == Decimal("0.000")  # Company pays (Self paid → 0)
    assert row[8] == Decimal("200.000")  # Airfare balance deduction
    assert row[9] == Decimal("200.000")  # Net = deduction + company
    assert str(row[6]) == "50.000"


def test_travel_summary_filters_by_leave_status() -> None:
    """New Ticket leave_statuses multi-filter matches Leave status column."""
    today = date.today()
    with _session() as session:
        now = datetime(2026, 1, 1, tzinfo=UTC)
        emp = EmployeeRow(
            id=uuid4(),
            code="E77",
            full_name="Pending Leave Filter",
            company_id=COMPANY,
            join_date=date(2020, 1, 1),
            department="Ops",
            sub_section="Bay 7",
            created_at=now,
            updated_at=now,
        )
        session.add(emp)
        session.flush()
        upcoming = TicketRow(
            employee_id=emp.id,
            travel_date=today + timedelta(days=3),
            origin_code="BAH",
            destination_code="DXB",
            ticket_cost=Decimal("100.000"),
            entitlement=Decimal("100.000"),
            company_paid=Decimal("100.000"),
            company_payout=Decimal("100.000"),
            excess_cost=Decimal("0.000"),
            employee_payable=Decimal("0.000"),
            excess_handling="SELF_PAID",
            status="submitted",
            leave_start_date=today + timedelta(days=5),
            leave_end_date=today + timedelta(days=15),
        )
        on_leave = TicketRow(
            employee_id=emp.id,
            travel_date=today,
            origin_code="BAH",
            destination_code="BOM",
            ticket_cost=Decimal("90.000"),
            entitlement=Decimal("90.000"),
            company_paid=Decimal("90.000"),
            company_payout=Decimal("90.000"),
            excess_cost=Decimal("0.000"),
            employee_payable=Decimal("0.000"),
            excess_handling="SELF_PAID",
            status="approved",
            leave_start_date=today - timedelta(days=2),
            leave_end_date=today + timedelta(days=5),
        )
        session.add_all([upcoming, on_leave])
        session.commit()

        cols, only_upcoming = collect_report_rows(
            session, "travel-summary", leave_statuses=["upcoming"]
        )
        ls = cols.index("Leave status")
        assert len(only_upcoming) == 1
        assert only_upcoming[0][ls] == "Upcoming"

        _cols, only_on = collect_report_rows(
            session, "travel-summary", leave_statuses=["on_leave"]
        )
        assert len(only_on) == 1
        assert only_on[0][ls] == "On leave"


def test_ticket_cost_net_amount_company_paid_includes_full_ticket() -> None:
    pay = _ticket_cost_pay_breakdown(
        _ticket(
            excess_handling="COMPANY_PAID",
            entitlement=Decimal("0"),
            company_paid=Decimal("250.000"),
            company_payout=Decimal("250.000"),
            employee_payable=Decimal("0"),
            excess_cost=Decimal("50.000"),
        )
    )
    assert pay["from_entitlement"] == Decimal("0.000")
    assert pay["company_pays"] == Decimal("250.000")
    assert pay["net_amount"] == Decimal("250.000")
    assert pay["loan_amount"] == Decimal("0.000")
    assert pay["employee_cash"] == Decimal("0.000")


def test_ticket_cost_net_amount_matches_settlement_company_pays() -> None:
    """Net amount = Airfare balance deduction + Company pays.

    Ticket 300 / available fund 67.290:
      self paid (full ticket) → company 0, net 0
      make loan               → company 0, net 67.290 (drawn)
      entitlement amount      → company 232.710, net 300
      fully company paid      → company 300, net 300
      self paid               → company 0, net 67.290
    """
    fund = Decimal("67.290")
    fare = Decimal("300.000")
    excess = fare - fund
    top_up = excess

    full = _ticket_cost_pay_breakdown(
        _ticket(
            ticket_cost=fare,
            entitlement=Decimal("0"),
            excess_handling="SELF_PAID_FULL",
            company_payout=Decimal("0"),
            employee_payable=fare,
            excess_cost=excess,
        )
    )
    assert full["ticket_amount"] == fare
    assert full["available_fund"] == fund
    assert full["company_pays"] == Decimal("0.000")
    assert full["net_amount"] == Decimal("0.000")
    assert full["employee_cash"] == fare

    loan = _ticket_cost_pay_breakdown(
        _ticket(
            ticket_cost=fare,
            entitlement=fund,
            excess_handling="CONVERT_TO_LOAN",
            company_payout=Decimal("0"),
            employee_payable=Decimal("0"),
            excess_cost=excess,
            tenure_months=6,
        )
    )
    assert loan["company_pays"] == Decimal("0.000")
    assert loan["from_entitlement"] == fund
    assert loan["net_amount"] == fund
    assert loan["excess"] == excess  # Settlement Loan
    assert loan["loan_amount"] == excess
    assert loan["employee_cash"] == Decimal("0.000")

    entitlement = _ticket_cost_pay_breakdown(
        _ticket(
            ticket_cost=fare,
            entitlement=fund,
            excess_handling="ENTITLEMENT_AMOUNT",
            company_payout=fund,
            employee_payable=Decimal("0"),
            excess_cost=excess,
        )
    )
    assert entitlement["company_pays"] == top_up
    assert entitlement["from_entitlement"] == fund
    assert entitlement["net_amount"] == fare
    assert entitlement["employee_cash"] == Decimal("0.000")

    company = _ticket_cost_pay_breakdown(
        _ticket(
            ticket_cost=fare,
            entitlement=fund,
            excess_handling="COMPANY_PAID",
            company_payout=fare,
            employee_payable=Decimal("0"),
            excess_cost=excess,
        )
    )
    assert company["company_pays"] == fare
    assert company["net_amount"] == fare
    assert company["employee_cash"] == Decimal("0.000")

    self_paid = _ticket_cost_pay_breakdown(
        _ticket(
            ticket_cost=fare,
            entitlement=fund,
            excess_handling="SELF_PAID",
            company_payout=Decimal("0"),
            employee_payable=excess,
            excess_cost=Decimal("0"),
        )
    )
    assert self_paid["company_pays"] == Decimal("0.000")
    assert self_paid["from_entitlement"] == fund
    assert self_paid["net_amount"] == fund
    assert self_paid["employee_cash"] == excess
    assert self_paid["excess"] == Decimal("0.000")
