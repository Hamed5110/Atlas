"""Rolling entitlement: one continuous days balance capped by Settings, no year-end reset."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from airfare_management.domain.models import ValidationError
from airfare_management.domain.services import (
    ENTITLEMENT_METHOD_ROLLING,
    AllocationEntitlementResult,
    AllocationScenario,
    RateSource,
    RollingOpeningBalance,
    RollingTicket,
    calculate_rolling_entitlement,
    rolling_day_serial,
)

RATE = Decimal("150")


def _calc(
    *,
    as_of: date,
    join: date = date(2020, 1, 1),
    opening: RollingOpeningBalance | None = None,
    tickets: tuple[RollingTicket, ...] = (),
    rate: Decimal = RATE,
    cap_days: int = 60,
) -> AllocationEntitlementResult:
    return calculate_rolling_entitlement(
        as_of_date=as_of,
        date_of_joining=join,
        opening=opening,
        tickets=tickets,
        airfare_rate=rate,
        rate_source=RateSource.GLOBAL,
        max_entitlement_cap_rate=None,
        max_balance_days=cap_days,
    )


def test_day_serial_treats_month_ends_as_day_30() -> None:
    """Month ends count as day 30 and year end accrues one night."""
    assert rolling_day_serial(date(2026, 1, 31)) == rolling_day_serial(date(2026, 1, 30))
    assert rolling_day_serial(date(2026, 2, 28)) == rolling_day_serial(date(2026, 1, 30)) + 30
    assert rolling_day_serial(date(2027, 1, 1)) - rolling_day_serial(date(2026, 12, 31)) == 1


def test_sixty_day_opening_stays_valid_and_capped_for_a_full_year() -> None:
    """A 60-day opening on 1 Jan stays at 60 through the next year without accruing."""
    opening = RollingOpeningBalance(2026, Decimal("60"))
    for as_of in (date(2026, 1, 1), date(2026, 6, 15), date(2027, 1, 1), date(2028, 3, 1)):
        result = _calc(as_of=as_of, opening=opening)
        assert result.total_entitlement_days == Decimal("60"), as_of
        assert result.final_entitlement_amount == Decimal("150.00"), as_of
        assert result.entitlement_method == ENTITLEMENT_METHOD_ROLLING


def test_opening_above_cap_does_not_carry_over() -> None:
    """Opening days above the cap are dropped."""
    result = _calc(as_of=date(2026, 1, 1), opening=RollingOpeningBalance(2026, Decimal("90")))
    assert result.total_entitlement_days == Decimal("60")
    assert any("capped at 60" in note for note in result.policy_notes)


def test_opening_paid_days_reduce_the_starting_balance() -> None:
    """Paid days on the statement come off the opening balance."""
    opening = RollingOpeningBalance(2026, Decimal("60"), paid_days=Decimal("20"))
    result = _calc(as_of=date(2026, 1, 30), opening=opening)
    assert result.total_entitlement_days == Decimal("42.5")


def test_partial_use_keeps_leftover_and_restarts_accrual_after_travel() -> None:
    """Partial use keeps the remainder and accrual restarts after the travel date."""
    opening = RollingOpeningBalance(2026, Decimal("60"))
    ticket = RollingTicket(date(2026, 3, 1), Decimal("75"), reference="TKT-1")
    result = _calc(as_of=date(2026, 9, 1), opening=opening, tickets=(ticket,))
    # 30 days drawn of 60, 30 kept; 180 service days since 1 Mar earn 15 days.
    assert result.opening_balance_days == Decimal("30")
    assert result.accrued_days == Decimal("15")
    assert result.total_entitlement_days == Decimal("45")
    assert result.final_entitlement_amount == Decimal("112.50")
    assert result.last_ticket_date == date(2026, 3, 1)
    assert result.accrual_start == date(2026, 3, 2)
    assert result.scenario == AllocationScenario.PREVIOUS_TICKET


def test_full_use_resets_to_zero_from_ticket_date() -> None:
    """Using the full balance resets it to zero from the travel date."""
    opening = RollingOpeningBalance(2026, Decimal("60"))
    ticket = RollingTicket(date(2026, 4, 1), Decimal("150"))
    result = _calc(as_of=date(2026, 5, 1), opening=opening, tickets=(ticket,))
    assert result.opening_balance_days == Decimal("0")
    assert result.total_entitlement_days == Decimal("2.5")
    assert result.final_entitlement_amount == Decimal("6.25")


def test_no_year_end_reset_balance_grows_across_years_until_cap() -> None:
    """The balance carries across years until it reaches the cap."""
    first_year = _calc(as_of=date(2026, 12, 30), join=date(2026, 1, 1))
    assert first_year.total_entitlement_days == Decimal("30")
    assert first_year.final_entitlement_amount == Decimal("75.00")
    second_year = _calc(as_of=date(2027, 12, 30), join=date(2026, 1, 1))
    assert second_year.total_entitlement_days == Decimal("60")
    third_year = _calc(as_of=date(2028, 12, 30), join=date(2026, 1, 1))
    assert third_year.total_entitlement_days == Decimal("60")
    assert third_year.final_entitlement_amount == Decimal("150.00")


def test_max_payout_and_cap_days_come_from_settings() -> None:
    """Max payout and cap days are inputs, not constants."""
    opening = RollingOpeningBalance(2026, Decimal("60"))
    richer = _calc(as_of=date(2026, 2, 1), opening=opening, rate=Decimal("200"))
    assert richer.final_entitlement_amount == Decimal("200.00")
    wider = _calc(
        as_of=date(2026, 1, 30), opening=RollingOpeningBalance(2026, Decimal("80")), cap_days=90
    )
    assert wider.total_entitlement_days == Decimal("82.5")
    assert wider.daily_rate == Decimal("150") / Decimal("90")


def test_tickets_before_the_opening_statement_are_ignored() -> None:
    """Tickets before the opening statement are already reflected in it."""
    opening = RollingOpeningBalance(2026, Decimal("40"))
    old_ticket = RollingTicket(date(2025, 6, 1), Decimal("150"))
    result = _calc(as_of=date(2026, 1, 30), opening=opening, tickets=(old_ticket,))
    assert result.total_entitlement_days == Decimal("42.5")
    assert result.last_ticket_date == date(2025, 6, 1)
    assert result.accrual_start == date(2026, 1, 1)
    assert result.scenario == AllocationScenario.OPENING_BALANCE_ACCRUAL


def test_ticket_on_the_statement_date_is_deducted() -> None:
    """A statement is the balance at the start of 1 January; a 1 January ticket uses it."""
    opening = RollingOpeningBalance(2026, Decimal("40"))
    new_year_ticket = RollingTicket(date(2026, 1, 1), Decimal("60"))
    result = _calc(as_of=date(2026, 1, 30), opening=opening, tickets=(new_year_ticket,))
    # 40 + 1 day earned (0.0833) - 24 drawn = 16.0833, + 29 days (2.4167) since.
    assert result.total_entitlement_days == Decimal("18.5")
    assert result.last_ticket_date == date(2026, 1, 1)


def test_dated_balance_already_includes_its_own_day() -> None:
    """A ticket on the day a dated balance was taken is inside it and not drawn again."""
    carry = RollingOpeningBalance(
        2026, Decimal("0"), opening_amount=Decimal("50"), start_date=date(2026, 11, 4)
    )
    same_day = RollingTicket(date(2026, 11, 4), Decimal("50"))
    result = _calc(as_of=date(2026, 11, 4), opening=carry, tickets=(same_day,))
    assert result.final_entitlement_amount == Decimal("50.00")


def test_future_opening_statement_is_not_used_yet() -> None:
    """An opening statement dated after the as-of date is ignored."""
    opening = RollingOpeningBalance(2027, Decimal("60"))
    result = _calc(as_of=date(2026, 12, 30), join=date(2026, 1, 1), opening=opening)
    assert result.total_entitlement_days == Decimal("30")


def test_invalid_cap_days_rejected() -> None:
    """A zero cap is rejected."""
    with pytest.raises(ValidationError):
        _calc(as_of=date(2026, 1, 1), cap_days=0)
