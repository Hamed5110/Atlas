"""Ticket Standard — full Airfare Allocation desk on one report row."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from airfare_management.application.reporting import (
    _note_field,
    _sanitize_ticket_notes,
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


def test_note_field_extracts_allocation_lines() -> None:
    notes = "Trip type: Round trip\nFare check: AMBER\nApproval authority: HR Manager"
    assert _note_field(notes, "Trip type") == "Round trip"
    assert _note_field(notes, "Approval authority") == "HR Manager"
    assert _note_field(notes, "Missing") == ""


def test_sanitize_ticket_notes_strips_whatsapp_and_ess() -> None:
    raw = (
        "Trip type: Round trip\n"
        "Manager WhatsApp: +97336000000, +97337000000\n"
        "ESS request: abc-def-uuid\n"
        "Approval authority: HR Manager"
    )
    clean = _sanitize_ticket_notes(raw)
    assert "WhatsApp" not in clean
    assert "ESS request" not in clean
    assert "Trip type: Round trip" in clean
    assert "Approval authority: HR Manager" in clean


def test_ticket_standard_columns_and_settlement_parity() -> None:
    today = date.today()
    with _session() as session:
        now = datetime(2026, 1, 1, tzinfo=UTC)
        emp = EmployeeRow(
            id=uuid4(),
            code="E77",
            full_name="Standard Report Emp",
            company_id=COMPANY,
            join_date=date(2019, 3, 1),
            department="Ops",
            emp_department="Ops West",
            sub_section="Bay 1",
            created_at=now,
            updated_at=now,
        )
        session.add(emp)
        session.flush()
        ticket = TicketRow(
            employee_id=emp.id,
            travel_date=today - timedelta(days=5),
            origin_code="BAH",
            destination_code="DXB",
            ticket_cost=Decimal("300.000"),
            entitlement=Decimal("67.290"),
            company_paid=Decimal("67.290"),
            company_payout=Decimal("67.290"),
            excess_cost=Decimal("232.710"),
            employee_payable=Decimal("232.710"),
            excess_handling="SELF_PAID",
            scenario="mid_year",
            accrued_days=Decimal("40.5000"),
            daily_rate=Decimal("1.666666"),
            airfare_rate=Decimal("150.000"),
            rate_source="employee",
            last_ticket_date=date(2025, 6, 1),
            as_of_date=today - timedelta(days=5),
            leave_start_date=today - timedelta(days=5),
            leave_end_date=today + timedelta(days=2),
            tenure_months=None,
            status="paid",
            ticket_number=77,
            notes=(
                "Trip type: Round trip\n"
                "Manager WhatsApp: +97336000000\n"
                "ESS request: deadbeef-uuid\n"
                "Approval authority: HR Manager\n"
                "Leave: 2026-01-01 → 2026-01-10"
            ),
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
        session.commit()

        cols, rows = collect_report_rows(session, "ticket-standard")

    assert "Ticket amount" in cols
    assert "Total available fund" in cols
    assert "Payment option" in cols
    assert "Net amount" in cols
    assert "Company pays" not in cols  # Net amount is the Settlement Company pays column
    assert "Trip type" in cols
    assert "Approval authority" in cols
    assert "Leave start date" in cols
    assert "Per-day rate" in cols
    assert len(rows) == 1
    row = dict(zip(cols, rows[0], strict=True))
    assert row["Emp Code"] == "E77"
    assert row["Employee Name"] == "Standard Report Emp"
    assert row["Department"] == "Ops"
    assert "Emp. Department" not in cols
    assert row["Sub Section"] == "Bay 1"
    assert row["Ticket code"] == "T000077" or str(row["Ticket code"]).startswith("T")
    assert row["Origin"] == "BAH"
    assert row["Destination"] == "DXB"
    assert row["Route"] == "BAH-DXB"
    assert row["Trip type"] == "Round trip"
    assert row["Approval authority"] == "HR Manager"
    assert row["Ticket amount"] == Decimal("300.000")
    assert row["Total available fund"] == Decimal("67.290")
    assert row["Loan"] == Decimal("0.000")
    assert row["Payment option"] == "Self paid"
    assert row["Company from entitlement"] == Decimal("67.290")
    assert row["Loan amount"] == Decimal("0.000")
    assert row["Employee pays (cash)"] == Decimal("232.710")
    # Net amount = Airfare balance deduction + Company pays
    assert row["Net amount"] == Decimal("67.290")
    assert cols.index("Net amount") > cols.index("Employee pays (cash)")
    assert "WhatsApp" not in str(row["Notes"])
    assert "ESS request" not in str(row["Notes"])
    assert "Trip type: Round trip" in str(row["Notes"])
    assert row["Returned on"] == today.isoformat()
    assert row["Rate source"] == "Employee"
    assert row["Scenario"] == "Mid Year" or "mid" in str(row["Scenario"]).lower()
