"""Red-team V&V: Ticket Cost money desk ≡ Allocation Settlement.

Source of truth: Allocation Settlement cards (mirrors ``settle_excess_ticket`` /
``POST /v1/allocations/preview``).

Net amount = Airfare balance deduction (from_entitlement) + Company pays.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from airfare_management.application.reporting import _ticket_cost_pay_breakdown
from airfare_management.domain.services import (
    ExcessSettlementOption,
    is_loan_settlement,
    settle_excess_ticket,
)
from airfare_management.infrastructure.schema import TicketRow

FARE = Decimal("300.000")
FUND = Decimal("67.290")
EXCESS = FARE - FUND


def _row(
    handling: str,
    *,
    ticket_cost: Decimal = FARE,
    entitlement: Decimal = FUND,
    excess_cost: Decimal = EXCESS,
) -> TicketRow:
    return TicketRow(
        employee_id=uuid4(),
        travel_date=date.today(),
        origin_code="BAH",
        destination_code="DXB",
        ticket_cost=ticket_cost,
        entitlement=entitlement,
        company_paid=Decimal("0"),
        company_payout=Decimal("0"),
        excess_cost=excess_cost,
        employee_payable=Decimal("0"),
        excess_handling=handling,
        status="paid",
        tenure_months=6,
    )


def _ui_company_pays(
    option: ExcessSettlementOption,
    requested: Decimal,
    entitlement: Decimal,
    settlement_company: Decimal,
) -> Decimal:
    """Mirror atlas-next Allocation Settlement card (Company pays)."""
    if option in {
        ExcessSettlementOption.SELF_PAID_FULL,
        ExcessSettlementOption.SELF_PAID,
        ExcessSettlementOption.CONVERT_TO_LOAN,
        ExcessSettlementOption.LOAN,
    }:
        return Decimal("0")
    if option is ExcessSettlementOption.ENTITLEMENT_AMOUNT:
        # Settlement card shows company top-up (fare − pot), not full fare.
        return max(Decimal("0"), requested - entitlement)
    excess = max(Decimal("0"), requested - entitlement)
    needs = requested > 0 and excess > 0
    if needs:
        return settlement_company
    return requested


@pytest.mark.parametrize(
    "handling,expect_company,expect_net,expect_cash,expect_loan",
    [
        # Full self: deduction 0 + company 0 → net 0; employee cash = fare.
        ("SELF_PAID_FULL", Decimal("0.000"), Decimal("0.000"), FARE, Decimal("0.000")),
        # Make loan: deduction = pot, company 0 → net = pot; loan = shortfall.
        ("CONVERT_TO_LOAN", Decimal("0.000"), FUND, Decimal("0.000"), EXCESS),
        ("LOAN", Decimal("0.000"), FUND, Decimal("0.000"), EXCESS),
        # Entitlement: deduction = pot + company top-up → net = fare.
        ("ENTITLEMENT_AMOUNT", EXCESS, FARE, Decimal("0.000"), Decimal("0.000")),
        # Fully company: deduction 0 + company = fare → net = fare.
        ("COMPANY_PAID", FARE, FARE, Decimal("0.000"), Decimal("0.000")),
        # Self paid: deduction = pot, company 0 → net = pot; cash = shortfall.
        ("SELF_PAID", Decimal("0.000"), FUND, EXCESS, Decimal("0.000")),
    ],
)
def test_net_amount_matches_settlement_company_pays_matrix(
    handling: str,
    expect_company: Decimal,
    expect_net: Decimal,
    expect_cash: Decimal,
    expect_loan: Decimal,
) -> None:
    # SELF_PAID_FULL / COMPANY_PAID draw 0; excess_cost stores fare−pot marker.
    # ENTITLEMENT_AMOUNT draws the pot; settlement excess is 0.
    no_draw = handling in {"SELF_PAID_FULL", "COMPANY_PAID"}
    ent = Decimal("0") if no_draw else FUND
    stored_excess = (
        Decimal("0") if handling == "ENTITLEMENT_AMOUNT" else EXCESS
    )
    pay = _ticket_cost_pay_breakdown(
        _row(handling, entitlement=ent, excess_cost=stored_excess)
    )
    assert pay["ticket_amount"] == FARE
    assert pay["available_fund"] == FUND
    assert pay["company_pays"] == expect_company
    assert pay["net_amount"] == expect_net
    assert pay["from_entitlement"] + pay["company_pays"] == pay["net_amount"]
    assert pay["employee_cash"] == expect_cash
    assert pay["loan_amount"] == expect_loan

    opt = (
        ExcessSettlementOption.CONVERT_TO_LOAN
        if handling in ("LOAN", "CONVERT_TO_LOAN")
        else ExcessSettlementOption(handling)
    )
    settled = settle_excess_ticket(
        FARE,
        FUND,
        opt,
        tenure_months=6 if is_loan_settlement(opt) else None,
    )
    ui_company = _ui_company_pays(opt, FARE, FUND, settled.company_payout)
    assert pay["company_pays"] == ui_company
    assert pay["net_amount"] == expect_net


def test_historical_entitlement_cap_recovers_fare_company_funds_full() -> None:
    """Capped ticket_cost + excess_cost → Allocation fare; Net = pot + top-up."""
    pay = _ticket_cost_pay_breakdown(
        _row(
            "ENTITLEMENT_AMOUNT",
            ticket_cost=FUND,
            entitlement=FUND,
            excess_cost=EXCESS,
        )
    )
    assert pay["ticket_amount"] == FARE
    assert pay["company_pays"] == EXCESS
    assert pay["from_entitlement"] == FUND
    assert pay["net_amount"] == FARE
    assert pay["excess"] == Decimal("0.000")
    assert pay["employee_cash"] == Decimal("0.000")
    assert pay["from_entitlement"] == FUND


def test_within_balance_self_paid_company_pays_zero() -> None:
    """Self paid within pot: company 0, employee 0, net = fare (drawn)."""
    fare = Decimal("50.000")
    pay = _ticket_cost_pay_breakdown(
        _row("SELF_PAID", ticket_cost=fare, entitlement=FUND, excess_cost=Decimal("0"))
    )
    assert pay["ticket_amount"] == fare
    assert pay["company_pays"] == Decimal("0.000")
    assert pay["from_entitlement"] == fare
    assert pay["net_amount"] == fare
    assert pay["employee_cash"] == Decimal("0.000")
    settled = settle_excess_ticket(fare, FUND, ExcessSettlementOption.SELF_PAID)
    assert settled.company_payout == Decimal("0")
    assert settled.employee_payable == Decimal("0")
    assert _ui_company_pays(
        ExcessSettlementOption.SELF_PAID, fare, FUND, settled.company_payout
    ) == Decimal("0")


def test_exact_fund_match_self_paid_company_zero() -> None:
    pay = _ticket_cost_pay_breakdown(
        _row("SELF_PAID", ticket_cost=FUND, entitlement=FUND, excess_cost=Decimal("0"))
    )
    assert pay["company_pays"] == Decimal("0.000")
    assert pay["net_amount"] == FUND
    assert pay["employee_cash"] == Decimal("0.000")


def test_zero_fund_company_paid_net_is_full_fare() -> None:
    pay = _ticket_cost_pay_breakdown(
        _row(
            "COMPANY_PAID",
            entitlement=Decimal("0"),
            excess_cost=FARE,
        )
    )
    assert pay["available_fund"] == Decimal("0.000")
    assert pay["net_amount"] == FARE


def test_zero_fund_self_paid_full_net_zero() -> None:
    pay = _ticket_cost_pay_breakdown(
        _row(
            "SELF_PAID_FULL",
            entitlement=Decimal("0"),
            excess_cost=FARE,
        )
    )
    assert pay["net_amount"] == Decimal("0.000")
    assert pay["employee_cash"] == FARE


def test_make_loan_150_vs_67_710_settlement_matrix() -> None:
    """Ticket 150 / pot 67.710 → company 0, emp 0, Loan 82.290, net 67.710."""
    fare = Decimal("150.000")
    pot = Decimal("67.710")
    gap = fare - pot
    settled = settle_excess_ticket(
        fare, pot, ExcessSettlementOption.CONVERT_TO_LOAN, tenure_months=6
    )
    assert settled.company_payout == Decimal("0")
    assert settled.excess_cost == gap  # Settlement Loan KPI
    assert settled.employee_payable == Decimal("0")
    assert settled.loan_principal == gap
    pay = _ticket_cost_pay_breakdown(
        _row(
            "CONVERT_TO_LOAN",
            ticket_cost=fare,
            entitlement=pot,
            excess_cost=gap,
        )
    )
    assert pay["company_pays"] == Decimal("0.000")
    assert pay["from_entitlement"] == pot
    assert pay["net_amount"] == pot
    assert pay["loan_amount"] == gap
    assert pay["excess"] == gap
    assert pay["employee_cash"] == Decimal("0.000")
