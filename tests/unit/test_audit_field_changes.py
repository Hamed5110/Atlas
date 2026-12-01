# ruff: noqa: D103
"""Audit rows store the fields that moved, and never a password or file."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from airfare_management.api.routers.employees import history_changes
from airfare_management.infrastructure.database import AuditRow, EmployeeRow
from airfare_management.infrastructure.schema import CompanyRow, UserRow


def _session() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    for model in (CompanyRow, EmployeeRow, UserRow, AuditRow):
        model.__table__.create(engine)
    return Session(engine)


def test_history_changes_reads_a_stored_json_string() -> None:
    raw = '{"department": {"old": "Finance", "new": "Workshop"}}'
    assert history_changes(raw)["department"] == {"old": "Finance", "new": "Workshop"}
    assert history_changes("not-json") == {}
    assert history_changes(["department"]) == {}
    assert history_changes({"active": "Yes"}) == {}


def test_update_records_old_and_new_and_skips_secrets() -> None:
    session = _session()
    session.add(CompanyRow(id="c1", code="C1", name="Co"))
    now = datetime.now(UTC)
    employee = EmployeeRow(
        id=uuid4(),
        company_id="c1",
        code="E1",
        full_name="Old Name",
        join_date=date(2024, 1, 1),
        email="a@example.com",
        created_at=now,
        updated_at=now,
    )
    user = UserRow(
        id="u1",
        username="hr",
        password_hash="hash-one",
        display_name="HR",
        roles=["hr"],
    )
    session.add(employee)
    session.add(user)
    session.commit()

    employee.full_name = "New Name"
    employee.department = "Ops"
    employee.version = 2
    user.password_hash = "hash-two"
    user.display_name = "HR Lead"
    session.commit()

    rows = session.scalars(select(AuditRow).order_by(AuditRow.id)).all()
    created = next(
        row for row in rows if row.entity_type == "EmployeeRow" and row.action == "insert"
    )
    assert created.changes["code"] == {"old": None, "new": "E1"}
    assert created.changes["full_name"]["new"] == "Old Name"
    assert "department" not in created.changes

    updated = next(
        row for row in rows if row.entity_type == "EmployeeRow" and row.action == "update"
    )
    assert updated.changes["full_name"] == {"old": "Old Name", "new": "New Name"}
    assert updated.changes["department"]["new"] == "Ops"
    assert "version" not in updated.changes

    user_update = next(
        row for row in rows if row.entity_type == "UserRow" and row.action == "update"
    )
    assert "password_hash" not in user_update.changes
    assert "hash-two" not in str(user_update.changes)
    assert user_update.changes["display_name"] == {"old": "HR", "new": "HR Lead"}

    employee.full_name = "New Name"
    session.commit()
    again = session.scalars(
        select(AuditRow).where(AuditRow.entity_type == "EmployeeRow", AuditRow.action == "update")
    ).all()
    assert len(again) == 1
    session.close()
