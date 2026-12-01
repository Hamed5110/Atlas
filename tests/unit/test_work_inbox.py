# ruff: noqa: D103
"""Work inbox: role scope, urgency order, and what is deliberately left out."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from airfare_management.application.work_inbox import work_inbox
from airfare_management.infrastructure.database import Base, EmployeeRow
from airfare_management.infrastructure.schema import EssRequestRow, LoanRow, TicketRow

TODAY = date(2026, 10, 31)
STAFF = {"admin", "hr", "manager", "finance"}


def _session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine)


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


def _ess(session: Session, employee: EmployeeRow, status: str, **fields: object) -> EssRequestRow:
    row = EssRequestRow(
        employee_id=employee.id,
        request_type="airfare",
        travel_date=TODAY + timedelta(days=20),
        origin_code="BAH",
        destination_code="BOM",
        status=status,
        **fields,
    )
    session.add(row)
    return row


def _ticket(session: Session, employee: EmployeeRow, **fields: object) -> TicketRow:
    row = TicketRow(
        employee_id=employee.id,
        travel_date=TODAY,
        origin_code="BAH",
        destination_code="DXB",
        ticket_cost=Decimal("100"),
        entitlement=Decimal("100"),
        company_paid=Decimal("100"),
        status=str(fields.pop("status", "submitted")),
        **fields,
    )
    session.add(row)
    return row


def _loan(session: Session, employee: EmployeeRow, first_due: date, **fields: object) -> None:
    session.add(
        LoanRow(
            employee_id=employee.id,
            principal=Decimal("1200"),
            annual_rate=Decimal("0"),
            installments=12,
            monthly_installment=Decimal("100"),
            outstanding=fields.pop("outstanding", Decimal("1200")),  # type: ignore[arg-type]
            status=str(fields.pop("status", "active")),
            first_due_date=first_due,
            repayment_basis="tenure",
            **fields,
        )
    )


def _seed(session: Session) -> EmployeeRow:
    alice = _employee(session, "E1", passport_expiry=TODAY - timedelta(days=2))
    _employee(session, "E2", visa_expiry=TODAY + timedelta(days=10))
    _employee(session, "E3", passport_expiry=TODAY + timedelta(days=45))
    _employee(session, "E4", passport_expiry=TODAY + timedelta(days=200))
    _employee(session, "E5", passport_expiry=TODAY - timedelta(days=1), active=False)
    _ess(session, alice, "submitted")
    ready = _ess(session, alice, "approved")
    _ess(session, alice, "approved", ticket_id="already-issued")
    _ess(session, alice, "rejected")
    _ticket(session, alice)
    # Leave tracking starts at Mark paid (LIVE_STATUSES): only paid tickets can be overdue.
    _ticket(
        session,
        alice,
        status="paid",
        leave_start_date=TODAY - timedelta(days=10),
        leave_end_date=TODAY - timedelta(days=3),
    )
    _ticket(
        session,
        alice,
        status="paid",
        leave_start_date=TODAY - timedelta(days=5),
        leave_end_date=TODAY - timedelta(days=1),
    )
    _loan(session, alice, date(2026, 1, 1))
    bob = _employee(session, "E6")
    _loan(session, bob, TODAY + timedelta(days=3))
    carol = _employee(session, "E7")
    _loan(session, carol, date(2026, 1, 1), deferred_until=TODAY + timedelta(days=30))
    _loan(session, carol, TODAY + timedelta(days=40), status="settled", outstanding=Decimal("0"))
    session.commit()
    assert ready.id
    return alice


def _kinds(session: Session, roles: set[str], **kwargs: object) -> list[str]:
    body = work_inbox(
        session,
        roles=roles,
        hidden=kwargs.get("hidden", frozenset()),  # type: ignore[arg-type]
        own_employee_id=kwargs.get("own"),  # type: ignore[arg-type]
        today=TODAY,
    )
    return [item["kind"] for item in body["items"]]


def test_staff_inbox_is_urgent_first_and_skips_settled_work() -> None:
    with _session() as session:
        _seed(session)
        body = work_inbox(
            session, roles=STAFF, hidden=frozenset(), own_employee_id=None, today=TODAY
        )
    kinds = [item["kind"] for item in body["items"]]
    assert kinds[0] in {"document_expired", "leave_overdue", "loan_overdue"}
    assert body["counts"]["danger"] >= 3
    assert "ess_review" in kinds
    assert "ess_ready" in kinds
    assert "ticket_review" in kinds
    assert "leave_due" in kinds
    assert "loan_due" in kinds
    assert "ess_waiting" not in kinds
    assert kinds.count("document_expired") == 1
    assert kinds.count("document_due") == 2
    documents = [item for item in body["items"] if item["kind"].startswith("document")]
    assert all(item["employee_code"] != "E4" for item in documents)
    assert all(item["employee_code"] != "E5" for item in documents)
    loans = [item for item in body["items"] if item["kind"].startswith("loan")]
    assert all(item["employee_code"] != "E7" for item in loans)


def test_auditor_sees_documents_only() -> None:
    with _session() as session:
        _seed(session)
        kinds = set(_kinds(session, {"auditor"}))
    assert kinds <= {"document_expired", "document_due"}
    assert "document_expired" in kinds


def test_employee_sees_only_their_own_request() -> None:
    with _session() as session:
        alice = _seed(session)
        own = _kinds(session, {"employee"}, own=alice.id)
        other = _kinds(session, {"employee"}, own=uuid4())
    assert own == ["ess_waiting", "ess_waiting"]
    assert other == []


def test_hidden_screens_drop_their_items() -> None:
    with _session() as session:
        _seed(session)
        kinds = set(
            _kinds(
                session,
                STAFF,
                hidden=frozenset({"/ess", "/allocation", "/employees", "/loans"}),
            )
        )
    assert "ess_review" not in kinds
    assert "ticket_review" not in kinds
    assert "document_expired" not in kinds
    assert "loan_overdue" not in kinds
    assert "leave_overdue" in kinds


def test_links_open_the_record() -> None:
    with _session() as session:
        _seed(session)
        body = work_inbox(
            session, roles=STAFF, hidden=frozenset(), own_employee_id=None, today=TODAY
        )
    by_kind = {item["kind"]: item for item in body["items"]}
    assert by_kind["document_expired"]["href"].startswith("/employees?edit=")
    assert by_kind["ess_review"]["href"].startswith("/ess?request=")
    assert by_kind["ess_ready"]["href"].startswith("/allocation?ess=")
    assert "view=documents" in by_kind["ticket_review"]["href"]
    assert by_kind["ticket_review"]["href"].startswith("/allocation?ticket=")
    assert by_kind["loan_overdue"]["href"].startswith("/loans?loan=")
    assert "view=documents" in by_kind["leave_overdue"]["href"]
