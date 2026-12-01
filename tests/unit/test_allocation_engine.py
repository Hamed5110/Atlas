"""Unit tests for the ATLAS 30/360 allocation engine (domain layer)."""

from datetime import date
from decimal import Decimal

import pytest

from airfare_management.domain.models import ValidationError
from airfare_management.domain.services import (
    AIRFARE_CYCLE_DAYS,
    AllocationPolicy,
    AllocationScenario,
    ExcessSettlementOption,
    RateSource,
    allocation_working_days,
    calculate_allocation_entitlement,
    daily_airfare_rate,
    fn_atlas_airfare_amount,
    resolve_airfare_rate_hierarchy,
    resolve_entitlement_cap,
    settle_excess_ticket,
    ticket_drawn_amount,
)

POLICY_150 = Decimal("150")


class TestWorkingDays30_360:
    """30/360 day-count conventions and boundaries."""

    def test_full_year_from_january_first(self) -> None:
        days = allocation_working_days(date(2026, 12, 31), 2026)
        assert days == 360

    def test_join_date_mid_year_truncates_start(self) -> None:
        days = allocation_working_days(
            date(2026, 6, 30), 2026, join_date=date(2026, 4, 1)
        )
        # Apr 1 → Jun 30: (6-1)*30 + 30 - ((4-1)*30 + 1) + 1 = 90
        assert days == 90

    def test_previous_ticket_resets_accrual_window(self) -> None:
        days = allocation_working_days(
            date(2026, 1, 15),
            2026,
            join_date=date(2020, 1, 1),
            previous_allocation_date=date(2026, 1, 10),
        )
        # Jan 11–15 inclusive in 30/360
        assert days == 5

    def test_before_join_date_returns_zero(self) -> None:
        assert (
            allocation_working_days(
                date(2026, 1, 5), 2026, join_date=date(2026, 2, 1)
            )
            == 0
        )

    def test_prior_year_target_returns_zero(self) -> None:
        assert allocation_working_days(date(2025, 12, 31), 2026) == 0

    def test_future_year_target_returns_full_cycle(self) -> None:
        assert allocation_working_days(date(2027, 1, 1), 2026) == 360


class TestDailyRateAndCaps:
    """Rate hierarchy and cap enforcement."""

    def test_daily_rate_uses_cycle_divisor_60(self) -> None:
        assert daily_airfare_rate(POLICY_150) == POLICY_150 / AIRFARE_CYCLE_DAYS

    def test_rate_hierarchy_precedence(self) -> None:
        rate, source = resolve_airfare_rate_hierarchy(
            Decimal("100"), Decimal("200"), Decimal("300"), Decimal("250")
        )
        assert rate == Decimal("100")
        assert source is RateSource.EMPLOYEE

        rate, source = resolve_airfare_rate_hierarchy(
            None, Decimal("200"), Decimal("300"), Decimal("250")
        )
        assert rate == Decimal("200")
        assert source is RateSource.PAY_GROUP

        rate, source = resolve_airfare_rate_hierarchy(
            None, None, Decimal("300"), Decimal("250")
        )
        assert rate == Decimal("250")
        assert source is RateSource.COMPANY

    def test_cap_hierarchy(self) -> None:
        assert resolve_entitlement_cap(Decimal("80"), Decimal("90"), Decimal("100")) == Decimal(
            "80"
        )
        assert resolve_entitlement_cap(None, Decimal("90"), Decimal("100")) == Decimal("90")


class TestAllocationScenarios:
    """Scenario detection and entitlement math."""

    def test_new_joinee_scenario(self) -> None:
        result = calculate_allocation_entitlement(
            as_of_date=date(2026, 3, 21),
            date_of_joining=date(2026, 3, 1),
            last_ticket_date=None,
            opening_balance_days=Decimal("0"),
            opening_balance_amount=Decimal("0"),
            airfare_rate=POLICY_150,
            rate_source=RateSource.PAY_GROUP,
            max_entitlement_cap_rate=None,
        )
        assert result.scenario is AllocationScenario.NEW_JOINEE
        assert result.accrual_start == date(2026, 3, 1)
        assert result.final_entitlement_amount >= Decimal("0")

    def test_previous_ticket_scenario(self) -> None:
        result = calculate_allocation_entitlement(
            as_of_date=date(2026, 1, 11),
            date_of_joining=date(2020, 1, 1),
            last_ticket_date=date(2026, 1, 1),
            opening_balance_days=Decimal("20"),
            opening_balance_amount=Decimal("50"),
            airfare_rate=POLICY_150,
            rate_source=RateSource.EMPLOYEE,
            max_entitlement_cap_rate=None,
        )
        assert result.scenario is AllocationScenario.PREVIOUS_TICKET
        assert result.accrual_start == date(2026, 1, 2)

    def test_opening_balance_accrual_scenario(self) -> None:
        result = calculate_allocation_entitlement(
            as_of_date=date(2026, 1, 11),
            date_of_joining=date(2025, 6, 1),
            last_ticket_date=None,
            opening_balance_days=Decimal("20"),
            opening_balance_amount=Decimal("40"),
            airfare_rate=POLICY_150,
            rate_source=RateSource.GLOBAL,
            max_entitlement_cap_rate=None,
        )
        assert result.scenario is AllocationScenario.OPENING_BALANCE_ACCRUAL

    def test_max_payout_cap_enforced(self) -> None:
        result = calculate_allocation_entitlement(
            as_of_date=date(2026, 12, 31),
            date_of_joining=date(2020, 1, 1),
            last_ticket_date=None,
            opening_balance_days=Decimal("60"),
            opening_balance_amount=Decimal("200"),
            airfare_rate=POLICY_150,
            rate_source=RateSource.GLOBAL,
            max_entitlement_cap_rate=None,
        )
        assert result.final_entitlement_amount <= POLICY_150

    def test_employee_cap_limits_final_entitlement(self) -> None:
        result = calculate_allocation_entitlement(
            as_of_date=date(2026, 6, 30),
            date_of_joining=date(2020, 1, 1),
            last_ticket_date=None,
            opening_balance_days=Decimal("0"),
            opening_balance_amount=Decimal("0"),
            airfare_rate=POLICY_150,
            rate_source=RateSource.GLOBAL,
            max_entitlement_cap_rate=Decimal("25"),
        )
        assert result.final_entitlement_amount <= Decimal("25")

    def test_fn_atlas_airfare_amount_matches_formula(self) -> None:
        assert fn_atlas_airfare_amount(Decimal("30"), POLICY_150) == Decimal("75.00")
        assert fn_atlas_airfare_amount(Decimal("60"), POLICY_150) == Decimal("150.00")


class TestExcessSettlement:
    """Excess ticket handling invariants."""

    def test_no_excess_company_pays_full_ticket(self) -> None:
        result = settle_excess_ticket(
            Decimal("100"), Decimal("150"), ExcessSettlementOption.COMPANY_PAID
        )
        assert result.excess_cost == Decimal("0")
        assert result.company_payout == Decimal("100")
        assert result.employee_payable == Decimal("0")
        assert ticket_drawn_amount(
            Decimal("100"), Decimal("150"), ExcessSettlementOption.COMPANY_PAID
        ) == Decimal("0")

    def test_company_paid_above_pot_no_draw_excess_zero(self) -> None:
        """Fully company paid: Excess 0, pot not deducted, company pays full fare."""
        result = settle_excess_ticket(
            Decimal("100"), Decimal("67.710"), ExcessSettlementOption.COMPANY_PAID
        )
        assert result.excess_cost == Decimal("0")
        assert result.company_payout == Decimal("100")
        assert result.employee_payable == Decimal("0")
        assert ticket_drawn_amount(
            Decimal("100"), Decimal("67.710"), ExcessSettlementOption.COMPANY_PAID
        ) == Decimal("0")

    def test_self_paid_excess(self) -> None:
        result = settle_excess_ticket(
            Decimal("200"), Decimal("150"), ExcessSettlementOption.SELF_PAID
        )
        assert result.excess_cost == Decimal("0")
        assert result.company_payout == Decimal("0")
        assert result.employee_payable == Decimal("50")
        assert ticket_drawn_amount(
            Decimal("200"), Decimal("150"), ExcessSettlementOption.SELF_PAID
        ) == Decimal("150")

    def test_self_paid_ticket_150_balance_67_710(self) -> None:
        """Ticket 150 / balance 67.710 → emp 82.290, company 0, excess 0."""
        fare = Decimal("150.000")
        pot = Decimal("67.710")
        result = settle_excess_ticket(fare, pot, ExcessSettlementOption.SELF_PAID)
        assert result.excess_cost == Decimal("0")
        assert result.company_payout == Decimal("0")
        assert result.employee_payable == Decimal("82.290")
        assert ticket_drawn_amount(fare, pot, ExcessSettlementOption.SELF_PAID) == pot

    def test_loan_excess_requires_tenure(self) -> None:
        with pytest.raises(ValidationError, match="tenure"):
            settle_excess_ticket(
                Decimal("200"), Decimal("150"), ExcessSettlementOption.LOAN
            )

    def test_entitlement_amount_company_tops_up_shortfall(self) -> None:
        """Pot first; company_payout = top-up only; employee pays 0; Excess 0."""
        result = settle_excess_ticket(
            Decimal("150"), Decimal("67.710"), ExcessSettlementOption.ENTITLEMENT_AMOUNT
        )
        assert result.excess_cost == Decimal("0")
        assert result.company_payout == Decimal("82.290")
        assert result.employee_payable == Decimal("0")
        assert result.option is ExcessSettlementOption.ENTITLEMENT_AMOUNT
        assert result.loan_principal is None
        assert ticket_drawn_amount(
            Decimal("150"), Decimal("67.710"), ExcessSettlementOption.ENTITLEMENT_AMOUNT
        ) == Decimal("67.710")

    def test_entitlement_amount_blocked_when_zero_balance(self) -> None:
        with pytest.raises(ValidationError, match="positive entitlement"):
            settle_excess_ticket(
                Decimal("200"), Decimal("0"), ExcessSettlementOption.ENTITLEMENT_AMOUNT
            )

    def test_loan_excess_computes_emi(self) -> None:
        result = settle_excess_ticket(
            Decimal("200"), Decimal("150"), ExcessSettlementOption.LOAN, tenure_months=12
        )
        assert result.excess_cost == Decimal("50")  # Loan KPI = fare − pot
        assert result.company_payout == Decimal("0")
        assert result.employee_payable == Decimal("0")  # no cash
        assert result.loan_principal == Decimal("50")
        assert result.emi == Decimal("4.17")
        assert result.loan_status == "Active"
        assert result.option is ExcessSettlementOption.CONVERT_TO_LOAN

    def test_make_loan_ticket_150_balance_67_710(self) -> None:
        """Ticket 150 / pot 67.710 → company 0, emp 0, Loan 82.290, drawn 67.710."""
        fare = Decimal("150.000")
        pot = Decimal("67.710")
        result = settle_excess_ticket(
            fare, pot, ExcessSettlementOption.CONVERT_TO_LOAN, tenure_months=6
        )
        assert result.excess_cost == Decimal("82.290")  # Settlement Loan
        assert result.company_payout == Decimal("0")
        assert result.employee_payable == Decimal("0")
        assert result.loan_principal == Decimal("82.290")
        assert result.option is ExcessSettlementOption.CONVERT_TO_LOAN
        assert ticket_drawn_amount(fare, pot, ExcessSettlementOption.CONVERT_TO_LOAN) == pot

    def test_make_loan_within_balance_no_principal(self) -> None:
        """Fare ≤ pot: company 0, employee 0, excess 0, loan None, draw = fare."""
        fare = Decimal("50.000")
        pot = Decimal("67.710")
        result = settle_excess_ticket(
            fare, pot, ExcessSettlementOption.CONVERT_TO_LOAN, tenure_months=6
        )
        assert result.excess_cost == Decimal("0")
        assert result.company_payout == Decimal("0")
        assert result.employee_payable == Decimal("0")
        assert result.loan_principal is None
        assert ticket_drawn_amount(fare, pot, ExcessSettlementOption.CONVERT_TO_LOAN) == fare

    def test_self_paid_drawn_plus_employee_equals_ticket(self) -> None:
        ticket = Decimal("500")
        entitlement = Decimal("350")
        result = settle_excess_ticket(
            ticket, entitlement, ExcessSettlementOption.SELF_PAID
        )
        drawn = ticket_drawn_amount(ticket, entitlement, ExcessSettlementOption.SELF_PAID)
        assert result.company_payout == Decimal("0")
        assert drawn + result.employee_payable == ticket

    def test_full_self_paid_employee_pays_whole_ticket_within_entitlement(self) -> None:
        result = settle_excess_ticket(
            Decimal("100"), Decimal("150"), ExcessSettlementOption.SELF_PAID_FULL
        )
        assert result.option is ExcessSettlementOption.SELF_PAID_FULL
        assert result.company_payout == Decimal("0")
        assert result.employee_payable == Decimal("100")
        assert result.excess_cost == Decimal("0")
        assert ticket_drawn_amount(
            Decimal("100"), Decimal("150"), ExcessSettlementOption.SELF_PAID_FULL
        ) == Decimal("0")
        assert ticket_drawn_amount(Decimal("100"), Decimal("150")) == Decimal("100")

    def test_full_self_paid_above_pot_excess_is_zero(self) -> None:
        """Employee pays full fare — no recoverable excess, pot untouched."""
        result = settle_excess_ticket(
            Decimal("150"), Decimal("67.710"), ExcessSettlementOption.SELF_PAID_FULL
        )
        assert result.excess_cost == Decimal("0")
        assert result.company_payout == Decimal("0")
        assert result.employee_payable == Decimal("150")
        assert ticket_drawn_amount(
            Decimal("150"), Decimal("67.710"), ExcessSettlementOption.SELF_PAID_FULL
        ) == Decimal("0")


class TestModernContinuousJoiningDate:
    """Industry hire-date anniversary cycle (Workday / SF / GCC continuous)."""

    def test_anniversary_window_and_accrual_start(self) -> None:
        from airfare_management.domain.services import _anniversary_window

        assert _anniversary_window(date(2020, 4, 16), date(2026, 9, 6)) == date(2026, 4, 16)
        assert _anniversary_window(date(2020, 4, 16), date(2026, 3, 1)) == date(2025, 4, 16)

    def test_joining_cycle_ignores_pre_anniversary_ticket(self) -> None:
        policy = AllocationPolicy(cycle_reset_basis="joining_date")
        result = calculate_allocation_entitlement(
            as_of_date=date(2026, 9, 6),
            date_of_joining=date(2020, 4, 16),
            last_ticket_date=date(2026, 2, 1),  # before anniversary → cleared
            opening_balance_days=Decimal("0"),
            opening_balance_amount=Decimal("0"),
            airfare_rate=POLICY_150,
            rate_source=RateSource.GLOBAL,
            max_entitlement_cap_rate=None,
            policy=policy,
        )
        assert result.last_ticket_date is None
        assert result.accrual_start == date(2026, 4, 16)
        assert result.scenario is AllocationScenario.OPENING_BALANCE_ACCRUAL
        assert any("joining anniversary" in n for n in result.policy_notes)
        assert result.final_entitlement_amount > 0

    def test_joining_post_ticket_window_after_anniversary(self) -> None:
        policy = AllocationPolicy(cycle_reset_basis="joining_date")
        result = calculate_allocation_entitlement(
            as_of_date=date(2026, 9, 6),
            date_of_joining=date(2020, 4, 16),
            last_ticket_date=date(2026, 5, 1),
            opening_balance_days=Decimal("10"),
            opening_balance_amount=Decimal("25"),
            airfare_rate=POLICY_150,
            rate_source=RateSource.GLOBAL,
            max_entitlement_cap_rate=None,
            current_year_spending=Decimal("0"),
            policy=policy,
        )
        assert result.last_ticket_date == date(2026, 5, 1)
        assert result.accrual_start == date(2026, 5, 2)
        assert result.scenario is AllocationScenario.PREVIOUS_TICKET
        assert result.opening_balance_amount == Decimal("25")  # display
        assert any("Post-ticket" in n for n in result.policy_notes)

    def test_default_policy_uses_calendar_airfare_year(self) -> None:
        result = calculate_allocation_entitlement(
            as_of_date=date(2026, 9, 6),
            date_of_joining=date(2020, 4, 16),
            last_ticket_date=None,
            opening_balance_days=Decimal("0"),
            opening_balance_amount=Decimal("0"),
            airfare_rate=POLICY_150,
            rate_source=RateSource.GLOBAL,
            max_entitlement_cap_rate=None,
        )
        assert result.accrual_start == date(2026, 1, 1)
        assert result.policy_notes == ()

    def test_naveen_style_prior_ticket_in_calendar_year_is_seen(self) -> None:
        """Join anniversary mid-year must not hide a Jan ticket under calendar mode."""
        policy = AllocationPolicy(cycle_reset_basis="calendar")
        result = calculate_allocation_entitlement(
            as_of_date=date(2026, 9, 7),
            date_of_joining=date(2009, 7, 30),
            last_ticket_date=date(2026, 1, 1),
            opening_balance_days=Decimal("30"),
            opening_balance_amount=Decimal("75"),
            airfare_rate=POLICY_150,
            rate_source=RateSource.GLOBAL,
            max_entitlement_cap_rate=None,
            current_year_spending=Decimal("0"),
            ytd_spending=Decimal("75.21"),
            policy=policy,
        )
        assert result.last_ticket_date == date(2026, 1, 1)
        assert result.accrual_start == date(2026, 1, 2)
        assert result.scenario is AllocationScenario.PREVIOUS_TICKET
        # Ledger: opening 75 + Jan 1 accrual 0.21 + post-ticket 51.25 − drawn 75.21
        assert result.final_entitlement_amount == Decimal("51.25")

    def test_monthly_accrual_counts_completed_months_across_previous_ticket(self) -> None:
        """A ticket mid-month must not drop the partial months either side of it."""
        policy = AllocationPolicy(cycle_reset_basis="calendar", accrual_frequency="monthly")
        result = calculate_allocation_entitlement(
            as_of_date=date(2026, 3, 30),
            date_of_joining=date(2020, 1, 1),
            last_ticket_date=date(2026, 2, 15),
            opening_balance_days=Decimal("0"),
            opening_balance_amount=Decimal("0"),
            airfare_rate=POLICY_150,
            rate_source=RateSource.GLOBAL,
            max_entitlement_cap_rate=None,
            current_year_spending=Decimal("0"),
            ytd_spending=Decimal("6.25"),
            policy=policy,
        )
        # 90 working days = 3 completed months x 2.5 days x 2.50 BHD = 18.75 earned;
        # the 15 Feb ticket drew 6.25 (1 month). Per-window flooring gave only 2 months.
        assert result.final_entitlement_amount == Decimal("12.50")

    def test_balance_never_shows_more_than_the_maximum_days(self) -> None:
        """60 opening days + half a year earned is still a 60-day balance."""
        result = calculate_allocation_entitlement(
            as_of_date=date(2026, 6, 30),
            date_of_joining=date(2015, 9, 25),
            last_ticket_date=None,
            opening_balance_days=Decimal("60"),
            opening_balance_amount=Decimal("0"),
            airfare_rate=POLICY_150,
            rate_source=RateSource.GLOBAL,
            max_entitlement_cap_rate=Decimal("300"),
            policy=AllocationPolicy(cycle_reset_basis="calendar", max_balance_days=60),
        )
        assert result.total_entitlement_days == Decimal("60")
        assert result.calculated_entitlement_amount == Decimal("150.00")
        assert result.final_entitlement_amount == Decimal("150.00")
