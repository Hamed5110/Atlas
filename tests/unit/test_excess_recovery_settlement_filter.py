"""Excess Recovery must not list non-recoverable settlement options."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from airfare_management.application.reporting import collect_report_rows
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.schema import TicketRow
from tests.unit.test_travel_summary_ticket_cost_reports import _session


def test_excess_recovery_excludes_company_and_entitlement_amount() -> None:
    emp_id = uuid4()
    with _session() as session:
        now = datetime(2026, 1, 1, tzinfo=UTC)
        session.add(
            EmployeeRow(
                id=emp_id,
                code="ER01",
                full_name="Recovery Filter",
                company_id="co-1",
                join_date=date(2025, 1, 1),
                created_at=now,
                updated_at=now,
            )
        )
        common = dict(
            employee_id=emp_id,
            travel_date=date(2026, 6, 1),
            origin_code="BAH",
            destination_code="DXB",
            ticket_cost=Decimal("150.000"),
            entitlement=Decimal("67.710"),
            status="paid",
            created_at=now,
            updated_at=now,
        )
        session.add_all(
            [
                TicketRow(
                    **common,
                    excess_handling="COMPANY_PAID",
                    company_paid=Decimal("150.000"),
                    company_payout=Decimal("150.000"),
                    employee_payable=Decimal("0"),
                    excess_cost=Decimal("0"),
                ),
                TicketRow(
                    **common,
                    excess_handling="ENTITLEMENT_AMOUNT",
                    company_paid=Decimal("82.290"),
                    company_payout=Decimal("82.290"),
                    employee_payable=Decimal("0"),
                    excess_cost=Decimal("0"),
                ),
                TicketRow(
                    **common,
                    excess_handling="SELF_PAID",
                    company_paid=Decimal("0"),
                    company_payout=Decimal("0"),
                    employee_payable=Decimal("82.290"),
                    excess_cost=Decimal("0"),
                ),
                TicketRow(
                    **common,
                    excess_handling="CONVERT_TO_LOAN",
                    company_paid=Decimal("0"),
                    company_payout=Decimal("0"),
                    employee_payable=Decimal("0"),
                    excess_cost=Decimal("82.290"),
                ),
            ]
        )
        session.commit()
        _cols, rows = collect_report_rows(session, "excess-recovery")

    # Travel date, Emp×5 (incl. Emp. Department), Route, Ticket cost, Entitlement, Loan, Status
    assert len(rows) == 2
    excesses = {r[9] for r in rows}
    assert excesses == {Decimal("82.290")}
    assert all(r[7] == Decimal("150.000") for r in rows)  # fare

