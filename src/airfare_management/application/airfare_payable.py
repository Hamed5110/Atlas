"""Airfare Allocation statement — same engine as Allocation → Calculate entitlement.

Each row is an as-of snapshot at ``date_to`` (Allocation as-of date), not a period
ledger with a reconciling Lapsed/Adjusted plug:

    Opening days/amount (opening_balances) + Accrued − Already paid → Balance / Entitlement

Uses ``build_allocation_query`` + ``AllocationQueryHandler`` — identical to
``POST /v1/allocations/preview``.

Variants:
  summary         — Allocation card fields (days + amounts)
  full            — detail: rates, join date, as-of, tickets taken, available funds
  exceptions      — same columns as summary, non-OK status only
  amount_balance  — focused balance sheet: opening/accrued/balance days + available funds
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from airfare_management.application.allocation_query import build_allocation_query
from airfare_management.application.contracts import AllocationQueryHandler
from airfare_management.domain.models import DomainError, ValidationError
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.policy import load_policy
from airfare_management.infrastructure.schema import TicketRow

PayableVariant = Literal["full", "summary", "exceptions", "amount_balance"]

SUMMARY_COLUMNS = (
    "Employee Code",
    "Employee Name",
    "Department",
    "Emp. Department",
    "Sub Section",
    "Nationality",
    "Opening Days",
    "Opening Amount",
    "Accrued Days",
    "Accrued Amount",
    "Already Paid Days",
    "Already Paid Amount",
    "Balance Days",
    "Closing Balance",
    "Entitlement",
    "Status",
)

DETAIL_COLUMNS = (
    "Employee Code",
    "Employee Name",
    "Department",
    "Emp. Department",
    "Sub Section",
    "Nationality",
    "As Of",
    "Join Date",
    "Per Day Rate",
    "Max Payout",
    "Rate Source",
    "Opening Days",
    "Opening Amount",
    "Accrued Days",
    "Accrued Amount",
    "Already Paid Days",
    "Already Paid Amount",
    "Balance Days",
    "Closing Balance",
    "Entitlement",
    "Tickets Taken",
    "Total Available Funds",
    "Status",
)

AMOUNT_BALANCE_COLUMNS = (
    "Employee Code",
    "Employee Name",
    "Emp. Department",
    "Sub Section",
    "Nationality",
    "Join Date",
    "Opening Days",
    "As Of",
    "Accrued Days",
    "Balance Days",
    "Total Available Funds",
)

_DRAWN_STATUSES = ("approved", "paid")
# Codes/names from Focus Soft + nationality catalog (BH / BHR / Bahraini / Bahrain).
_BAHRAINI_KEYS = frozenset(
    {"bh", "bhr", "bahraini", "bahrain", "bahrainian", "kingdom of bahrain"}
)
BahrainiMode = Literal["all", "only", "exclude"]
_PAYABLE_VARIANTS: dict[str, PayableVariant] = {
    "airfare-payable": "full",
    "airfare-payable-summary": "summary",
    "airfare-payable-exceptions": "exceptions",
    "airfare-amount-balance": "amount_balance",
}


def parse_bahraini_mode(value: bool | str | None) -> BahrainiMode:
    """Map API/UI values to all | only | exclude."""
    if value is None or value is False or value == "":
        return "all"
    if value is True:
        return "only"
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "only", "bahraini"}:
        return "only"
    if text in {"exclude", "excluding", "non_bahraini", "non-bahraini"}:
        return "exclude"
    return "all"


@dataclass(frozen=True, slots=True)
class AirfarePayableFilters:
    """Allocation as-of statement filters. Core math uses ``date_to`` / ``as_of_date``."""

    year: int | None = None
    as_of_date: date | None = None
    company_id: str | None = None
    department: str | None = None
    departments: Sequence[str] | None = None
    emp_departments: Sequence[str] | None = None
    sub_sections: Sequence[str] | None = None
    bahraini_mode: BahrainiMode = "all"
    variant: PayableVariant = "full"
    date_from: date | None = None
    date_to: date | None = None


def filters_from_report_kwargs(
    report_name: str,
    *,
    year: int | None = None,
    as_of_date: date | None = None,
    company_id: str | None = None,
    department: str | None = None,
    departments: Sequence[str] | None = None,
    emp_departments: Sequence[str] | None = None,
    sub_sections: Sequence[str] | None = None,
    bahraini: bool | str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> AirfarePayableFilters:
    """Build collector filters from report router kwargs."""
    return AirfarePayableFilters(
        year=year,
        as_of_date=as_of_date,
        company_id=company_id,
        department=department,
        departments=departments,
        emp_departments=emp_departments,
        sub_sections=sub_sections,
        bahraini_mode=parse_bahraini_mode(bahraini),
        date_from=date_from,
        date_to=date_to,
        variant=_PAYABLE_VARIANTS[report_name],
    )


def resolve_payable_period(filters: AirfarePayableFilters) -> tuple[date, date]:
    """Return (date_from echo, as_of). Core math uses as_of = date_to only."""
    if filters.date_to is not None:
        as_of = filters.date_to
    else:
        as_of_raw = filters.as_of_date or date.today()
        as_of = _clamp_as_of(as_of_raw, filters.year) if filters.year else as_of_raw
    period_from = filters.date_from or date(as_of.year, 1, 1)
    if period_from > as_of:
        raise ValidationError("invalid_period", "Period From must be on or before Period To.")
    return period_from, as_of


def _clamp_as_of(work: date, year: int) -> date:
    year_start = date(year, 1, 1)
    year_end = date(year, 12, 31)
    if work < year_start:
        return year_start
    if work > year_end:
        return year_end
    return work


def _money(value: Decimal | None) -> Decimal:
    if value is None:
        return Decimal("0.00")
    return Decimal(str(value)).quantize(Decimal("0.01"))


def _days(value: Decimal | None) -> Decimal:
    if value is None:
        return Decimal("0.0000")
    return Decimal(str(value)).quantize(Decimal("0.0001"))


def _verification_note(
    *,
    join_date: date | None,
    as_of: date,
    ticket_count: int,
    entitlement: Decimal,
    closing: Decimal,
    capped: bool,
) -> str:
    if join_date is not None and join_date > as_of:
        return "Not joined as of report date"
    if ticket_count > 0 and entitlement <= 0:
        return "Ticket processed - no entitlement remaining"
    if ticket_count > 0 and capped:
        return "Ticket processed - capped at max payout"
    if ticket_count > 0:
        return "Ticket processed - entitlement adjusted"
    if capped:
        return "Eligible - capped at max payout"
    if closing <= 0 and entitlement <= 0:
        return "No payable balance"
    return "Eligible for review"


def collect_airfare_payable(
    session: Session, filters: AirfarePayableFilters | None = None
) -> tuple[list[str], list[tuple[Any, ...]]]:
    """Return headers and rows — Allocation as-of snapshot per employee."""
    filters = filters or AirfarePayableFilters()
    _period_from, as_of = resolve_payable_period(filters)
    variant = filters.variant

    employee_query = select(EmployeeRow).where(
        EmployeeRow.deleted_at.is_(None),
        EmployeeRow.active == True,  # noqa: E712 — MSSQL rejects `IS 1` from .is_(True)
        EmployeeRow.join_date.is_not(None),
        EmployeeRow.join_date <= as_of,
    )
    if filters.company_id:
        employee_query = employee_query.where(EmployeeRow.company_id == filters.company_id)
    department_set = [d.strip().lower() for d in (filters.departments or []) if d.strip()]
    if filters.department and filters.department.strip():
        department_set.append(filters.department.strip().lower())
    if department_set:
        employee_query = employee_query.where(
            func.lower(EmployeeRow.department).in_(list(dict.fromkeys(department_set)))
        )
    emp_department_set = [d.strip().lower() for d in (filters.emp_departments or []) if d.strip()]
    if emp_department_set:
        employee_query = employee_query.where(
            func.lower(func.coalesce(EmployeeRow.emp_department, "")).in_(
                list(dict.fromkeys(emp_department_set))
            )
        )
    sub_set = [s.strip().lower() for s in (filters.sub_sections or []) if s.strip()]
    if sub_set:
        employee_query = employee_query.where(
            func.lower(EmployeeRow.sub_section).in_(list(dict.fromkeys(sub_set)))
        )
    if filters.bahraini_mode == "only":
        employee_query = employee_query.where(
            func.lower(EmployeeRow.nationality).in_(list(_BAHRAINI_KEYS))
        )
    elif filters.bahraini_mode == "exclude":
        # NULL/blank nationality is not Bahraini — keep those rows (SQL NOT IN drops NULLs).
        nat = func.lower(func.coalesce(EmployeeRow.nationality, ""))
        employee_query = employee_query.where(~nat.in_(list(_BAHRAINI_KEYS)))
    employees = list(session.scalars(employee_query.order_by(EmployeeRow.code)))

    need_ticket_counts = variant != "amount_balance"
    ticket_counts: dict[Any, int] = {}
    if need_ticket_counts and employees:
        emp_ids = [e.id for e in employees]
        for emp_id, cnt in session.execute(
            select(TicketRow.employee_id, func.count(TicketRow.id))
            .where(
                TicketRow.employee_id.in_(emp_ids),
                TicketRow.deleted_at.is_(None),
                TicketRow.status.in_(_DRAWN_STATUSES),
                TicketRow.travel_date <= as_of,
                TicketRow.entitlement > 0,
            )
            .group_by(TicketRow.employee_id)
        ):
            ticket_counts[emp_id] = int(cnt)

    handler = AllocationQueryHandler()
    policy_settings = load_policy(session)
    rows: list[tuple[Any, ...]] = []

    for employee in employees:
        try:
            preview = handler.handle(
                build_allocation_query(
                    session,
                    employee_id=employee.id,
                    as_of_date=as_of,
                    settings=policy_settings,
                )
            )
        except (DomainError, ValidationError):
            continue

        ent = preview.entitlement
        opening_days = _days(ent.opening_balance_days)
        opening_amount = _money(ent.opening_balance_amount)
        accrued_days = _days(ent.accrued_days)
        accrued_amount = _money(ent.current_year_amount)
        paid_days = _days(ent.already_paid_days)
        paid_amount = _money(ent.already_paid_amount)
        balance_days = _days(ent.total_entitlement_days)
        closing_balance = _money(ent.calculated_entitlement_amount)
        entitlement_amt = _money(ent.final_entitlement_amount)
        available_funds = _money(ent.total_available_funds)
        if closing_balance < entitlement_amt:
            closing_balance = entitlement_amt

        if variant == "amount_balance":
            rows.append(
                (
                    employee.code,
                    employee.full_name,
                    employee.emp_department or "",
                    employee.sub_section or "",
                    employee.nationality or "",
                    employee.join_date.isoformat() if employee.join_date else "",
                    opening_days,
                    as_of.isoformat(),
                    accrued_days,
                    balance_days,
                    available_funds,
                )
            )
            continue

        capped = (
            _money(ent.calculated_entitlement_amount) > entitlement_amt
            and entitlement_amt > 0
        ) or (
            ent.max_entitlement_cap_rate is not None
            and entitlement_amt >= _money(ent.max_entitlement_cap_rate)
            and closing_balance >= entitlement_amt
        )

        ticket_count = ticket_counts.get(employee.id, 0)
        note = _verification_note(
            join_date=employee.join_date,
            as_of=as_of,
            ticket_count=ticket_count,
            entitlement=entitlement_amt,
            closing=closing_balance,
            capped=bool(capped),
        )
        if variant == "exceptions" and note == "Eligible for review":
            continue

        identity = (
            employee.code,
            employee.full_name,
            employee.department or "",
            employee.emp_department or "",
            employee.sub_section or "",
            employee.nationality or "",
        )
        money_block = (
            opening_days,
            opening_amount,
            accrued_days,
            accrued_amount,
            paid_days,
            paid_amount,
            balance_days,
            closing_balance,
            entitlement_amt,
        )

        if variant in ("summary", "exceptions"):
            rows.append((*identity, *money_block, note))
            continue

        max_payout = _money(ent.max_entitlement_cap_rate or ent.airfare_rate)
        rows.append(
            (
                *identity,
                as_of.isoformat(),
                employee.join_date.isoformat() if employee.join_date else "",
                _money(ent.daily_rate),
                max_payout,
                str(ent.rate_source.value if hasattr(ent.rate_source, "value") else ent.rate_source),
                *money_block,
                ticket_count,
                available_funds,
                note,
            )
        )

    if variant == "amount_balance":
        return list(AMOUNT_BALANCE_COLUMNS), rows
    if variant in ("summary", "exceptions"):
        return list(SUMMARY_COLUMNS), rows
    return list(DETAIL_COLUMNS), rows


def airfare_payable_kpi(session: Session, filters: AirfarePayableFilters | None = None) -> Decimal:
    """Sum Closing Balance (or Total Available Funds for amount-balance)."""
    filters = filters or AirfarePayableFilters()
    columns, rows = collect_airfare_payable(session, filters)
    metric = (
        "Total Available Funds"
        if filters.variant == "amount_balance"
        else "Closing Balance"
    )
    idx = columns.index(metric)
    total = Decimal("0.00")
    for row in rows:
        total += _money(Decimal(str(row[idx])))
    return total
