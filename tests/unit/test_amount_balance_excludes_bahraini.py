"""Dashboard amount-balance KPI excludes Bahraini nationals."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from airfare_management.application.airfare_payable import (
    AirfarePayableFilters,
    collect_airfare_payable,
    parse_bahraini_mode,
)
from airfare_management.application.dashboard_insights import _amount_balance_total
from airfare_management.company_ids import DEFAULT_COMPANY_ID
from airfare_management.infrastructure.database import Base, EmployeeRow
from airfare_management.infrastructure.schema import CompanyRow, PreferenceRow


def _session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine)


def test_parse_bahraini_exclude() -> None:
    assert parse_bahraini_mode("exclude") == "exclude"
    assert parse_bahraini_mode("non_bahraini") == "exclude"


def test_amount_balance_rows_skip_bahraini() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    with _session() as session:
        session.add(
            CompanyRow(
                id=DEFAULT_COMPANY_ID, code="DEFAULT", name="Atlas Aluminum", currency="BHD"
            )
        )
        session.add(
            PreferenceRow(
                scope_type="global",
                scope_id="",
                preference_key="airfare_rate",
                value="150",
                is_locked=False,
            )
        )
        session.add_all(
            [
                EmployeeRow(
                    id=uuid4(),
                    code="BH01",
                    full_name="Bahraini Staff",
                    company_id=DEFAULT_COMPANY_ID,
                    join_date=date(2020, 1, 1),
                    nationality="BAHRAINI",
                    active=True,
                    version=1,
                    created_at=now,
                    updated_at=now,
                ),
                EmployeeRow(
                    id=uuid4(),
                    code="IN01",
                    full_name="Indian Staff",
                    company_id=DEFAULT_COMPANY_ID,
                    join_date=date(2020, 1, 1),
                    nationality="INDIAN",
                    active=True,
                    version=1,
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        session.commit()
        today = date(2026, 11, 24)
        _, all_rows = collect_airfare_payable(
            session,
            AirfarePayableFilters(variant="amount_balance", as_of_date=today, date_to=today),
        )
        _, excl = collect_airfare_payable(
            session,
            AirfarePayableFilters(
                variant="amount_balance",
                as_of_date=today,
                date_to=today,
                bahraini_mode="exclude",
            ),
        )
        codes_all = {row[0] for row in all_rows}
        codes_excl = {row[0] for row in excl}
        assert "BH01" in codes_all
        assert "IN01" in codes_all
        assert "BH01" not in codes_excl
        assert "IN01" in codes_excl
        assert Decimal(_amount_balance_total(session, today)) >= 0
