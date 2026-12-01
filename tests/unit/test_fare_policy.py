"""Fare check before issue: route benchmark, fallbacks, and the green/amber/red grading."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from airfare_management.application.fare_policy import check_fare, fare_benchmark
from airfare_management.infrastructure.database import Base, EmployeeRow
from airfare_management.infrastructure.schema import PreferenceRow, TicketRow

TODAY = date(2026, 10, 31)


def _session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine)


def _employee(session: Session) -> EmployeeRow:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    row = EmployeeRow(
        id=uuid4(),
        code="E1",
        full_name="Employee One",
        company_id=str(uuid4()),
        join_date=date(2020, 1, 1),
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.flush()
    return row


def _ticket(
    session: Session,
    employee: EmployeeRow,
    cost: str,
    *,
    origin: str = "BAH",
    destination: str = "DXB",
    status: str = "approved",
    travel: date = date(2026, 6, 1),
) -> TicketRow:
    row = TicketRow(
        employee_id=employee.id,
        travel_date=travel,
        origin_code=origin,
        destination_code=destination,
        ticket_cost=Decimal(cost),
        entitlement=Decimal(cost),
        company_paid=Decimal(cost),
        status=status,
    )
    session.add(row)
    session.flush()
    return row


def _setting(session: Session, key: str, value: object) -> None:
    row = session.scalar(select(PreferenceRow).where(PreferenceRow.preference_key == key))
    if row is None:
        session.add(
            PreferenceRow(scope_type="global", scope_id="", preference_key=key, value=value)
        )
    else:
        row.value = value
    session.flush()


def _route_history(session: Session) -> EmployeeRow:
    employee = _employee(session)
    for cost in ("90", "100", "110", "200"):
        _ticket(session, employee, cost)
    return employee


def test_benchmark_is_median_of_route_in_both_directions() -> None:
    """BAH-DXB and DXB-BAH tickets form one benchmark."""
    session = _session()
    employee = _route_history(session)
    _ticket(session, employee, "105", origin="DXB", destination="BAH")
    bench = fare_benchmark(session, "bah", "dxb", TODAY)
    assert bench is not None
    assert bench.basis == "route"
    assert bench.samples == 5
    assert bench.median == Decimal("105")
    assert (bench.low, bench.high) == (Decimal("90"), Decimal("200"))


def test_benchmark_ignores_unspent_old_and_deleted_tickets() -> None:
    """Draft, rejected, out-of-window and deleted tickets are not paid fares."""
    session = _session()
    employee = _route_history(session)
    _ticket(session, employee, "900", status="draft")
    _ticket(session, employee, "900", status="rejected")
    _ticket(session, employee, "900", travel=date(2024, 1, 1))
    gone = _ticket(session, employee, "900")
    gone.deleted_at = datetime(2026, 7, 1, tzinfo=UTC)
    session.flush()
    bench = fare_benchmark(session, "BAH", "DXB", TODAY)
    assert bench is not None
    assert bench.samples == 4
    assert bench.median == Decimal("105")


def test_benchmark_falls_back_to_destination_then_none() -> None:
    """A thin route uses the destination; no history gives no benchmark."""
    session = _session()
    employee = _employee(session)
    for origin in ("BOM", "DEL", "KHI"):
        _ticket(session, employee, "150", origin=origin)
    bench = fare_benchmark(session, "BAH", "DXB", TODAY)
    assert bench is not None
    assert bench.basis == "destination"
    assert fare_benchmark(session, "BAH", "LHR", TODAY) is None


def test_light_grades_against_tolerance() -> None:
    """Green up to the median, amber up to +15%, red above."""
    session = _session()
    _route_history(session)
    assert check_fare(session, "BAH", "DXB", Decimal("100"), TODAY)["light"] == "green"
    amber = check_fare(session, "BAH", "DXB", Decimal("120"), TODAY)
    assert amber["light"] == "amber"
    assert amber["threshold"] == "120.750"
    assert amber["reason_required"] is False
    red = check_fare(session, "BAH", "DXB", Decimal("150"), TODAY)
    assert red["light"] == "red"
    assert red["reason_required"] is True
    assert red["over_pct"] == 42.9
    assert "42.9% above the median 105.000 for BAH-DXB" in red["message"]


def test_settings_change_tolerance_and_mode() -> None:
    """Tolerance widens amber; warn mode shows red without requiring a reason."""
    session = _session()
    _route_history(session)
    _setting(session, "fare_check_tolerance_pct", 50)
    assert check_fare(session, "BAH", "DXB", Decimal("150"), TODAY)["light"] == "amber"
    _setting(session, "fare_check_mode", "warn")
    _setting(session, "fare_check_tolerance_pct", 0)
    warn = check_fare(session, "BAH", "DXB", Decimal("150"), TODAY)
    assert warn["light"] == "red"
    assert warn["reason_required"] is False


def test_off_mode_and_missing_history_never_require_reason() -> None:
    """Nothing is enforced without a benchmark or when the check is off."""
    session = _session()
    _route_history(session)
    none = check_fare(session, "BAH", "LHR", Decimal("999"), TODAY)
    assert none["light"] == "none"
    assert none["reason_required"] is False
    _setting(session, "fare_check_mode", "off")
    off = check_fare(session, "BAH", "DXB", Decimal("999"), TODAY)
    assert off["light"] == "off"
    assert off["benchmark"] is None


def test_exclude_ticket_keeps_edited_ticket_out_of_its_own_benchmark() -> None:
    """An edited ticket must not pull its own benchmark towards itself."""
    session = _session()
    employee = _route_history(session)
    edited = _ticket(session, employee, "5000")
    with_self = check_fare(session, "BAH", "DXB", Decimal("150"), TODAY)
    without = check_fare(session, "BAH", "DXB", Decimal("150"), TODAY, exclude_ticket_id=edited.id)
    assert with_self["samples"] == 5
    assert without["samples"] == 4
