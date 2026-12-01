"""Audit hook must log real updates only, not optimistic no-op dirtiness."""

from __future__ import annotations

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from airfare_management.infrastructure.database import AuditRow, Base
from airfare_management.infrastructure.schema import LookupRow


def _engine():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine, tables=[LookupRow.__table__, AuditRow.__table__])
    return engine


def _update_audits(session: Session) -> int:
    return session.scalar(
        select(func.count()).select_from(AuditRow).where(AuditRow.action == "update")
    )


def test_reassigning_same_value_writes_no_update_audit() -> None:
    engine = _engine()
    with Session(engine) as session:
        row = LookupRow(lookup_type="department", code="HR", name="Human Resources")
        session.add(row)
        session.commit()

        assert row.name == "Human Resources"  # loaded, as the sync does after its query
        row.name = "Human Resources"
        assert row in session.dirty
        session.commit()
        assert _update_audits(session) == 0

        row.name = "People & Culture"
        session.commit()
        assert _update_audits(session) == 1
    engine.dispose()
