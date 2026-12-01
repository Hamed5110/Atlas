"""Command-palette search: matching rules per record type and role/screen scoping."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from airfare_management.application.global_search import global_search
from airfare_management.infrastructure.database import Base, EmployeeRow
from airfare_management.infrastructure.schema import EssRequestRow, LoanRow, TicketRow

ADMIN = frozenset({"admin"})


def _session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = Session(engine)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    company = str(uuid4())
    people = []
    for code, name, cpr in (("E1023", "Ahmed Khan", "880101234"), ("E2001", "Sara Ali", "")):
        row = EmployeeRow(
            id=uuid4(),
            code=code,
            full_name=name,
            company_id=company,
            join_date=date(2020, 1, 1),
            cpr_no=cpr,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        people.append(row)
    session.flush()
    ahmed, sara = people
    session.add_all(
        [
            TicketRow(
                employee_id=ahmed.id,
                travel_date=date(2026, 5, 1),
                origin_code="BAH",
                destination_code="DXB",
                ticket_cost=Decimal("120"),
                entitlement=Decimal("100"),
                company_paid=Decimal("100"),
                status="approved",
                ticket_number=123,
            ),
            TicketRow(
                employee_id=sara.id,
                travel_date=date(2026, 6, 1),
                origin_code="BAH",
                destination_code="BOM",
                ticket_cost=Decimal("200"),
                entitlement=Decimal("200"),
                company_paid=Decimal("200"),
                status="draft",
                ticket_number=124,
            ),
            LoanRow(
                employee_id=sara.id,
                principal=Decimal("50"),
                annual_rate=Decimal("0"),
                installments=5,
                monthly_installment=Decimal("10"),
                outstanding=Decimal("40"),
                loan_number=7,
                first_due_date=date(2026, 7, 1),
            ),
            EssRequestRow(
                employee_id=ahmed.id,
                request_type="leave_ticket",
                travel_date=date(2026, 8, 1),
                origin_code="BAH",
                destination_code="DEL",
            ),
        ]
    )
    session.flush()
    return session


def test_short_query_returns_nothing() -> None:
    """One character is too broad to search."""
    assert global_search(_session(), " a ", roles=ADMIN, hidden=frozenset()) == {"query": "a"}


def test_name_matches_every_group_for_admin() -> None:
    """An employee name finds the employee and their tickets, loans and requests."""
    result = global_search(_session(), "ahmed", roles=ADMIN, hidden=frozenset())
    assert [e["code"] for e in result["employees"]] == ["E1023"]
    assert [t["code"] for t in result["tickets"]] == ["T-000123"]
    assert result["loans"] == []
    assert result["ess"][0]["employee_code"] == "E1023"


def test_display_codes_route_and_identity_numbers() -> None:
    """Ticket/loan codes, routes and CPR numbers each resolve."""
    session = _session()
    assert [
        t["code"]
        for t in global_search(session, "T-000124", roles=ADMIN, hidden=frozenset())["tickets"]
    ] == ["T-000124"]
    assert [
        loan["code"]
        for loan in global_search(session, "L7", roles=ADMIN, hidden=frozenset())["loans"]
    ] == ["L-000007"]
    loan_only = global_search(session, "L124", roles=ADMIN, hidden=frozenset())
    assert loan_only["tickets"] == []
    route = global_search(session, "bah-bom", roles=ADMIN, hidden=frozenset())
    assert [t["route"] for t in route["tickets"]] == ["BAH-BOM"]
    cpr = global_search(session, "8801012", roles=ADMIN, hidden=frozenset())
    assert [e["code"] for e in cpr["employees"]] == ["E1023"]


def test_like_wildcards_are_literal() -> None:
    """A typed % must not match every row."""
    result = global_search(_session(), "%%", roles=ADMIN, hidden=frozenset())
    assert result["employees"] == []


def test_roles_and_hidden_screens_limit_groups() -> None:
    """Groups follow the same role and hidden-screen rules as the menu."""
    session = _session()
    auditor = global_search(session, "sara", roles=frozenset({"auditor"}), hidden=frozenset())
    assert set(auditor) == {"query", "employees", "tickets", "loans", "ess"}
    finance = global_search(session, "sara", roles=frozenset({"finance"}), hidden={"/loans"})
    assert set(finance) == {"query", "tickets"}
    employee = global_search(session, "sara", roles=frozenset({"employee"}), hidden=frozenset())
    assert employee == {"query": "sara"}
