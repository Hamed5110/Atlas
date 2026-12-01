"""Analytics reports: spend trend, routes, MAD anomalies, travel gap, expiry, headcount, milestones, arrears."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from airfare_management.application.insight_reports import (
    INSIGHT_REPORTS,
    _robust_scores,
    collect_insight_report,
)
from airfare_management.config import Settings
from airfare_management.infrastructure.database import Base, EmployeeRow, create_session_factory
from airfare_management.infrastructure.schema import CompanyRow, LoanRow, TicketRow

TODAY = date.today()
STAMP = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def session() -> Generator[Session, None, None]:
    sessions = create_session_factory(
        Settings(database_url="sqlite+pysqlite:///:memory:", jwt_secret="r" * 32)
    )
    Base.metadata.create_all(sessions.kw["bind"])
    with sessions() as db:
        company = str(uuid4())
        db.add(CompanyRow(id=company, code="IR", name="Insight Co"))
        db.flush()
        ali = EmployeeRow(
            id=uuid4(), company_id=company, code="E1", full_name="Ali", department="Ops",
            join_date=TODAY - timedelta(days=365 * 5 - 10), gender="Male", nationality="BH",
            passport_no="P1", passport_expiry=TODAY + timedelta(days=20),
            date_of_birth=date(1990, 1, 1), created_at=STAMP, updated_at=STAMP,
        )
        sara = EmployeeRow(
            id=uuid4(), company_id=company, code="E2", full_name="Sara", department="Finance",
            join_date=TODAY - timedelta(days=100), gender="F", nationality="IN",
            probation_end_date=TODAY + timedelta(days=10), visa_expiry=TODAY - timedelta(days=3),
            created_at=STAMP, updated_at=STAMP,
        )
        db.add_all([ali, sara])
        db.flush()
        for i, cost in enumerate([200, 205, 195, 210, 200, 900]):
            db.add(TicketRow(
                employee_id=ali.id, travel_date=date(2026, 1 + i, 10), origin_code="BAH",
                destination_code="DXB", ticket_cost=Decimal(cost), entitlement=Decimal(150),
                company_paid=Decimal(150), excess_cost=Decimal(cost - 150), status="paid",
            ))
        db.add(LoanRow(
            employee_id=sara.id, principal=Decimal(300), annual_rate=Decimal(0), installments=3,
            monthly_installment=Decimal(100), outstanding=Decimal(300), status="active",
            first_due_date=TODAY - timedelta(days=70),
        ))
        db.commit()
        yield db


def test_robust_score_flags_the_outlier_mean_sd_would_miss() -> None:
    median, scores = _robust_scores([200, 205, 195, 210, 200, 900])
    assert median == 202.5
    assert scores[-1] > 3.5 and all(abs(s) < 2.5 for s in scores[:-1])


def test_anomalies_flag_the_expensive_fare(session: Session) -> None:
    result = collect_insight_report(session, "ticket-cost-anomalies")
    assert len(result.rows) == 1
    row = dict(zip(result.columns, result.rows[0], strict=True))
    assert row["Ticket cost"] == Decimal("900.000") and row["Finding"].startswith("Outlier")
    assert row["Compared with"].startswith("Same route")


def test_spend_trend_and_routes(session: Session) -> None:
    trend = collect_insight_report(session, "travel-spend-trend")
    assert [r[0] for r in trend.rows] == [f"2026-0{m}" for m in range(1, 7)]
    assert trend.rows[1][7] == 2.5  # 205 vs 200
    routes = collect_insight_report(session, "top-routes")
    assert routes.rows[0][:2] == ("BAH-DXB", 6) and routes.rows[0][7] == 100.0


def test_travel_gap_documents_headcount_milestones(session: Session) -> None:
    result = collect_insight_report(session, "travel-gap")
    last_ticket = result.columns.index("Last ticket")
    gap = {r[0]: r for r in result.rows}
    assert gap["E2"][last_ticket] == "Never" and gap["E1"][last_ticket] == "2026-06-10"
    expiry = collect_insight_report(session, "document-expiry")
    doc_col, band_col = expiry.columns.index("Document"), expiry.columns.index("Band")
    assert [(r[0], r[doc_col], r[band_col]) for r in expiry.rows] == [("E2", "Visa", "Expired"), ("E1", "Passport", "Within 30 days")]
    labels = {c["label"] for c in expiry.insights}
    assert "No passport expiry recorded" in labels
    head = collect_insight_report(session, "headcount-summary")
    total = head.rows[-1]
    assert total[0] == "All departments" and total[1:5] == (2, 100.0, 1, 1)
    milestones = collect_insight_report(session, "service-milestones")
    event_col = milestones.columns.index("Event")
    events = [r[event_col] for r in milestones.rows]
    assert "5 years of service" in events and any(e.startswith("Probation") for e in events)


def test_loan_arrears_ages_the_missed_installments(session: Session) -> None:
    result = collect_insight_report(session, "loan-arrears")
    row = dict(zip(result.columns, result.rows[0], strict=True))
    assert row["Installments due"] == 3 and row["Arrears"] == Decimal("300.000")
    assert row["Installments behind"] == 3 and row["Aging"] == "61-90 days"


def test_every_analytics_report_serves_rows_insights_and_exports(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    for name in INSIGHT_REPORTS:
        detail = client.get(f"/v1/reports/detail/{name}", headers=admin_headers)
        assert detail.status_code == 200, (name, detail.text)
        body = detail.json()
        assert body["columns"] and isinstance(body["insights"], list) and body["insights"]
        assert client.get(f"/v1/reports/filters/{name}", headers=admin_headers).json()["filters"]
    pdf = client.get("/v1/reports/export/top-routes.pdf", headers=admin_headers)
    xlsx = client.get("/v1/reports/export/loan-arrears.xlsx", headers=admin_headers)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
