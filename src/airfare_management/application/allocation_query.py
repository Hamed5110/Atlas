"""Database-side inputs for the allocation entitlement engine.

One builder feeds allocation preview, issue, print, the ESS dashboard and (under the
rolling method) the Airfare Payable report, so every screen reads the same balance.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from airfare_management.application.contracts import PreviewAllocation
from airfare_management.domain.models import DomainError
from airfare_management.domain.services import (
    AIRFARE_CYCLE_DAYS,
    ENTITLEMENT_METHOD_CALENDAR,
    ENTITLEMENT_METHOD_ROLLING,
    ExcessSettlementOption,
    PolicySettings,
    RollingOpeningBalance,
    RollingTicket,
    _anniversary_window,
)
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.policy import (
    global_max_payout,
    load_policy,
    to_allocation_policy,
)
from airfare_management.infrastructure.schema import (
    CompanyRow,
    EntitlementRateRow,
    OpeningBalanceRow,
    PreferenceRow,
    TicketRow,
)

# Issue lands as submitted; draft/submitted already reserve the pot (brain + S11).
DRAWN_TICKET_STATUSES = ("draft", "submitted", "approved", "paid")
# Rolling counts every live ticket so a pending draft cannot be booked twice.
ROLLING_TICKET_STATUSES = ("draft", "submitted", "approved", "paid")


def _as_decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    return Decimal(str(value))


def effective_rate_row(
    session: Session, scope_type: str, scope_id: str, as_of: date
) -> EntitlementRateRow | None:
    """Latest rate row for a scope that is effective on ``as_of``."""
    rows = session.scalars(
        select(EntitlementRateRow)
        .where(
            EntitlementRateRow.deleted_at.is_(None),
            EntitlementRateRow.scope_type == scope_type,
            EntitlementRateRow.scope_id == scope_id,
            EntitlementRateRow.effective_from <= as_of,
        )
        .order_by(EntitlementRateRow.effective_from.desc())
    )
    for row in rows:
        if row.effective_to is None or row.effective_to >= as_of:
            return row
    return None


def global_preference_decimal(session: Session, key: str) -> Decimal | None:
    """Global-scope preference value as a Decimal, or None when unset."""
    item = session.scalar(
        select(PreferenceRow).where(
            PreferenceRow.scope_type == "global",
            PreferenceRow.scope_id == "",
            PreferenceRow.preference_key == key,
            PreferenceRow.deleted_at.is_(None),
        )
    )
    return _as_decimal(None if item is None else item.value)


def load_rolling_inputs(
    session: Session, employee_id: UUID, as_of_date: date
) -> tuple[RollingOpeningBalance | None, tuple[RollingTicket, ...]]:
    """Latest opening statement on or before ``as_of_date`` and every drawing ticket."""
    statement = session.scalar(
        select(OpeningBalanceRow)
        .where(
            OpeningBalanceRow.employee_id == employee_id,
            OpeningBalanceRow.deleted_at.is_(None),
            OpeningBalanceRow.balance_year <= as_of_date.year,
        )
        .order_by(OpeningBalanceRow.balance_year.desc())
        .limit(1)
    )
    opening = None
    if statement is not None:
        opening = RollingOpeningBalance(
            balance_year=statement.balance_year,
            opening_days=Decimal(str(statement.opening_days or 0)),
            paid_days=Decimal(str(statement.paid_days or 0)),
            opening_amount=Decimal(str(statement.opening_amount or 0)),
        )
    tickets = tuple(
        RollingTicket(
            travel_date=row.travel_date,
            drawn_amount=Decimal(str(row.entitlement)),
            daily_rate=None if row.daily_rate is None else Decimal(str(row.daily_rate)),
            reference=row.ticket_code or "",
        )
        for row in session.scalars(
            select(TicketRow)
            .where(
                TicketRow.employee_id == employee_id,
                TicketRow.deleted_at.is_(None),
                TicketRow.status.in_(ROLLING_TICKET_STATUSES),
                TicketRow.travel_date <= as_of_date,
                TicketRow.entitlement > 0,
                TicketRow.excess_handling.notin_(
                    ("employee_full", "SELF_PAID_FULL", "EMPLOYEE_FULL", "COMPANY_PAID")
                ),
            )
            .order_by(TicketRow.travel_date, TicketRow.created_at)
        )
    )
    return opening, tickets


def build_allocation_query(
    session: Session,
    *,
    employee_id: UUID | None,
    as_of_date: date,
    date_of_joining: date | None = None,
    last_ticket_date: date | None = None,
    opening_balance_days: Decimal | None = None,
    opening_balance_amount: Decimal | None = None,
    employee_custom_rate: Decimal | None = None,
    pay_group_rate: Decimal | None = None,
    global_company_preference_rate: Decimal | None = None,
    global_company_preference_days: Decimal | None = None,
    max_entitlement_cap_rate: Decimal | None = None,
    requested_ticket_amount: Decimal | None = None,
    excess_option: ExcessSettlementOption | None = None,
    tenure_months: int | None = None,
    emi_amount: Decimal | None = None,
    settings: PolicySettings | None = None,
) -> PreviewAllocation:
    """Resolve rates, caps, opening balance and ticket history for one employee."""
    joining = date_of_joining
    last_ticket = last_ticket_date
    opening_days = opening_balance_days if opening_balance_days is not None else Decimal("0")
    opening_amount = (
        opening_balance_amount if opening_balance_amount is not None else Decimal("0")
    )
    custom_rate = employee_custom_rate
    group_rate = pay_group_rate
    global_rate = global_company_preference_rate
    global_days = global_company_preference_days
    employee_cap = max_entitlement_cap_rate
    group_cap: Decimal | None = None
    company_rate: Decimal | None = None
    company_cap: Decimal | None = None
    global_cap: Decimal | None = None
    paid_days = Decimal("0")
    ytd_spending = Decimal("0")
    ytd_paid_days = Decimal("0")
    spending_for_calc = Decimal("0")
    policy_resolved = False
    rolling_opening: RollingOpeningBalance | None = None
    rolling_tickets: tuple[RollingTicket, ...] | None = None
    # Load cycle policy first so ticket/opening windows match continuous vs calendar.
    settings = settings or load_policy(session)
    go_live = settings.rolling_start_date
    if (
        settings.entitlement_method == ENTITLEMENT_METHOD_ROLLING
        and go_live is not None
        and as_of_date < go_live
    ):
        settings = replace(settings, entitlement_method=ENTITLEMENT_METHOD_CALENDAR)
    alloc_policy = to_allocation_policy(settings)
    rolling = alloc_policy.entitlement_method == ENTITLEMENT_METHOD_ROLLING
    if employee_id is not None:
        employee = session.scalar(
            select(EmployeeRow).where(
                EmployeeRow.id == employee_id, EmployeeRow.deleted_at.is_(None)
            )
        )
        if employee is None:
            raise DomainError("not_found", "Employee not found.")
        joining = joining or employee.join_date
        if joining is None:
            raise DomainError("join_date_required", "Date of joining is required.")
        if rolling:
            rolling_opening, rolling_tickets = load_rolling_inputs(
                session, employee_id, as_of_date
            )
            # HR's imported opening balance is the source of truth; without one the
            # go-live year starts from zero on 1 January, so accrual counts from then.
            if go_live is not None and joining <= go_live and rolling_opening is None:
                rolling_opening = RollingOpeningBalance(
                    balance_year=go_live.year,
                    opening_days=Decimal("0"),
                    label=f"No opening balance ({go_live.year})",
                )
            if opening_balance_days is not None or opening_balance_amount is not None:
                base = rolling_opening or RollingOpeningBalance(as_of_date.year, Decimal("0"))
                rolling_opening = replace(
                    base,
                    opening_days=(
                        opening_balance_days
                        if opening_balance_days is not None
                        else base.opening_days
                    ),
                    opening_amount=(
                        opening_balance_amount
                        if opening_balance_amount is not None
                        else base.opening_amount
                    ),
                )
            if rolling_opening is not None:
                opening_days = rolling_opening.opening_days
                opening_amount = rolling_opening.opening_amount
                paid_days = rolling_opening.paid_days
        else:
            (
                last_ticket,
                opening_days,
                opening_amount,
                paid_days,
                ytd_spending,
                spending_for_calc,
            ) = _calendar_history(
                session,
                employee_id=employee_id,
                as_of_date=as_of_date,
                joining=joining,
                cycle_reset_basis=alloc_policy.cycle_reset_basis,
                last_ticket=last_ticket,
                opening_balance_days=opening_balance_days,
                opening_balance_amount=opening_balance_amount,
                opening_days=opening_days,
                opening_amount=opening_amount,
            )
            ytd_paid_days = paid_days
        employee_policy = effective_rate_row(
            session, "employee", str(employee_id), as_of_date
        ) or effective_rate_row(session, "employee", employee.code, as_of_date)
        group_row = None
        if employee.pay_group:
            group_row = effective_rate_row(session, "pay_group", employee.pay_group, as_of_date)
        company_row = None
        if employee.company_id:
            company_row = effective_rate_row(
                session, "company", str(employee.company_id), as_of_date
            )
            company = session.get(CompanyRow, str(employee.company_id))
            if company_row is None and company is not None:
                company_row = effective_rate_row(session, "company", company.code, as_of_date)
        global_row = effective_rate_row(session, "global", "", as_of_date)
        # ATLAS: AirfarePolicyRates.MaxPayoutAmount overwrites Employees.MaximumPayout.
        # Employees.CurrentAirfareRate is a stored leftover, not the policy rate.
        if custom_rate is None and employee_policy is not None:
            custom_rate = employee_policy.amount
        if group_rate is None and group_row is not None:
            group_rate = group_row.amount
        company_rate = company_row.amount if company_row is not None else None
        if global_rate is None and global_row is not None:
            global_rate = global_row.amount
        if employee_policy is not None:
            if employee_cap is None:
                employee_cap = employee_policy.cap_amount
        elif group_row is not None:
            group_cap = group_row.cap_amount
        elif company_row is not None:
            company_cap = company_row.cap_amount
        elif global_row is not None:
            global_cap = global_row.cap_amount
        else:
            if custom_rate is None:
                custom_rate = employee.custom_airfare_rate
            if employee_cap is None:
                employee_cap = employee.max_entitlement_cap_rate
        policy_resolved = (
            employee_policy is not None
            or group_row is not None
            or company_row is not None
            or global_row is not None
        )
    if global_rate is None:
        if rolling:
            global_rate = global_max_payout(session)
        else:
            global_rate = global_preference_decimal(
                session, "airfare_rate"
            ) or global_preference_decimal(session, "global_company_preference_rate")
    if global_days is None:
        global_days = (
            global_preference_decimal(session, "airfare_rate_days")
            or global_preference_decimal(session, "global_company_preference_days")
            or AIRFARE_CYCLE_DAYS
        )
    if global_days in {Decimal("365"), Decimal("365.0")}:
        global_days = AIRFARE_CYCLE_DAYS
    if global_cap is None and not policy_resolved:
        global_cap = global_preference_decimal(session, "max_entitlement_cap_rate")
    if joining is None:
        raise DomainError("join_date_required", "Date of joining is required.")
    return PreviewAllocation(
        as_of_date=as_of_date,
        date_of_joining=joining,
        last_ticket_date=last_ticket,
        opening_balance_days=opening_days,
        opening_balance_amount=opening_amount,
        employee_custom_rate=custom_rate,
        pay_group_rate=group_rate,
        global_company_preference_rate=global_rate,
        global_rate_days=global_days,
        company_rate=company_rate,
        employee_cap=employee_cap,
        pay_group_cap=group_cap,
        company_cap=company_cap,
        global_cap=global_cap,
        requested_ticket_amount=requested_ticket_amount,
        excess_option=excess_option,
        tenure_months=tenure_months,
        emi_amount=emi_amount,
        paid_days=paid_days,
        current_year_spending=spending_for_calc,
        ytd_paid_days=ytd_paid_days,
        ytd_spending=ytd_spending,
        policy=alloc_policy,
        rolling_opening=rolling_opening,
        rolling_tickets=rolling_tickets,
    )


def _calendar_history(
    session: Session,
    *,
    employee_id: UUID,
    as_of_date: date,
    joining: date,
    cycle_reset_basis: str,
    last_ticket: date | None,
    opening_balance_days: Decimal | None,
    opening_balance_amount: Decimal | None,
    opening_days: Decimal,
    opening_amount: Decimal,
) -> tuple[date | None, Decimal, Decimal, Decimal, Decimal, Decimal]:
    """Legacy calendar cycle: last ticket, cycle opening and cycle spend."""
    paid_days = Decimal("0")
    # Modern continuous (HCM industry): hire-date anniversary window.
    # Calendar: classic ATLAS Jan 1–Dec 31 fiscal pot.
    if cycle_reset_basis == "joining_date":
        cycle_start = _anniversary_window(joining, as_of_date)
    else:
        cycle_start = date(as_of_date.year, 1, 1)
    cycle_end = as_of_date
    if last_ticket is None:
        last_ticket = session.scalar(
            select(func.max(TicketRow.travel_date)).where(
                TicketRow.employee_id == employee_id,
                TicketRow.deleted_at.is_(None),
                TicketRow.status.in_(DRAWN_TICKET_STATUSES),
                TicketRow.travel_date >= cycle_start,
                TicketRow.travel_date <= cycle_end,
                TicketRow.entitlement > 0,
            )
        )
    current_year_spending: Any = session.scalar(
        select(func.coalesce(func.sum(TicketRow.entitlement), 0)).where(
            TicketRow.employee_id == employee_id,
            TicketRow.deleted_at.is_(None),
            TicketRow.status.in_(DRAWN_TICKET_STATUSES),
            TicketRow.travel_date >= cycle_start,
            TicketRow.travel_date <= cycle_end,
            TicketRow.excess_handling.notin_(
                ("employee_full", "SELF_PAID_FULL", "EMPLOYEE_FULL", "COMPANY_PAID")
            ),
        )
    ) or Decimal("0")
    post_ticket_spending: Any = Decimal("0")
    if last_ticket is not None:
        post_ticket_spending = session.scalar(
            select(func.coalesce(func.sum(TicketRow.entitlement), 0)).where(
                TicketRow.employee_id == employee_id,
                TicketRow.deleted_at.is_(None),
                TicketRow.status.in_(DRAWN_TICKET_STATUSES),
                TicketRow.travel_date > last_ticket,
                TicketRow.travel_date <= cycle_end,
                TicketRow.excess_handling.notin_(
                    ("employee_full", "SELF_PAID_FULL", "EMPLOYEE_FULL", "COMPANY_PAID")
                ),
            )
        ) or Decimal("0")
    # Opening for this cycle: prefer cycle-start year, else as-of calendar year.
    balance = session.scalar(
        select(OpeningBalanceRow).where(
            OpeningBalanceRow.employee_id == employee_id,
            OpeningBalanceRow.balance_year == cycle_start.year,
            OpeningBalanceRow.deleted_at.is_(None),
        )
    )
    if balance is None and cycle_start.year != as_of_date.year:
        balance = session.scalar(
            select(OpeningBalanceRow).where(
                OpeningBalanceRow.employee_id == employee_id,
                OpeningBalanceRow.balance_year == as_of_date.year,
                OpeningBalanceRow.deleted_at.is_(None),
            )
        )
    if balance is not None:
        if opening_balance_days is None:
            opening_days = balance.opening_days
        if opening_balance_amount is None:
            opening_amount = balance.opening_amount
        paid_days = balance.paid_days
    ytd_spending = Decimal(str(current_year_spending))
    spending_for_calc = (
        Decimal(str(post_ticket_spending)) if last_ticket is not None else ytd_spending
    )
    return last_ticket, opening_days, opening_amount, paid_days, ytd_spending, spending_for_calc
