"""Operational report row collectors for Excel/PDF export."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import and_, case, distinct, func, or_, select
from sqlalchemy.orm import Session

from airfare_management.api.schemas.report import ReportName
from airfare_management.application.airfare_payable import (
    airfare_payable_kpi,
    collect_airfare_payable,
    filters_from_report_kwargs,
)
from airfare_management.application.insight_reports import INSIGHT_REPORTS, collect_insight_report
from airfare_management.application.loan_terms import fallback_plan, loan_basis, plan_summary
from airfare_management.domain.models import ValidationError
from airfare_management.domain.services import ExcessSettlementOption, LoanInstallment
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.repositories import LoanRepository
from airfare_management.infrastructure.schema import (
    CommissionLineRow,
    CommissionVoucherRow,
    EntitlementRateRow,
    LeaveReturnRow,
    LoanInstallmentRow,
    LoanPaymentRow,
    LoanRow,
    OpeningBalanceRow,
    TicketRow,
)

COMMISSION_BI_GROUPS = ("employee", "month", "department", "voucher", "pay_group")

# Cap on multi-select values per dimension (BI tools cap slicer selections too).
MAX_MULTI_VALUES = 200

_BASIS_LABELS = {"emi": "Fixed EMI", "tenure": "Tenure"}

# Person-level identity block — same shape as Airfare Allocation / SAP travel registers
# (personnel number + name + org unit + sub-section / cost-center analogue).
# Department = classic department master; Emp. Department = transfer-unit master
# (Lookups → emp_departments). Two distinct org dimensions, never merged.
_EMP_IDENTITY_COLS = (
    "Employee Code",
    "Employee Name",
    "Department",
    "Emp. Department",
    "Sub Section",
)


def _emp_identity(employee: EmployeeRow) -> tuple[str, str, str, str, str]:
    return (
        employee.code or "",
        employee.full_name or "",
        employee.department or "",
        (getattr(employee, "emp_department", None) or "") or "",
        (getattr(employee, "sub_section", None) or "") or "",
    )


_PAYMENT_OPTION_LABELS = {
    "SELF_PAID": "Self paid",
    "SELF_PAID_FULL": "Self paid (full ticket)",
    "COMPANY_PAID": "Fully company paid",
    "CONVERT_TO_LOAN": "Make loan",
    "LOAN": "Make loan",
    "ENTITLEMENT_AMOUNT": "Entitlement amount",
}


def _payment_option_label(handling: str | None) -> str:
    key = (handling or "").strip().upper()
    return _PAYMENT_OPTION_LABELS.get(key, key.replace("_", " ").title() if key else "")


def _note_field(notes: str | None, label: str) -> str:
    """Pull a composed Allocation note line (``Label: value``)."""
    text = notes or ""
    prefix = f"{label}:"
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith(prefix.lower()):
            return stripped[len(prefix) :].strip()
    return ""


def _travel_one_way_status(trip_type: str | None, notes: str | None) -> tuple[str, str]:
    """Itinerary type + one-way status for Travel Summary (Perk-style).

    Returns ``(trip_type_label, one_way_status)`` where one-way status is:
    - ``Cancellation`` when final / no return
    - ``Return booked later`` when outbound now, return later
    - ``Return back ticket`` when issuing the return leg of a prior one-way
    - blank for round trip
    """
    key = (trip_type or "ROUND_TRIP").strip().upper()
    blob = (notes or "").lower()
    note_trip = _note_field(notes, "Trip type").lower()
    is_one_way = key == "ONE_WAY" or "one way" in note_trip or "one-way" in blob
    if not is_one_way:
        return "Round trip", ""
    # FINAL / no return → Cancellation (allocation one-way purpose).
    if (
        "final / no return" in blob
        or "final / no return" in note_trip
        or ("final" in blob and "no return" in blob)
        or "cancellation" in note_trip
    ):
        return "One way", "Cancellation"
    # Return leg of a prior RETURN_LATER outbound (check before "return booked later").
    if "return back ticket" in blob or "return back ticket" in note_trip:
        return "One way", "Return back ticket"
    if "return booked later" in blob or "return booked later" in note_trip:
        return "One way", "Return booked later"
    return "One way", ""


# Allocation one-way purpose → short Leave end date label (no return date on FINAL).
_ONE_WAY_PURPOSE_LEAVE_END = {
    "Cancellation": "Cancellation",
    "Return booked later": "Return booked later",
    "Return back ticket": "Return back ticket",
}


def _leave_end_or_one_way_purpose(
    leave_end: date | None, one_way_status: str
) -> str:
    """Leave end date, or one-way purpose reason when trip has no return date desk."""
    purpose = _ONE_WAY_PURPOSE_LEAVE_END.get((one_way_status or "").strip())
    if purpose:
        return purpose
    return leave_end.isoformat() if leave_end else ""


def _normalize_one_way_purpose_filter(value: str) -> str:
    """Map UI / API purpose tokens to Leave end purpose labels."""
    raw = (value or "").strip().lower().replace("-", " ").replace("_", " ")
    raw = " ".join(raw.split())
    aliases = {
        "cancellation": "Cancellation",
        "cancel": "Cancellation",
        "final": "Cancellation",
        "final no return": "Cancellation",
        "return booked later": "Return booked later",
        "return later": "Return booked later",
        "return booked late": "Return booked later",
        "return back ticket": "Return back ticket",
        "return back": "Return back ticket",
        "return ticket": "Return back ticket",
    }
    return aliases.get(raw, "")


def _one_way_purpose_filter_set(values: Sequence[str] | None) -> set[str]:
    return {
        label
        for v in (values or [])
        if (label := _normalize_one_way_purpose_filter(str(v)))
    }


_NOTES_REDACT_PREFIXES = (
    "manager whatsapp:",
    "ess request:",
    "whatsapp:",
)


def _sanitize_ticket_notes(notes: str | None) -> str:
    """Export-safe notes — drop WhatsApp numbers and ESS UUIDs (PII / internal)."""
    if not notes:
        return ""
    kept: list[str] = []
    for line in notes.splitlines():
        lower = line.strip().lower()
        if any(lower.startswith(p) for p in _NOTES_REDACT_PREFIXES):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def _ticket_scope_clauses(
    *,
    employee_ids: Sequence[str] | None,
    departments: Sequence[str] | None,
    sub_sections: Sequence[str] | None,
    emp_departments: Sequence[str] | None = None,
    company_id: str | None = None,
    company_ids: Sequence[str] | None = None,
) -> list[Any]:
    """Employee + optional company tenant filter for ticket travel reports."""
    clauses = _employee_scope_clauses(
        TicketRow.employee_id,
        employee_ids=employee_ids,
        departments=departments,
        emp_departments=emp_departments,
        sub_sections=sub_sections,
    )
    ids = [str(c).strip() for c in (company_ids or []) if str(c).strip()]
    if company_id and str(company_id).strip() and str(company_id).strip() not in ids:
        ids.append(str(company_id).strip())
    if len(ids) == 1:
        clauses.append(EmployeeRow.company_id == ids[0])
    elif ids:
        clauses.append(EmployeeRow.company_id.in_(ids))
    return clauses


def _bhd3(value: Decimal | int | float | str | None) -> Decimal:
    """Bahraini Dinar money — exactly 3 decimal places (fils), no trailing DB scale."""
    if value is None or value == "":
        return Decimal("0.000")
    return Decimal(str(value)).quantize(Decimal("0.001"))


def _allocation_ticket_fare(ticket: TicketRow) -> Decimal:
    """Ticket amount as on Airfare Allocation (actual / requested fare).

    Industry pattern (Concur / Deltek): Expense Incurred = full ticket; ceiling /
    entitlement is separate. Older ENTITLEMENT_AMOUNT issues capped ``ticket_cost``
    to the pot while keeping ``excess_cost`` from the request — recover that fare.
    """
    cost = _bhd3(ticket.ticket_cost)
    drawn = _bhd3(ticket.entitlement)
    stored_excess = _bhd3(
        ticket.excess_cost if ticket.excess_cost is not None else ticket.excess_amount
    )
    key = (ticket.excess_handling or "").strip().upper()
    if key == "ENTITLEMENT_AMOUNT" and stored_excess > 0 and cost <= drawn:
        # Historical cap: stored cost == drawn entitlement; request = cost + excess.
        return _bhd3(cost + stored_excess)
    return cost


def _settlement_option_from_handling(handling: str | None) -> ExcessSettlementOption:
    """Map stored excess_handling to the Allocation Settlement option enum."""
    key = (handling or "").strip().upper()
    if key in ("LOAN", "CONVERT_TO_LOAN"):
        return ExcessSettlementOption.CONVERT_TO_LOAN
    try:
        return ExcessSettlementOption(key)
    except ValueError:
        return ExcessSettlementOption.SELF_PAID


def _ticket_cost_pay_breakdown(ticket: TicketRow) -> dict[str, Decimal | str]:
    """Ticket Cost row — identical money desk to Allocation → Settlement.

    Uses the same ``settle_excess_ticket`` path as
    ``POST /v1/allocations/preview`` / ``AllocationQueryHandler``.

    Allocation Settlement card mapping:
      Company pays  → company_pays
      Employee pays → employee_cash (cash) or loan_amount (Make loan)
      Airfare balance deduction → from_entitlement
      Net amount → from_entitlement + company_pays
      Ticket vs entitlement → ticket_amount vs available_fund
    """
    from airfare_management.domain.services import (
        is_loan_settlement,
        settle_excess_ticket,
        ticket_drawn_amount,
    )

    ticket_amt = _allocation_ticket_fare(ticket)
    drawn = _bhd3(ticket.entitlement)
    stored_excess = _bhd3(
        ticket.excess_cost if ticket.excess_cost is not None else ticket.excess_amount
    )
    key = (ticket.excess_handling or "").strip().upper()
    option = _settlement_option_from_handling(key)
    option_label = _payment_option_label(key)
    zero = Decimal("0.000")

    # Available fund = Final_Entitlement_Amount Settlement used at issue.
    # SELF_PAID_FULL / COMPANY_PAID draw 0; recover pot from fare − stored marker.
    if option in {
        ExcessSettlementOption.SELF_PAID_FULL,
        ExcessSettlementOption.COMPANY_PAID,
    }:
        available = (
            _bhd3(ticket_amt - stored_excess)
            if ticket_amt > stored_excess
            else zero
        )
    else:
        available = drawn

    tenure = int(ticket.tenure_months) if getattr(ticket, "tenure_months", None) else 6
    try:
        settlement = settle_excess_ticket(
            ticket_amt,
            available,
            option,
            tenure_months=tenure if is_loan_settlement(option) else None,
        )
    except ValidationError:
        # e.g. ENTITLEMENT_AMOUNT with a zero pot — fall back to stored fields.
        settlement = None

    if settlement is not None:
        # Same values Allocation shows after preview (company_payout / employee_payable).
        company_pays = _bhd3(settlement.company_payout)
        excess = _bhd3(settlement.excess_cost)
        emp_payable = _bhd3(settlement.employee_payable)
        loan_principal = (
            _bhd3(settlement.loan_principal)
            if settlement.loan_principal is not None
            else zero
        )
    else:
        company_pays = _bhd3(
            ticket.company_payout if ticket.company_payout is not None else ticket.company_paid
        )
        excess = _bhd3(max(zero, ticket_amt - available))
        emp_payable = _bhd3(
            ticket.employee_payable if ticket.employee_payable is not None else zero
        )
        loan_principal = excess if is_loan_settlement(option) else zero

    # Allocation UI shortcut when no excess and not full-self: Company pays = ticket.
    # settle_excess already returns that for excess==0; keep explicit for V&V.
    needs_settlement = ticket_amt > 0 and excess > 0
    if option is ExcessSettlementOption.SELF_PAID_FULL:
        company_pays = zero
        emp_payable = ticket_amt
        # Full self-pay never settles an excess — pot is kept, employee pays fare.
        # Stored excess_cost may still hold the arithmetic gap for pot reconstruction.
        excess = zero
        needs_settlement = False
    elif option is ExcessSettlementOption.SELF_PAID:
        # Pot applied (Airfare balance deduction); employee cash = shortfall; company 0.
        company_pays = zero
        emp_payable = _bhd3(max(zero, ticket_amt - available))
        excess = zero
        needs_settlement = False
    elif is_loan_settlement(option):
        # Pot applied; shortfall = loan principal. Employee cash 0; Company 0.
        # Settlement "Loan" KPI (excess field) = fare − pot.
        company_pays = zero
        emp_payable = zero
        excess = _bhd3(max(zero, ticket_amt - available))
        loan_principal = excess
        needs_settlement = False
    elif option is ExcessSettlementOption.COMPANY_PAID:
        # Company funds full fare outside the pot — Excess 0, pot kept.
        company_pays = ticket_amt
        emp_payable = zero
        excess = zero
        needs_settlement = False
    elif option is ExcessSettlementOption.ENTITLEMENT_AMOUNT:
        # Pot first; Allocation Settlement "Company pays" = top-up (fare − pot).
        company_pays = _bhd3(max(zero, ticket_amt - available))
        emp_payable = zero
        excess = zero
        needs_settlement = False
    elif not needs_settlement:
        company_pays = ticket_amt
        emp_payable = zero

    from_entitlement = _bhd3(ticket_drawn_amount(ticket_amt, available, option))
    # Company absorbs = fare beyond pot when company funds outside entitlement.
    gap_beyond_pot = _bhd3(max(zero, ticket_amt - available))
    absorbs = (
        gap_beyond_pot
        if option
        in {
            ExcessSettlementOption.COMPANY_PAID,
            ExcessSettlementOption.ENTITLEMENT_AMOUNT,
        }
        else zero
    )

    if is_loan_settlement(option):
        loan = loan_principal if loan_principal > 0 else excess
        emp_cash = zero  # Settlement Employee pays sits in Loan amount for EMI
    else:
        loan = zero
        emp_cash = emp_payable

    # Net amount = Airfare balance deduction + Company pays (Settlement desk).
    net_amount = _bhd3(from_entitlement + company_pays)

    return {
        "ticket_amount": ticket_amt,
        "available_fund": available,
        "payment_option": option_label,
        "from_entitlement": from_entitlement,
        "company_absorbs": absorbs,
        "company_pays": company_pays,
        "net_amount": net_amount,
        "loan_amount": loan,
        "employee_cash": emp_cash,
        "excess": excess,
    }


# Desk labels — same meaning as Dashboard Leave Tracker / atlas-next/lib/leave-status.ts
_LEAVE_STATUS_LABELS: dict[str, str] = {
    "overdue": "Overdue",
    "due_back": "Due back",
    "on_leave": "On leave",
    "upcoming": "Upcoming",
    "returned": "Returned",
    "cancelled": "Employee cancel",
}


def _leave_status_label(key: str) -> str:
    return _LEAVE_STATUS_LABELS.get(key, key)


def _normalize_leave_status_filter(value: object) -> str:
    """Map filter tokens / desk labels to Leave Tracker keys (on_leave, overdue, …)."""
    raw = " ".join(str(value or "").strip().lower().replace("-", " ").replace("_", " ").split())
    aliases = {
        "employee cancel": "cancelled",
        "canceled": "cancelled",
        "cancelled": "cancelled",
        "due back today": "due_back",
        "due back": "due_back",
        "on leave": "on_leave",
        "returned": "returned",
        "overdue": "overdue",
        "upcoming": "upcoming",
    }
    if raw in aliases:
        return aliases[raw]
    return raw.replace(" ", "_")


def _leave_status_filter_set(values: Sequence[str] | None) -> set[str]:
    return {_normalize_leave_status_filter(v) for v in (values or []) if str(v).strip()}


def _ticket_leave_remaining(
    start: date | None,
    end: date | None,
    back: LeaveReturnRow | None,
    as_of: date,
    *,
    one_way_status: str | None = None,
    travel_date: date | None = None,
) -> tuple[str, int | None]:
    """Leave status key + days until due-back (leave end + 1). Returned/cancelled → closed.

    One-way **Return booked later** / **Return back ticket** without a leave window stay
    **on_leave** until Employee cancel or Mark returned (return-back ticket).
    """
    purpose = (one_way_status or "").strip()
    if back is not None:
        outcome = (getattr(back, "outcome", None) or "returned").strip().lower()
        if outcome == "cancelled":
            return ("cancelled", 0)
        return ("returned", 0)
    if start is None or end is None:
        if purpose in {"Return booked later", "Return back ticket"}:
            anchor = travel_date
            if anchor is not None and as_of < anchor:
                return ("upcoming", (anchor - as_of).days)
            return ("on_leave", None)
        return ("", None)
    due_back = end + timedelta(days=1)
    remaining = (due_back - as_of).days
    # Outbound return-booked-later never flips to due_back/overdue — wait for return-back.
    if purpose == "Return booked later":
        if as_of < start:
            return ("upcoming", remaining)
        return ("on_leave", remaining)
    if as_of < start:
        return ("upcoming", remaining)
    if as_of <= end:
        return ("on_leave", remaining)
    if as_of == due_back:
        return ("due_back", remaining)
    return ("overdue", remaining)


def _safe_plan(loan: LoanRow, base: Decimal | None = None) -> Sequence[LoanInstallment]:
    try:
        return fallback_plan(loan, base)
    except ValidationError:
        return ()


def _loan_plan_summary(
    loan: LoanRow, stored: Sequence[LoanInstallmentRow]
) -> dict[str, Any]:
    """Remaining instalments, last instalment and end date from the loan's plan."""
    outstanding = Decimal(str(loan.outstanding or 0))
    if stored and Decimal(str(stored[0].opening_balance)) >= outstanding:
        plan: Sequence[LoanInstallment | LoanInstallmentRow] = stored
    else:
        plan = _safe_plan(loan, outstanding if outstanding > 0 else loan.principal)
    return plan_summary(loan, plan)

# Report-name aliases → canonical report (shared collectors + filter spec).
REPORT_ALIASES: dict[str, str] = {
    "entitlement-balance-summary": "opening-balances",
    "booking-register": "ticket-register",
    "loan-recovery-ledger": "loan-statement",
}

# Folded into Airfare Allocation in the UI catalog; APIs kept for bookmarks.
DEPRECATED_REPORTS: frozenset[str] = frozenset({"opening-balances", "entitlements"})

# Declarative per-report filter capability map — single source of truth.
#
# Every report honors only its declared dimensions; undeclared filter params
# are accepted by the API but ignored safely (never applied), which keeps the
# contract forward-compatible. Multi-select dimensions compile to parameterized
# IN predicates (OR within a dimension); distinct dimensions stay separate
# WHERE predicates (AND across). The `/v1/reports/filters/{name}` meta
# endpoint exposes this map so the UI renders exactly the supported controls.
REPORT_FILTERS: dict[str, tuple[str, ...]] = {
    # Employee dimension reports.
    "employee-master": ("departments", "emp_departments", "pay_groups", "designation", "status"),
    "opening-balances": ("year", "employee_ids", "departments", "emp_departments", "pay_groups"),
    "entitlements": ("date_from", "date_to"),
    # Travel reports share Travel Summary filters (no Emp. Department).
    # ticket-register keeps one_way_purposes for the leave-end purpose column.
    "ticket-register": (
        "employee_ids",
        "departments",
        "sub_sections",
        "company_ids",
        "statuses",
        "leave_statuses",
        "one_way_purposes",
        "date_from",
        "date_to",
        "month",
        "month_from",
        "month_to",
    ),
    "travel-summary": (
        "employee_ids",
        "departments",
        "sub_sections",
        "company_ids",
        "statuses",
        "leave_statuses",
        "date_from",
        "date_to",
        "month",
        "month_from",
        "month_to",
    ),
    "ticket-cost": (
        "employee_ids",
        "departments",
        "sub_sections",
        "company_ids",
        "statuses",
        "leave_statuses",
        "date_from",
        "date_to",
        "month",
        "month_from",
        "month_to",
    ),
    "ticket-standard": (
        "employee_ids",
        "departments",
        "sub_sections",
        "company_ids",
        "statuses",
        "leave_statuses",
        "date_from",
        "date_to",
        "month",
        "month_from",
        "month_to",
    ),
    "loan-outstanding": ("employee_ids", "departments", "emp_departments", "sub_sections", "pay_groups", "statuses"),
    "loan-statement": ("employee_ids", "departments", "emp_departments", "sub_sections", "statuses"),
    "liability-projections": ("employee_ids", "departments", "emp_departments", "sub_sections", "statuses"),
    "excess-recovery": (
        "employee_ids",
        "departments",
        "emp_departments",
        "sub_sections",
        "statuses",
        "date_from",
        "date_to",
    ),
    # Commission reports (full BI slicer set — already live).
    "commission-details": (
        "month",
        "month_from",
        "month_to",
        "employee_ids",
        "departments",
        "emp_departments",
        "pay_groups",
        "statuses",
        "currencies",
    ),
    "commission-summary": (
        "month",
        "month_from",
        "month_to",
        "employee_ids",
        "departments",
        "emp_departments",
        "pay_groups",
        "statuses",
        "currencies",
    ),
    "commission-bi": (
        "group_by",
        "month",
        "month_from",
        "month_to",
        "employee_ids",
        "departments",
        "emp_departments",
        "pay_groups",
        "statuses",
        "currencies",
        "designation",
        "amount_min",
        "amount_max",
        "voucher_no",
    ),
    # Payable control sheets (year + as-of cut-off, department multi-select).
    "airfare-payable": ("date_from", "date_to", "departments", "emp_departments", "sub_sections", "bahraini"),
    "airfare-payable-summary": (
        "date_from",
        "date_to",
        "departments",
        "emp_departments",
        "sub_sections",
        "bahraini",
    ),
    "airfare-payable-exceptions": (
        "date_from",
        "date_to",
        "departments",
        "emp_departments",
        "sub_sections",
        "bahraini",
    ),
    "airfare-amount-balance": (
        "date_from",
        "date_to",
        "departments",
        "emp_departments",
        "sub_sections",
        "bahraini",
    ),
    # Time Tracking (period presets + date range + department multi-select).
    "hcm-attendance": ("period", "date_from", "date_to", "departments", "emp_departments"),
    "tt-latecomers": ("period", "date_from", "date_to", "departments", "emp_departments"),
    "tt-absences": ("period", "date_from", "date_to", "departments", "emp_departments"),
    "tt-missing-punch": ("period", "date_from", "date_to", "departments", "emp_departments"),
    "tt-employee-summary": ("period", "date_from", "date_to", "departments", "emp_departments"),
    "tt-department-summary": ("period", "date_from", "date_to", "departments", "emp_departments"),
    "tt-muster-roll": ("period", "date_from", "date_to", "departments", "emp_departments"),
    "tt-early-out": ("period", "date_from", "date_to", "departments", "emp_departments"),
    "tt-overtime": ("period", "date_from", "date_to", "departments", "emp_departments"),
    "tt-absence-pattern": ("period", "date_from", "date_to", "departments", "emp_departments"),
    # Analytics reports (application/insight_reports.py).
    "travel-spend-trend": ("employee_ids", "departments", "emp_departments", "statuses", "date_from", "date_to"),
    "top-routes": ("employee_ids", "departments", "emp_departments", "statuses", "date_from", "date_to"),
    "ticket-cost-anomalies": ("employee_ids", "departments", "emp_departments", "statuses", "date_from", "date_to"),
    "travel-gap": ("employee_ids", "departments", "emp_departments", "pay_groups", "as_of_date"),
    "document-expiry": ("employee_ids", "departments", "emp_departments", "pay_groups", "date_to"),
    "headcount-summary": ("departments", "emp_departments", "pay_groups"),
    "service-milestones": ("departments", "emp_departments", "pay_groups", "date_from", "date_to"),
    "loan-arrears": ("employee_ids", "departments", "emp_departments", "statuses", "as_of_date"),
}


def report_filter_spec(report_name: str) -> tuple[str, ...]:
    """Declared filter dimensions for a report (aliases resolve to canonical)."""
    canonical = REPORT_ALIASES.get(report_name, report_name)
    return REPORT_FILTERS.get(canonical, ())


def _merged_values(single: str | None, multi: Sequence[str] | None) -> list[str]:
    """OR-set for one dimension: legacy single-value param merged into the multi list.

    Standard BI semantics: OR within a dimension (IN clause), AND across
    dimensions (separate WHERE predicates). De-duplicated, order-preserved.
    """
    values = [str(v).strip() for v in (multi or []) if str(v).strip()]
    if single and str(single).strip():
        values.append(str(single).strip())
    return list(dict.fromkeys(values))


def _uuid_set(values: Sequence[str] | None) -> list[UUID]:
    """Parse multi employee ids; invalid entries raise ValueError (→ 422 upstream)."""
    return [UUID(str(v)) for v in (values or []) if str(v).strip()]


def _month_boundary(month: str, *, last: bool) -> date:
    """Month key (YYYY-MM) → first or last calendar day (for date-typed columns)."""
    year, mon = (int(part) for part in month.split("-"))
    if not last:
        return date(year, mon, 1)
    if mon == 12:
        return date(year, 12, 31)
    return date(year, mon + 1, 1) - timedelta(days=1)


def _employee_scope_clauses(
    employee_column: Any,
    *,
    employee_ids: Sequence[str] | None,
    departments: Sequence[str] | None,
    pay_groups: Sequence[str] | None = None,
    department: str | None = None,
    sub_sections: Sequence[str] | None = None,
    emp_departments: Sequence[str] | None = None,
) -> list[Any]:
    """Employee-dimension WHERE clauses for a fact table joined to EmployeeRow.

    OR within each dimension (IN), AND across dimensions; the legacy single
    ``department`` merges into the multi set. ``employee_column`` is the fact
    table FK (e.g. TicketRow.employee_id). ``emp_departments`` filters the
    transfer-unit master (Lookups → emp_departments), a separate dimension
    from the classic ``departments`` master.
    """
    clauses: list[Any] = []
    employee_set = _uuid_set(employee_ids)
    if employee_set:
        clauses.append(employee_column.in_(employee_set))
    department_set = _merged_values(department, departments)
    if department_set:
        clauses.append(EmployeeRow.department.in_(department_set))
    emp_department_set = [d.strip() for d in (emp_departments or []) if str(d).strip()]
    if emp_department_set:
        clauses.append(
            EmployeeRow.emp_department.in_(list(dict.fromkeys(emp_department_set)))
        )
    pay_group_set = [p for p in (pay_groups or []) if p]
    if pay_group_set:
        clauses.append(EmployeeRow.pay_group.in_(pay_group_set))
    sub_set = [s.strip() for s in (sub_sections or []) if s and str(s).strip()]
    if sub_set:
        clauses.append(
            func.lower(EmployeeRow.sub_section).in_([s.lower() for s in dict.fromkeys(sub_set)])
        )
    return clauses


def _travel_window(
    date_from: date | None,
    date_to: date | None,
    month_from: str | None,
    month_to: str | None,
) -> tuple[date | None, date | None]:
    """Intersect the explicit date range with the month range (AND semantics)."""
    if month_from:
        start = _month_boundary(month_from, last=False)
        date_from = max(date_from, start) if date_from else start
    if month_to:
        end = _month_boundary(month_to, last=True)
        date_to = min(date_to, end) if date_to else end
    return date_from, date_to


def _commission_query(
    *,
    company_id: str | None,
    department: str | None,
    month_from: str | None,
    month_to: str | None,
    status: str | None,
    employee_ids: Sequence[str] | None = None,
    departments: Sequence[str] | None = None,
    pay_groups: Sequence[str] | None = None,
    statuses: Sequence[str] | None = None,
    currencies: Sequence[str] | None = None,
    emp_departments: Sequence[str] | None = None,
) -> Any:
    """Shared filtered commission line + employee join for commission reports."""
    query = (
        select(CommissionLineRow, EmployeeRow)
        .join(EmployeeRow, EmployeeRow.id == CommissionLineRow.employee_id)
        .where(CommissionLineRow.deleted_at.is_(None))
    )
    if company_id:
        query = query.where(CommissionLineRow.company_id == company_id)
    department_set = _merged_values(department, departments)
    if department_set:
        query = query.where(EmployeeRow.department.in_(department_set))
    emp_department_set = [d.strip() for d in (emp_departments or []) if str(d).strip()]
    if emp_department_set:
        query = query.where(
            EmployeeRow.emp_department.in_(list(dict.fromkeys(emp_department_set)))
        )
    if month_from:
        query = query.where(CommissionLineRow.period_month >= month_from)
    if month_to:
        query = query.where(CommissionLineRow.period_month <= month_to)
    status_set = _merged_values(status, statuses)
    if status_set:
        query = query.where(CommissionLineRow.status.in_(status_set))
    employee_set = _uuid_set(employee_ids)
    if employee_set:
        query = query.where(CommissionLineRow.employee_id.in_(employee_set))
    if pay_groups:
        query = query.where(EmployeeRow.pay_group.in_([p for p in pay_groups if p]))
    currency_set = [c.upper() for c in (currencies or []) if c]
    if currency_set:
        query = query.where(CommissionLineRow.currency.in_(currency_set))
    return query


def _commission_bi_filters(
    *,
    company_id: str | None,
    department: str | None,
    designation: str | None,
    employee_id: str | None,
    month_from: str | None,
    month_to: str | None,
    status: str | None,
    amount_min: Decimal | None,
    amount_max: Decimal | None,
    voucher_no: str | None,
    currency: str | None,
    pay_group: str | None = None,
    employee_ids: Sequence[str] | None = None,
    departments: Sequence[str] | None = None,
    pay_groups: Sequence[str] | None = None,
    statuses: Sequence[str] | None = None,
    currencies: Sequence[str] | None = None,
    emp_departments: Sequence[str] | None = None,
) -> list[Any]:
    """Shared WHERE clauses for the Commission BI grouped report.

    Multi-select dimensions compile to parameterized IN predicates (OR within
    the dimension); distinct dimensions stay separate predicates (AND across).
    """
    clauses: list[Any] = [CommissionLineRow.deleted_at.is_(None)]
    if company_id:
        clauses.append(CommissionLineRow.company_id == company_id)
    department_set = _merged_values(department, departments)
    if department_set:
        clauses.append(EmployeeRow.department.in_(department_set))
    emp_department_set = [d.strip() for d in (emp_departments or []) if str(d).strip()]
    if emp_department_set:
        clauses.append(
            EmployeeRow.emp_department.in_(list(dict.fromkeys(emp_department_set)))
        )
    if designation:
        clauses.append(EmployeeRow.designation == designation)
    pay_group_set = _merged_values(pay_group, pay_groups)
    if pay_group_set:
        clauses.append(EmployeeRow.pay_group.in_(pay_group_set))
    employee_set = _uuid_set(employee_ids)
    if employee_id:
        employee_set.append(UUID(str(employee_id)))
    if employee_set:
        clauses.append(CommissionLineRow.employee_id.in_(employee_set))
    if month_from:
        clauses.append(CommissionLineRow.period_month >= month_from)
    if month_to:
        clauses.append(CommissionLineRow.period_month <= month_to)
    status_set = _merged_values(status, statuses)
    if status_set:
        clauses.append(CommissionLineRow.status.in_(status_set))
    if amount_min is not None:
        clauses.append(CommissionLineRow.amount >= amount_min)
    if amount_max is not None:
        clauses.append(CommissionLineRow.amount <= amount_max)
    currency_set = _merged_values(currency.upper() if currency else None, currencies)
    if currency_set:
        clauses.append(CommissionLineRow.currency.in_([c.upper() for c in currency_set]))
    if voucher_no:
        digits = voucher_no.strip().upper().removeprefix("CM-").lstrip("0") or "0"
        number = int(digits) if digits.isdigit() else -1
        clauses.append(CommissionVoucherRow.voucher_number == number)
    return clauses


def collect_commission_bi(
    session: Session,
    *,
    group_by: str = "employee",
    company_id: str | None = None,
    department: str | None = None,
    designation: str | None = None,
    employee_id: str | None = None,
    month_from: str | None = None,
    month_to: str | None = None,
    status: str | None = None,
    amount_min: Decimal | None = None,
    amount_max: Decimal | None = None,
    voucher_no: str | None = None,
    currency: str | None = None,
    pay_group: str | None = None,
    employee_ids: Sequence[str] | None = None,
    departments: Sequence[str] | None = None,
    pay_groups: Sequence[str] | None = None,
    statuses: Sequence[str] | None = None,
    currencies: Sequence[str] | None = None,
    emp_departments: Sequence[str] | None = None,
) -> tuple[list[str], list[tuple[Any, ...]]]:
    """Commission BI: filtered lines aggregated by one dimension via SQL GROUP BY."""
    if group_by not in COMMISSION_BI_GROUPS:
        raise ValueError(f"Unsupported commission-bi group_by: {group_by}")
    clauses = _commission_bi_filters(
        company_id=company_id,
        department=department,
        designation=designation,
        employee_id=employee_id,
        month_from=month_from,
        month_to=month_to,
        status=status,
        amount_min=amount_min,
        amount_max=amount_max,
        voucher_no=voucher_no,
        currency=currency,
        pay_group=pay_group,
        employee_ids=employee_ids,
        departments=departments,
        pay_groups=pay_groups,
        statuses=statuses,
        currencies=currencies,
        emp_departments=emp_departments,
    )
    total = func.coalesce(func.sum(CommissionLineRow.amount), 0)
    line_count = func.count(CommissionLineRow.id)
    voucher_count = func.count(distinct(CommissionLineRow.voucher_id))
    employee_count = func.count(distinct(CommissionLineRow.employee_id))

    if group_by == "employee":
        columns = (
            "Code", "Name", "Department", "Emp. Department", "Designation",
            "Entries", "Vouchers", "First month", "Last month", "Total amount",
        )
        query = (
            select(
                EmployeeRow.code,
                EmployeeRow.full_name,
                EmployeeRow.department,
                EmployeeRow.emp_department,
                EmployeeRow.designation,
                line_count,
                voucher_count,
                func.min(CommissionLineRow.period_month),
                func.max(CommissionLineRow.period_month),
                total,
            )
            .join(EmployeeRow, EmployeeRow.id == CommissionLineRow.employee_id)
            .outerjoin(
                CommissionVoucherRow,
                CommissionVoucherRow.id == CommissionLineRow.voucher_id,
            )
            .where(*clauses)
            .group_by(
                EmployeeRow.code,
                EmployeeRow.full_name,
                EmployeeRow.department,
                EmployeeRow.emp_department,
                EmployeeRow.designation,
            )
            .order_by(EmployeeRow.code)
        )
        return list(columns), [tuple(row) for row in session.execute(query)]

    if group_by == "month":
        columns = ("Month", "Entries", "Vouchers", "Employees", "Total amount")
        query = (
            select(
                CommissionLineRow.period_month,
                line_count,
                voucher_count,
                employee_count,
                total,
            )
            .join(EmployeeRow, EmployeeRow.id == CommissionLineRow.employee_id)
            .outerjoin(
                CommissionVoucherRow,
                CommissionVoucherRow.id == CommissionLineRow.voucher_id,
            )
            .where(*clauses)
            .group_by(CommissionLineRow.period_month)
            .order_by(CommissionLineRow.period_month.desc())
        )
        return list(columns), [tuple(row) for row in session.execute(query)]

    if group_by == "department":
        columns = ("Department", "Entries", "Employees", "Total amount")
        query = (
            select(
                EmployeeRow.department,
                line_count,
                employee_count,
                total,
            )
            .join(EmployeeRow, EmployeeRow.id == CommissionLineRow.employee_id)
            .outerjoin(
                CommissionVoucherRow,
                CommissionVoucherRow.id == CommissionLineRow.voucher_id,
            )
            .where(*clauses)
            .group_by(EmployeeRow.department)
            .order_by(EmployeeRow.department)
        )
        return list(columns), [tuple(row) for row in session.execute(query)]

    if group_by == "pay_group":
        columns = ("Pay group", "Entries", "Employees", "Total amount")
        query = (
            select(
                EmployeeRow.pay_group,
                line_count,
                employee_count,
                total,
            )
            .join(EmployeeRow, EmployeeRow.id == CommissionLineRow.employee_id)
            .outerjoin(
                CommissionVoucherRow,
                CommissionVoucherRow.id == CommissionLineRow.voucher_id,
            )
            .where(*clauses)
            .group_by(EmployeeRow.pay_group)
            .order_by(EmployeeRow.pay_group)
        )
        rows = [
            (pay_group_name or "(none)", lines, employees, amount)
            for pay_group_name, lines, employees, amount in session.execute(query)
        ]
        return list(columns), rows

    # group_by == "voucher"
    # One entry per employee per voucher is enforced at voucher entry, so the
    # per-voucher count reads naturally as the number of employees covered.
    columns = ("Voucher", "Voucher date", "Month", "Status", "Employees", "Total amount")
    voucher_label = func.coalesce(CommissionVoucherRow.voucher_number, 0)
    query = (
        select(
            voucher_label,
            CommissionVoucherRow.voucher_date,
            CommissionLineRow.period_month,
            func.coalesce(CommissionVoucherRow.status, CommissionLineRow.status),
            line_count,
            total,
        )
        .join(EmployeeRow, EmployeeRow.id == CommissionLineRow.employee_id)
        .outerjoin(
            CommissionVoucherRow,
            CommissionVoucherRow.id == CommissionLineRow.voucher_id,
        )
        .where(*clauses)
        # MSSQL rejects parameterized coalesce() in GROUP BY; group by raw columns.
        .group_by(
            CommissionLineRow.voucher_id,
            CommissionVoucherRow.voucher_number,
            CommissionVoucherRow.voucher_date,
            CommissionLineRow.period_month,
            CommissionVoucherRow.status,
            CommissionLineRow.status,
        )
        .order_by(voucher_label.desc())
    )
    rows: list[tuple[Any, ...]] = []
    for number, voucher_date, month, row_status, lines, amount in session.execute(query):
        label = f"CM-{int(number):06d}" if number else "—"
        rows.append(
            (
                label,
                voucher_date.isoformat() if voucher_date else "",
                month,
                row_status,
                lines,
                amount,
            )
        )
    return list(columns), rows


def collect_commission_kpi(
    session: Session,
    *,
    company_id: str | None = None,
    department: str | None = None,
    designation: str | None = None,
    employee_id: str | None = None,
    month_from: str | None = None,
    month_to: str | None = None,
    status: str | None = None,
    amount_min: Decimal | None = None,
    amount_max: Decimal | None = None,
    voucher_no: str | None = None,
    currency: str | None = None,
    pay_group: str | None = None,
    employee_ids: Sequence[str] | None = None,
    departments: Sequence[str] | None = None,
    pay_groups: Sequence[str] | None = None,
    statuses: Sequence[str] | None = None,
    currencies: Sequence[str] | None = None,
    emp_departments: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Headline KPI set for commission reports (SAP ALP-style KPI header band).

    Distinct employee/voucher counts need SQL — they are not recoverable from
    the grouped rows client-side (e.g. commission-details has no voucher col).
    The KPI band shares the exact WHERE set of the report grid, multi-select
    filters included.
    """
    clauses = _commission_bi_filters(
        company_id=company_id,
        department=department,
        designation=designation,
        employee_id=employee_id,
        month_from=month_from,
        month_to=month_to,
        status=status,
        amount_min=amount_min,
        amount_max=amount_max,
        voucher_no=voucher_no,
        currency=currency,
        pay_group=pay_group,
        employee_ids=employee_ids,
        departments=departments,
        pay_groups=pay_groups,
        statuses=statuses,
        currencies=currencies,
        emp_departments=emp_departments,
    )
    query = (
        select(
            func.coalesce(func.sum(CommissionLineRow.amount), 0),
            func.count(CommissionLineRow.id),
            func.count(distinct(CommissionLineRow.voucher_id)),
            func.count(distinct(CommissionLineRow.employee_id)),
        )
        .join(EmployeeRow, EmployeeRow.id == CommissionLineRow.employee_id)
        .outerjoin(
            CommissionVoucherRow,
            CommissionVoucherRow.id == CommissionLineRow.voucher_id,
        )
        .where(*clauses)
    )
    total, entries, vouchers, employees = session.execute(query).one()
    return {
        "total_amount": total,
        "entries": entries,
        "vouchers": vouchers,
        "employees": employees,
    }


def collect_report_rows(
    session: Session,
    report_name: ReportName,
    *,
    year: int | None = None,
    as_of_date: date | None = None,
    company_id: str | None = None,
    department: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    period: str | None = None,
    month_from: str | None = None,
    month_to: str | None = None,
    status: str | None = None,
    employee_id: str | None = None,
    designation: str | None = None,
    amount_min: Decimal | None = None,
    amount_max: Decimal | None = None,
    voucher_no: str | None = None,
    currency: str | None = None,
    group_by: str | None = None,
    pay_group: str | None = None,
    month: str | None = None,
    employee_ids: Sequence[str] | None = None,
    departments: Sequence[str] | None = None,
    pay_groups: Sequence[str] | None = None,
    statuses: Sequence[str] | None = None,
    currencies: Sequence[str] | None = None,
    sub_sections: Sequence[str] | None = None,
    company_ids: Sequence[str] | None = None,
    bahraini: bool | str | None = None,
    leave_statuses: Sequence[str] | None = None,
    one_way_purposes: Sequence[str] | None = None,
    emp_departments: Sequence[str] | None = None,
) -> tuple[list[str], list[tuple[Any, ...]]]:
    """Return report column headers and row tuples."""
    from airfare_management.application.tt_report_catalog import (
        TT_REPORT_KINDS,
        collect_tt_report_rows,
    )

    if report_name in INSIGHT_REPORTS:
        result = collect_insight_report(
            session,
            report_name,
            date_from=date_from,
            date_to=date_to,
            as_of_date=as_of_date,
            employee_ids=employee_ids,
            departments=_merged_values(department, departments),
            emp_departments=emp_departments,
            pay_groups=pay_groups,
            statuses=_merged_values(status, statuses),
        )
        return result.columns, result.rows

    if month:
        month_from = month
        month_to = month

    if report_name == "commission-bi":
        return collect_commission_bi(
            session,
            group_by=group_by or "employee",
            company_id=company_id,
            department=department,
            designation=designation,
            employee_id=employee_id,
            month_from=month_from,
            month_to=month_to,
            status=status,
            amount_min=amount_min,
            amount_max=amount_max,
            voucher_no=voucher_no,
            currency=currency,
            pay_group=pay_group,
            employee_ids=employee_ids,
            departments=departments,
            pay_groups=pay_groups,
            statuses=statuses,
            currencies=currencies,
            emp_departments=emp_departments,
        )
    if report_name in {
        "airfare-payable",
        "airfare-payable-summary",
        "airfare-payable-exceptions",
        "airfare-amount-balance",
    }:
        return collect_airfare_payable(
            session,
            filters_from_report_kwargs(
                report_name,
                year=year,
                as_of_date=as_of_date,
                company_id=company_id,
                department=department,
                departments=departments,
                emp_departments=emp_departments,
                sub_sections=sub_sections,
                bahraini=bahraini,
                date_from=date_from,
                date_to=date_to,
            ),
        )
    canonical: ReportName = REPORT_ALIASES.get(report_name, report_name)  # type: ignore[arg-type]
    if report_name == "liability-projections":
        columns = (
            *_EMP_IDENTITY_COLS,
            "Loan",
            "Status",
            "Outstanding",
            "Monthly EMI",
            "Remaining installments",
            "Projected recovery",
            "First due",
            "Repayment basis",
            "Last installment",
            "End date",
        )
        query = (
            select(LoanRow, EmployeeRow)
            .join(EmployeeRow, EmployeeRow.id == LoanRow.employee_id)
            .where(
                LoanRow.deleted_at.is_(None),
                LoanRow.status.in_(("active", "deferred")),
                *_employee_scope_clauses(
                    LoanRow.employee_id,
                    employee_ids=employee_ids,
                    departments=departments,
                    emp_departments=emp_departments,
                    sub_sections=sub_sections,
                ),
            )
            .order_by(LoanRow.outstanding.desc())
        )
        # User status multi-select ANDs with the active/deferred base predicate.
        status_set = _merged_values(status, statuses)
        if status_set:
            query = query.where(LoanRow.status.in_(status_set))
        rows = []
        loans = list(session.execute(query))
        stored_plans = LoanRepository(session).schedules([loan.id for loan, _ in loans])
        for loan, employee in loans:
            emi = loan.monthly_installment or Decimal("0")
            outstanding = loan.outstanding or Decimal("0")
            summary = _loan_plan_summary(loan, stored_plans.get(loan.id, ()))
            remaining = int(loan.installments or 0)
            if summary["end_date"] is not None:
                remaining = summary["remaining_installments"]
            elif emi > 0 and outstanding > 0:
                remaining = min(
                    remaining,
                    int((outstanding / emi).to_integral_value(rounding=ROUND_CEILING)),
                )
            rows.append(
                (
                    *_emp_identity(employee),
                    getattr(loan, "loan_number", None) or loan.id,
                    loan.status,
                    outstanding,
                    emi,
                    remaining,
                    outstanding,
                    loan.first_due_date.isoformat() if loan.first_due_date else "",
                    _BASIS_LABELS[loan_basis(loan)],
                    summary["last_installment"] if summary["last_installment"] is not None else "",
                    summary["end_date"].isoformat() if summary["end_date"] else "",
                )
            )
        return list(columns), rows
    report_name = canonical
    if report_name == "employee-master":
        columns = (*_EMP_IDENTITY_COLS, "Branch", "Join date", "Email", "Status")
        emp_query = (
            select(EmployeeRow)
            .where(EmployeeRow.deleted_at.is_(None))
            .order_by(EmployeeRow.code)
        )
        department_set = _merged_values(department, departments)
        if department_set:
            emp_query = emp_query.where(EmployeeRow.department.in_(department_set))
        emp_department_set = [d.strip() for d in (emp_departments or []) if str(d).strip()]
        if emp_department_set:
            emp_query = emp_query.where(
                EmployeeRow.emp_department.in_(list(dict.fromkeys(emp_department_set)))
            )
        pay_group_set = [p for p in (pay_groups or []) if p]
        if pay_group_set:
            emp_query = emp_query.where(EmployeeRow.pay_group.in_(pay_group_set))
        if designation:
            emp_query = emp_query.where(EmployeeRow.designation == designation)
        # status dimension maps to the active flag; unknown values are ignored.
        status_set = {s.lower() for s in _merged_values(status, statuses)}
        active_flags = {s for s in status_set if s in {"active", "inactive"}}
        if active_flags == {"active"}:
            emp_query = emp_query.where(EmployeeRow.active == True)  # noqa: E712 — MSSQL `= 1`
        elif active_flags == {"inactive"}:
            emp_query = emp_query.where(EmployeeRow.active == False)  # noqa: E712
        rows = [
            (
                *_emp_identity(item),
                item.branch,
                item.join_date.isoformat() if item.join_date else "",
                item.email or "",
                "Active" if item.active else "Inactive",
            )
            for item in session.scalars(emp_query)
        ]
        return list(columns), rows
    if report_name == "opening-balances":
        columns = (
            *_EMP_IDENTITY_COLS,
            "Year",
            "Opening days",
            "Paid days",
            "Opening amount",
            "Maximum payout",
        )
        query = (
            select(OpeningBalanceRow, EmployeeRow)
            .join(EmployeeRow, EmployeeRow.id == OpeningBalanceRow.employee_id)
            .where(
                OpeningBalanceRow.deleted_at.is_(None),
                *_employee_scope_clauses(
                    OpeningBalanceRow.employee_id,
                    employee_ids=employee_ids,
                    departments=departments,
                    emp_departments=emp_departments,
                    pay_groups=pay_groups,
                    sub_sections=sub_sections,
                ),
            )
            .order_by(EmployeeRow.code, OpeningBalanceRow.balance_year)
        )
        if year:
            query = query.where(OpeningBalanceRow.balance_year == year)
        rows = [
            (
                *_emp_identity(employee),
                balance.balance_year,
                balance.opening_days,
                balance.paid_days,
                balance.opening_amount,
                balance.maximum_payout,
            )
            for balance, employee in session.execute(query)
        ]
        return list(columns), rows
    if report_name == "entitlements":
        columns = ("Scope", "Scope ID", "Amount", "Effective from", "Effective to", "Cap")
        ent_query = (
            select(EntitlementRateRow)
            .where(EntitlementRateRow.deleted_at.is_(None))
            .order_by(EntitlementRateRow.effective_from.desc())
        )
        # Effective-dated overlap: keep rates whose window intersects the range.
        if date_from:
            ent_query = ent_query.where(
                (EntitlementRateRow.effective_to.is_(None))
                | (EntitlementRateRow.effective_to >= date_from)
            )
        if date_to:
            ent_query = ent_query.where(EntitlementRateRow.effective_from <= date_to)
        rows = [
            (
                item.scope_type,
                item.scope_id,
                item.amount,
                item.effective_from.isoformat(),
                item.effective_to.isoformat() if item.effective_to else "",
                item.cap_amount or "",
            )
            for item in session.scalars(ent_query)
        ]
        return list(columns), rows
    if report_name == "ticket-register":
        # Travel Summary (leave desk): leave duration + return/cancel.
        # Duration = inclusive days from travel date → leave end (requested leave span).
        columns = (
            "Sub Section",
            "Emp Code",
            "Employee Name",
            "Trip type",
            "Travel date",
            "Leave end date",
            "Duration",
            "Leave status",
            "Return / cancel on",
            "Application status",
        )
        query = (
            select(TicketRow, EmployeeRow)
            .join(EmployeeRow, EmployeeRow.id == TicketRow.employee_id)
            .where(
                TicketRow.deleted_at.is_(None),
                *_ticket_scope_clauses(
                    employee_ids=employee_ids,
                    departments=departments,
                    emp_departments=None,
                    sub_sections=sub_sections,
                    company_id=company_id,
                    company_ids=company_ids,
                ),
            )
            .order_by(TicketRow.travel_date.desc())
        )
        status_set = _merged_values(status, statuses)
        if status_set:
            query = query.where(TicketRow.status.in_(status_set))
        date_from, date_to = _travel_window(date_from, date_to, month_from, month_to)
        if date_from:
            query = query.where(TicketRow.travel_date >= date_from)
        if date_to:
            query = query.where(TicketRow.travel_date <= date_to)
        ticket_rows = list(session.execute(query))
        returns = {
            item.ticket_id: item
            for item in session.scalars(
                select(LeaveReturnRow).where(
                    LeaveReturnRow.deleted_at.is_(None),
                    LeaveReturnRow.ticket_id.in_(
                        [ticket.id for ticket, _ in ticket_rows] or [""]
                    ),
                )
            )
        }
        as_of = date.today()
        rows = []
        for ticket, employee in ticket_rows:
            start, end = ticket.leave_start_date, ticket.leave_end_date
            back = returns.get(ticket.id)
            travel = ticket.travel_date
            trip_label, one_way_status = _travel_one_way_status(
                getattr(ticket, "trip_type", None), getattr(ticket, "notes", None)
            )
            # Leave status turns ON only after Mark paid.
            if ticket.status == "paid":
                leave_key, _remaining = _ticket_leave_remaining(
                    start,
                    end,
                    back,
                    as_of,
                    one_way_status=one_way_status,
                    travel_date=travel,
                )
                leave_status = _leave_status_label(leave_key) if leave_key else ""
                returned_on = (
                    back.actual_return_date.isoformat() if back is not None else ""
                )
            else:
                leave_status, returned_on = "", ""
            duration = (
                (end - travel).days + 1
                if travel is not None and end is not None and end >= travel
                else ""
            )
            code, name, _dept, _emp_dept, sub = _emp_identity(employee)
            rows.append(
                (
                    sub,
                    code,
                    name,
                    trip_label,
                    travel.isoformat() if travel else "",
                    _leave_end_or_one_way_purpose(end, one_way_status),
                    duration,
                    leave_status,
                    returned_on,
                    ticket.status,
                )
            )
        leave_want = _leave_status_filter_set(leave_statuses)
        if leave_want:
            # Leave status column index 7 — Dashboard keys / desk labels.
            rows = [
                row
                for row in rows
                if _normalize_leave_status_filter(row[7]) in leave_want
            ]
        purpose_want = _one_way_purpose_filter_set(one_way_purposes)
        if purpose_want:
            # Leave end date column index 5 holds Cancellation / Return booked later.
            rows = [row for row in rows if row[5] in purpose_want]
        return list(columns), rows
    if report_name == "travel-summary":
        # New Ticket (Pending): waiting desks + rejected + upcoming travel only.
        # submitted = Waiting for approval; approved = Waiting for payment; rejected.
        _PENDING_TICKET_STATUSES = ("submitted", "approved", "rejected")
        # Same layout as Travel Summary minus Return / cancel on (pending desk).
        columns = (
            "Sub Section",
            "Emp Code",
            "Employee Name",
            "Trip type",
            "Travel date",
            "Leave end date",
            "Duration",
            "Leave status",
            "Application status",
        )
        as_of = date.today()
        query = (
            select(TicketRow, EmployeeRow)
            .join(EmployeeRow, EmployeeRow.id == TicketRow.employee_id)
            .where(
                TicketRow.deleted_at.is_(None),
                TicketRow.travel_date >= as_of,  # upcoming travel only
                *_ticket_scope_clauses(
                    employee_ids=employee_ids,
                    departments=departments,
                    emp_departments=None,
                    sub_sections=sub_sections,
                    company_id=company_id,
                    company_ids=company_ids,
                ),
            )
            .order_by(TicketRow.travel_date.desc())
        )
        status_set = _merged_values(status, statuses)
        if status_set:
            # Intersect with pending — this desk never shows paid/approved history.
            allowed = [s for s in status_set if s in _PENDING_TICKET_STATUSES]
            query = query.where(
                TicketRow.status.in_(allowed or list(_PENDING_TICKET_STATUSES))
            )
        else:
            query = query.where(TicketRow.status.in_(_PENDING_TICKET_STATUSES))
        date_from, date_to = _travel_window(date_from, date_to, month_from, month_to)
        # Upcoming clamp: never look before today on this desk.
        if date_from is None or date_from < as_of:
            date_from = as_of
        if date_from:
            query = query.where(TicketRow.travel_date >= date_from)
        if date_to:
            query = query.where(TicketRow.travel_date <= date_to)
        ticket_rows = list(session.execute(query))
        returns = {
            item.ticket_id: item
            for item in session.scalars(
                select(LeaveReturnRow).where(
                    LeaveReturnRow.deleted_at.is_(None),
                    LeaveReturnRow.ticket_id.in_(
                        [ticket.id for ticket, _ in ticket_rows] or [""]
                    ),
                )
            )
        }
        rows = []
        for ticket, employee in ticket_rows:
            code, name, _dept, _emp_dept, sub = _emp_identity(employee)
            back = returns.get(ticket.id)
            start, end = ticket.leave_start_date, ticket.leave_end_date
            travel = ticket.travel_date
            trip_label, one_way_status = _travel_one_way_status(
                getattr(ticket, "trip_type", None), getattr(ticket, "notes", None)
            )
            # Pending desk: leave status not gated on Mark paid (submitted/approved).
            leave_key, _remaining = _ticket_leave_remaining(
                start,
                end,
                back,
                as_of,
                one_way_status=one_way_status,
                travel_date=travel,
            )
            leave_status = _leave_status_label(leave_key) if leave_key else ""
            duration = (
                (end - travel).days + 1
                if travel is not None and end is not None and end >= travel
                else ""
            )
            rows.append(
                (
                    sub,
                    code,
                    name,
                    trip_label,
                    travel.isoformat() if travel else "",
                    _leave_end_or_one_way_purpose(end, one_way_status),
                    duration,
                    leave_status,
                    ticket.status,
                )
            )
        leave_want = _leave_status_filter_set(leave_statuses)
        if leave_want:
            # Leave status column index 7 — Dashboard keys / desk labels.
            rows = [
                row
                for row in rows
                if _normalize_leave_status_filter(row[7]) in leave_want
            ]
        return list(columns), rows
    if report_name == "ticket-cost":
        # Settlement money desk (BHD 3dp) — same routes as Allocation → Settlement.
        # Airfare balance deduction then Net amount last (Net = deduction + company pays).
        columns = (
            "Emp Code",
            "Employee Name",
            "Ticket amount",
            "Total available fund",
            "Payment option",
            "Loan amount",
            "Employee pays (cash)",
            "Company pays",
            "Airfare balance deduction",
            "Net amount",
        )
        query = (
            select(TicketRow, EmployeeRow)
            .join(EmployeeRow, EmployeeRow.id == TicketRow.employee_id)
            .where(
                TicketRow.deleted_at.is_(None),
                *_ticket_scope_clauses(
                    employee_ids=employee_ids,
                    departments=departments,
                    emp_departments=None,
                    sub_sections=sub_sections,
                    company_id=company_id,
                    company_ids=company_ids,
                ),
            )
            .order_by(TicketRow.travel_date.desc())
        )
        status_set = _merged_values(status, statuses)
        if status_set:
            query = query.where(TicketRow.status.in_(status_set))
        date_from, date_to = _travel_window(date_from, date_to, month_from, month_to)
        if date_from:
            query = query.where(TicketRow.travel_date >= date_from)
        if date_to:
            query = query.where(TicketRow.travel_date <= date_to)
        rows = []
        for ticket, employee in session.execute(query):
            code, name, _dept, _emp_dept, _sub = _emp_identity(employee)
            pay = _ticket_cost_pay_breakdown(ticket)
            rows.append(
                (
                    code,
                    name,
                    pay["ticket_amount"],
                    pay["available_fund"],
                    pay["payment_option"],
                    pay["loan_amount"],
                    pay["employee_cash"],
                    pay["company_pays"],
                    pay["from_entitlement"],
                    pay["net_amount"],
                )
            )
        return list(columns), rows
    if report_name == "ticket-standard":
        # Full Airfare Allocation desk on one row — ticket request, entitlement
        # snapshot, Settlement money, leave and approval notes.
        columns = (
            "Emp Code",
            "Employee Name",
            "Department",
            "Sub Section",
            "Ticket code",
            "Status",
            "Travel date",
            "Origin",
            "Destination",
            "Route",
            "Trip type",
            "Leave start date",
            "Leave end date",
            "Returned on",
            "Ticket amount",
            "Total available fund",
            "Loan",
            "Payment option",
            "Company from entitlement",
            "Loan amount",
            "Employee pays (cash)",
            "Net amount",
            "Tenure months",
            "Accrued days",
            "Per-day rate",
            "Airfare rate",
            "Rate source",
            "Scenario",
            "Last ticket date",
            "As of date",
            "Approval authority",
            "Notes",
        )
        query = (
            select(TicketRow, EmployeeRow)
            .join(EmployeeRow, EmployeeRow.id == TicketRow.employee_id)
            .where(
                TicketRow.deleted_at.is_(None),
                *_ticket_scope_clauses(
                    employee_ids=employee_ids,
                    departments=departments,
                    emp_departments=None,
                    sub_sections=sub_sections,
                    company_id=company_id,
                    company_ids=company_ids,
                ),
            )
            .order_by(TicketRow.travel_date.desc())
        )
        status_set = _merged_values(status, statuses)
        if status_set:
            query = query.where(TicketRow.status.in_(status_set))
        date_from, date_to = _travel_window(date_from, date_to, month_from, month_to)
        if date_from:
            query = query.where(TicketRow.travel_date >= date_from)
        if date_to:
            query = query.where(TicketRow.travel_date <= date_to)
        ticket_rows = list(session.execute(query))
        returns = {
            item.ticket_id: item
            for item in session.scalars(
                select(LeaveReturnRow).where(
                    LeaveReturnRow.deleted_at.is_(None),
                    LeaveReturnRow.ticket_id.in_(
                        [ticket.id for ticket, _ in ticket_rows] or [""]
                    ),
                )
            )
        }
        rows = []
        for ticket, employee in ticket_rows:
            code, name, dept, _emp_dept, sub = _emp_identity(employee)
            pay = _ticket_cost_pay_breakdown(ticket)
            back = returns.get(ticket.id)
            origin = (ticket.origin_code or "").upper()
            dest = (ticket.destination_code or "").upper()
            notes = ticket.notes or ""
            rows.append(
                (
                    code,
                    name,
                    dept,
                    sub,
                    ticket.ticket_code or "",
                    ticket.status or "",
                    ticket.travel_date.isoformat() if ticket.travel_date else "",
                    origin,
                    dest,
                    f"{origin}-{dest}" if origin or dest else "",
                    _note_field(notes, "Trip type"),
                    (
                        ticket.leave_start_date.isoformat()
                        if ticket.leave_start_date
                        else ""
                    ),
                    (
                        ticket.leave_end_date.isoformat()
                        if ticket.leave_end_date
                        else ""
                    ),
                    (
                        back.actual_return_date.isoformat()
                        if back is not None
                        else ""
                    ),
                    pay["ticket_amount"],
                    pay["available_fund"],
                    pay["excess"],
                    pay["payment_option"],
                    pay["from_entitlement"],
                    pay["loan_amount"],
                    pay["employee_cash"],
                    pay["net_amount"],
                    ticket.tenure_months if ticket.tenure_months is not None else "",
                    (
                        Decimal(str(ticket.accrued_days))
                        if ticket.accrued_days is not None
                        else ""
                    ),
                    (
                        Decimal(str(ticket.daily_rate))
                        if ticket.daily_rate is not None
                        else ""
                    ),
                    (
                        _bhd3(ticket.airfare_rate)
                        if ticket.airfare_rate is not None
                        else ""
                    ),
                    (
                        (ticket.rate_source or "").replace("_", " ").title()
                        if ticket.rate_source
                        else ""
                    ),
                    (
                        (ticket.scenario or "").replace("_", " ").title()
                        if ticket.scenario
                        else ""
                    ),
                    (
                        ticket.last_ticket_date.isoformat()
                        if ticket.last_ticket_date
                        else ""
                    ),
                    ticket.as_of_date.isoformat() if ticket.as_of_date else "",
                    _note_field(notes, "Approval authority"),
                    _sanitize_ticket_notes(notes),
                )
            )
        return list(columns), rows
    if report_name == "loan-outstanding":
        columns = (
            *_EMP_IDENTITY_COLS,
            "Principal",
            "Outstanding",
            "Monthly installment",
            "Installments",
            "Status",
            "Repayment basis",
            "Remaining installments",
            "Last installment",
            "End date",
        )
        query = (
            select(LoanRow, EmployeeRow)
            .join(EmployeeRow, EmployeeRow.id == LoanRow.employee_id)
            .where(
                LoanRow.deleted_at.is_(None),
                *_employee_scope_clauses(
                    LoanRow.employee_id,
                    employee_ids=employee_ids,
                    departments=departments,
                    emp_departments=emp_departments,
                    pay_groups=pay_groups,
                    sub_sections=sub_sections,
                ),
            )
            .order_by(LoanRow.outstanding.desc())
        )
        status_set = _merged_values(status, statuses)
        if status_set:
            query = query.where(LoanRow.status.in_(status_set))
        loans = list(session.execute(query))
        stored_plans = LoanRepository(session).schedules([loan.id for loan, _ in loans])
        rows = []
        for loan, employee in loans:
            summary = _loan_plan_summary(loan, stored_plans.get(loan.id, ()))
            rows.append(
                (
                    *_emp_identity(employee),
                    loan.principal,
                    loan.outstanding,
                    loan.monthly_installment,
                    loan.installments,
                    loan.status,
                    _BASIS_LABELS[loan_basis(loan)],
                    summary["remaining_installments"],
                    summary["last_installment"] if summary["last_installment"] is not None else "",
                    summary["end_date"].isoformat() if summary["end_date"] else "",
                )
            )
        return list(columns), rows
    if report_name == "loan-statement":
        columns = (
            *_EMP_IDENTITY_COLS,
            "Loan ID",
            "Date",
            "Description",
            "Debit",
            "Credit",
            "Installment #",
            "Due date",
            "Principal",
            "Interest",
            "Payment",
            "Outstanding",
        )
        query = (
            select(LoanRow, EmployeeRow)
            .join(EmployeeRow, EmployeeRow.id == LoanRow.employee_id)
            .where(
                LoanRow.deleted_at.is_(None),
                *_employee_scope_clauses(
                    LoanRow.employee_id,
                    employee_ids=employee_ids,
                    departments=departments,
                    emp_departments=emp_departments,
                    sub_sections=sub_sections,
                ),
            )
            .order_by(EmployeeRow.code, LoanRow.created_at, LoanRow.id)
        )
        status_set = _merged_values(status, statuses)
        if status_set:
            query = query.where(LoanRow.status.in_(status_set))
        repo = LoanRepository(session)
        rows: list[tuple[Any, ...]] = []
        for loan, employee in session.execute(query):
            persisted = repo.schedule(loan.id)
            schedule: Sequence[LoanInstallment | LoanInstallmentRow] = persisted or _safe_plan(
                loan, loan.outstanding
            )
            opened = loan.first_due_date.isoformat()
            rows.append(
                (
                    *_emp_identity(employee),
                    loan.id,
                    opened,
                    "Loan opened",
                    loan.principal,
                    Decimal("0"),
                    "",
                    opened,
                    loan.principal,
                    Decimal("0"),
                    Decimal("0"),
                    loan.principal,
                )
            )
            for part in schedule:
                due = part.due_date.isoformat() if hasattr(part.due_date, "isoformat") else str(part.due_date)
                rows.append(
                    (
                        *_emp_identity(employee),
                        loan.id,
                        due,
                        f"EMI {part.number}",
                        part.payment,
                        Decimal("0"),
                        part.number,
                        due,
                        part.principal,
                        part.interest,
                        part.payment,
                        part.closing_balance,
                    )
                )
            payments = session.scalars(
                select(LoanPaymentRow)
                .where(
                    LoanPaymentRow.loan_id == loan.id,
                    LoanPaymentRow.deleted_at.is_(None),
                )
                .order_by(LoanPaymentRow.paid_on, LoanPaymentRow.id)
            )
            remaining = loan.principal
            for payment in payments:
                remaining = max(Decimal("0"), remaining - payment.amount)
                paid_on = payment.paid_on.isoformat()
                rows.append(
                    (
                        *_emp_identity(employee),
                        loan.id,
                        paid_on,
                        f"Payment {payment.reference or payment.id}",
                        Decimal("0"),
                        payment.amount,
                        "",
                        paid_on,
                        payment.amount,
                        Decimal("0"),
                        payment.amount,
                        remaining,
                    )
                )
        return list(columns), rows

    if report_name == "commission-details":
        columns = (
            *_EMP_IDENTITY_COLS,
            "Month",
            "Amount",
            "Currency",
            "Type",
            "Status",
            "Paid on",
            "Note",
            "Created by",
        )
        query = _commission_query(
            company_id=company_id,
            department=department,
            month_from=month_from,
            month_to=month_to,
            status=status,
            employee_ids=employee_ids,
            departments=departments,
            emp_departments=emp_departments,
            pay_groups=pay_groups,
            statuses=statuses,
            currencies=currencies,
        ).order_by(CommissionLineRow.period_month.desc(), EmployeeRow.code)
        rows = [
            (
                *_emp_identity(employee),
                line.period_month,
                line.amount,
                line.currency,
                line.commission_type,
                line.status,
                line.paid_on.isoformat() if line.paid_on else "",
                line.note,
                line.created_by or "",
            )
            for line, employee in session.execute(query)
        ]
        return list(columns), rows
    if report_name == "commission-summary":
        columns = (
            *_EMP_IDENTITY_COLS,
            "Entries",
            "First month",
            "Last month",
            "Total amount",
        )
        query = _commission_query(
            company_id=company_id,
            department=department,
            month_from=month_from,
            month_to=month_to,
            status=status,
            employee_ids=employee_ids,
            departments=departments,
            emp_departments=emp_departments,
            pay_groups=pay_groups,
            statuses=statuses,
            currencies=currencies,
        )
        grouped: dict[str, dict[str, Any]] = {}
        for line, employee in session.execute(query):
            code, name, dept, emp_dept, sub = _emp_identity(employee)
            bucket = grouped.setdefault(
                str(employee.id),
                {
                    "code": code,
                    "name": name,
                    "department": dept,
                    "emp_department": emp_dept,
                    "sub_section": sub,
                    "lines": 0,
                    "first": line.period_month,
                    "last": line.period_month,
                    "total": Decimal("0"),
                },
            )
            bucket["lines"] += 1
            bucket["first"] = min(bucket["first"], line.period_month)
            bucket["last"] = max(bucket["last"], line.period_month)
            bucket["total"] += line.amount or Decimal("0")
        rows = [
            (
                bucket["code"],
                bucket["name"],
                bucket["department"],
                bucket["emp_department"],
                bucket["sub_section"],
                bucket["lines"],
                bucket["first"],
                bucket["last"],
                bucket["total"],
            )
            for bucket in sorted(grouped.values(), key=lambda b: b["code"])
        ]
        return list(columns), rows

    if report_name in TT_REPORT_KINDS:
        return collect_tt_report_rows(
            session,
            report_name,
            date_from=date_from,
            date_to=date_to,
            company_id=company_id,
            department=department,
            departments=departments,
            emp_departments=emp_departments,
            period=period,
            as_of_date=as_of_date,
        )

    if report_name != "excess-recovery":
        raise ValueError(f"Unsupported report: {report_name}")
    # Recoverable from employee only — never COMPANY_PAID / ENTITLEMENT_AMOUNT /
    # SELF_PAID_FULL (product Excess = 0; nothing to chase).
    _NON_RECOVERY = (
        "COMPANY_PAID",
        "ENTITLEMENT_AMOUNT",
        "SELF_PAID_FULL",
        "EMPLOYEE_FULL",
    )
    _LOAN_OR_SELF = ("SELF_PAID", "CONVERT_TO_LOAN", "LOAN")
    columns = (
        "Travel date",
        *_EMP_IDENTITY_COLS,
        "Route",
        "Ticket cost",
        "Entitlement",
        "Loan",
        "Status",
    )
    query = (
        select(TicketRow, EmployeeRow)
        .join(EmployeeRow, EmployeeRow.id == TicketRow.employee_id)
        .where(
            TicketRow.deleted_at.is_(None),
            or_(
                TicketRow.excess_handling.is_(None),
                ~TicketRow.excess_handling.in_(_NON_RECOVERY),
            ),
            or_(
                TicketRow.excess_cost > 0,
                and_(
                    TicketRow.excess_handling.in_(_LOAN_OR_SELF),
                    TicketRow.employee_payable > 0,
                ),
                # Manual register rows store no excess/employee_payable: the company
                # fronted more than the pot — the above-pot share is recoverable.
                TicketRow.company_paid > TicketRow.entitlement,
            ),
            *_employee_scope_clauses(
                TicketRow.employee_id,
                employee_ids=employee_ids,
                departments=departments,
                emp_departments=emp_departments,
                sub_sections=sub_sections,
            ),
        )
        .order_by(TicketRow.travel_date.desc())
    )
    status_set = _merged_values(status, statuses)
    if status_set:
        query = query.where(TicketRow.status.in_(status_set))
    if date_from:
        query = query.where(TicketRow.travel_date >= date_from)
    if date_to:
        query = query.where(TicketRow.travel_date <= date_to)
    rows = []
    for ticket, employee in session.execute(query):
        fare = _allocation_ticket_fare(ticket)
        handling = (ticket.excess_handling or "").upper()
        emp_pay = _bhd3(ticket.employee_payable or 0)
        stored_excess = _bhd3(ticket.excess_cost or 0)
        if handling in {"SELF_PAID", "CONVERT_TO_LOAN", "LOAN"} and emp_pay > 0:
            recoverable = emp_pay
        elif stored_excess > 0:
            recoverable = stored_excess
        else:
            # Recover only what the company actually fronted above the pot — not the
            # employee's own counter share (company_paid == entitlement ⇒ nothing due).
            recoverable = _bhd3(
                max(
                    Decimal("0"),
                    _bhd3(ticket.company_paid or 0) - _bhd3(ticket.entitlement),
                )
            )
        if recoverable <= 0:
            continue
        rows.append(
            (
                ticket.travel_date.isoformat(),
                *_emp_identity(employee),
                f"{ticket.origin_code}-{ticket.destination_code}",
                fare,
                ticket.entitlement,
                recoverable,
                ticket.status,
            )
        )
    return list(columns), rows


def with_totals_row(
    columns: Sequence[str], rows: list[tuple[Any, ...]]
) -> list[tuple[Any, ...]]:
    """Append a grand-total row summing fully numeric columns.

    Follows the financial-report convention of a bold totals row closing the
    table; non-numeric columns stay blank and the first cell carries the label.
    """
    if not rows:
        return rows
    totals: list[Any] = []
    for idx in range(len(columns)):
        values = [row[idx] for row in rows if idx < len(row) and row[idx] not in (None, "")]
        if values and all(
            isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)
            for value in values
        ):
            totals.append(sum(values))
        else:
            totals.append("")
    totals[0] = "Total"
    return [*rows, tuple(totals)]


def report_aggregate_value(
    session: Session,
    report_name: ReportName,
    *,
    year: int | None = None,
    as_of_date: date | None = None,
    company_id: str | None = None,
    department: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    period: str | None = None,
    month_from: str | None = None,
    month_to: str | None = None,
    status: str | None = None,
    employee_id: str | None = None,
    designation: str | None = None,
    amount_min: Decimal | None = None,
    amount_max: Decimal | None = None,
    voucher_no: str | None = None,
    currency: str | None = None,
    group_by: str | None = None,
    pay_group: str | None = None,
    month: str | None = None,
    employee_ids: Sequence[str] | None = None,
    departments: Sequence[str] | None = None,
    pay_groups: Sequence[str] | None = None,
    statuses: Sequence[str] | None = None,
    currencies: Sequence[str] | None = None,
    sub_sections: Sequence[str] | None = None,
    bahraini: bool | str | None = None,
    company_ids: Sequence[str] | None = None,
    leave_statuses: Sequence[str] | None = None,
    one_way_purposes: Sequence[str] | None = None,
    emp_departments: Sequence[str] | None = None,
) -> int | Decimal:
    """Return the scalar KPI shown on report dashboard tiles."""
    # The reports router always forwards the full filter dict. Tile aggregates do not
    # slice by leave status / one-way purpose (row-level dims applied in collect_report_rows),
    # so accept them here for API parity without changing KPI semantics.
    _ = (leave_statuses, one_way_purposes)
    from airfare_management.application.tt_report_catalog import TT_REPORT_KINDS

    if month:
        month_from = month
        month_to = month

    if report_name == "commission-bi":
        clauses = _commission_bi_filters(
            company_id=company_id,
            department=department,
            designation=designation,
            employee_id=employee_id,
            month_from=month_from,
            month_to=month_to,
            status=status,
            amount_min=amount_min,
            amount_max=amount_max,
            voucher_no=voucher_no,
            currency=currency,
            pay_group=pay_group,
            employee_ids=employee_ids,
            departments=departments,
            pay_groups=pay_groups,
            statuses=statuses,
            currencies=currencies,
            emp_departments=emp_departments,
        )
        query = (
            select(func.coalesce(func.sum(CommissionLineRow.amount), 0))
            .join(EmployeeRow, EmployeeRow.id == CommissionLineRow.employee_id)
            .outerjoin(
                CommissionVoucherRow,
                CommissionVoucherRow.id == CommissionLineRow.voucher_id,
            )
            .where(*clauses)
        )
        return session.scalar(query) or Decimal("0")

    if report_name in {"commission-details", "commission-summary"}:
        query = select(func.coalesce(func.sum(CommissionLineRow.amount), 0)).where(
            CommissionLineRow.deleted_at.is_(None)
        )
        if company_id:
            query = query.where(CommissionLineRow.company_id == company_id)
        if month_from:
            query = query.where(CommissionLineRow.period_month >= month_from)
        if month_to:
            query = query.where(CommissionLineRow.period_month <= month_to)
        status_set = _merged_values(status, statuses)
        if status_set:
            query = query.where(CommissionLineRow.status.in_(status_set))
        employee_set = _uuid_set(employee_ids)
        if employee_set:
            query = query.where(CommissionLineRow.employee_id.in_(employee_set))
        currency_set = [c.upper() for c in (currencies or []) if c]
        if currency_set:
            query = query.where(CommissionLineRow.currency.in_(currency_set))
        department_set = _merged_values(department, departments)
        pay_group_set = _merged_values(None, pay_groups)
        emp_department_set = [d.strip() for d in (emp_departments or []) if str(d).strip()]
        if department_set or pay_group_set or emp_department_set:
            emp_query = select(EmployeeRow.id).where(EmployeeRow.deleted_at.is_(None))
            if department_set:
                emp_query = emp_query.where(EmployeeRow.department.in_(department_set))
            if emp_department_set:
                emp_query = emp_query.where(
                    EmployeeRow.emp_department.in_(list(dict.fromkeys(emp_department_set)))
                )
            if pay_group_set:
                emp_query = emp_query.where(EmployeeRow.pay_group.in_(pay_group_set))
            query = query.where(CommissionLineRow.employee_id.in_(emp_query))
        return session.scalar(query) or Decimal("0")

    if report_name in {
        "airfare-payable",
        "airfare-payable-summary",
        "airfare-payable-exceptions",
        "airfare-amount-balance",
    }:
        return airfare_payable_kpi(
            session,
            filters_from_report_kwargs(
                report_name,
                year=year,
                as_of_date=as_of_date,
                company_id=company_id,
                department=department,
                departments=departments,
                emp_departments=emp_departments,
                sub_sections=sub_sections,
                bahraini=bahraini,
                date_from=date_from,
                date_to=date_to,
            ),
        )
    if report_name in TT_REPORT_KINDS:
        _cols, rows = collect_report_rows(
            session,
            report_name,
            year=year,
            as_of_date=as_of_date,
            company_id=company_id,
            department=department,
            date_from=date_from,
            date_to=date_to,
            period=period,
            departments=departments,
            emp_departments=emp_departments,
        )
        return len(rows)
    if report_name == "employee-master":
        emp_query = (
            select(func.count())
            .select_from(EmployeeRow)
            .where(EmployeeRow.deleted_at.is_(None))
        )
        department_set = _merged_values(department, departments)
        if department_set:
            emp_query = emp_query.where(EmployeeRow.department.in_(department_set))
        emp_department_set = [d.strip() for d in (emp_departments or []) if str(d).strip()]
        if emp_department_set:
            emp_query = emp_query.where(
                EmployeeRow.emp_department.in_(list(dict.fromkeys(emp_department_set)))
            )
        pay_group_set = [p for p in (pay_groups or []) if p]
        if pay_group_set:
            emp_query = emp_query.where(EmployeeRow.pay_group.in_(pay_group_set))
        if designation:
            emp_query = emp_query.where(EmployeeRow.designation == designation)
        status_set = {s.lower() for s in _merged_values(status, statuses)}
        active_flags = {s for s in status_set if s in {"active", "inactive"}}
        if active_flags == {"active"}:
            emp_query = emp_query.where(EmployeeRow.active == True)  # noqa: E712
        elif active_flags == {"inactive"}:
            emp_query = emp_query.where(EmployeeRow.active == False)  # noqa: E712
        return session.scalar(emp_query) or 0
    if report_name in {"opening-balances", "entitlement-balance-summary"}:
        ob_query = (
            select(func.count())
            .select_from(OpeningBalanceRow)
            .join(EmployeeRow, EmployeeRow.id == OpeningBalanceRow.employee_id)
            .where(
                OpeningBalanceRow.deleted_at.is_(None),
                *_employee_scope_clauses(
                    OpeningBalanceRow.employee_id,
                    employee_ids=employee_ids,
                    departments=departments,
                    emp_departments=emp_departments,
                    pay_groups=pay_groups,
                ),
            )
        )
        if year:
            ob_query = ob_query.where(OpeningBalanceRow.balance_year == year)
        return session.scalar(ob_query) or 0
    if report_name == "entitlements":
        ent_query = (
            select(func.count())
            .select_from(EntitlementRateRow)
            .where(EntitlementRateRow.deleted_at.is_(None))
        )
        if date_from:
            ent_query = ent_query.where(
                (EntitlementRateRow.effective_to.is_(None))
                | (EntitlementRateRow.effective_to >= date_from)
            )
        if date_to:
            ent_query = ent_query.where(EntitlementRateRow.effective_from <= date_to)
        return session.scalar(ent_query) or 0
    if report_name in {
        "ticket-register",
        "booking-register",
        "travel-summary",
        "ticket-cost",
        "ticket-standard",
    }:
        tk_query = (
            select(func.count())
            .select_from(TicketRow)
            .join(EmployeeRow, EmployeeRow.id == TicketRow.employee_id)
            .where(
                TicketRow.deleted_at.is_(None),
                *_ticket_scope_clauses(
                    employee_ids=employee_ids,
                    departments=departments,
                    emp_departments=emp_departments,
                    sub_sections=sub_sections,
                    company_id=company_id,
                    company_ids=company_ids,
                ),
            )
        )
        status_set = _merged_values(status, statuses)
        if status_set:
            tk_query = tk_query.where(TicketRow.status.in_(status_set))
        date_from, date_to = _travel_window(date_from, date_to, month_from, month_to)
        if date_from:
            tk_query = tk_query.where(TicketRow.travel_date >= date_from)
        if date_to:
            tk_query = tk_query.where(TicketRow.travel_date <= date_to)
        return session.scalar(tk_query) or 0
    if report_name == "loan-outstanding":
        lo_query = (
            select(func.coalesce(func.sum(LoanRow.outstanding), 0))
            .select_from(LoanRow)
            .join(EmployeeRow, EmployeeRow.id == LoanRow.employee_id)
            .where(
                LoanRow.deleted_at.is_(None),
                *_employee_scope_clauses(
                    LoanRow.employee_id,
                    employee_ids=employee_ids,
                    departments=departments,
                    emp_departments=emp_departments,
                    pay_groups=pay_groups,
                    sub_sections=sub_sections,
                ),
            )
        )
        status_set = _merged_values(status, statuses)
        if status_set:
            lo_query = lo_query.where(LoanRow.status.in_(status_set))
        return session.scalar(lo_query) or Decimal("0")
    if report_name in {"loan-statement", "loan-recovery-ledger"}:
        ls_query = (
            select(func.count())
            .select_from(LoanRow)
            .join(EmployeeRow, EmployeeRow.id == LoanRow.employee_id)
            .where(
                LoanRow.deleted_at.is_(None),
                *_employee_scope_clauses(
                    LoanRow.employee_id,
                    employee_ids=employee_ids,
                    departments=departments,
                    emp_departments=emp_departments,
                    sub_sections=sub_sections,
                ),
            )
        )
        status_set = _merged_values(status, statuses)
        if status_set:
            ls_query = ls_query.where(LoanRow.status.in_(status_set))
        return session.scalar(ls_query) or 0
    if report_name == "liability-projections":
        lp_query = (
            select(func.coalesce(func.sum(LoanRow.outstanding), 0))
            .select_from(LoanRow)
            .join(EmployeeRow, EmployeeRow.id == LoanRow.employee_id)
            .where(
                LoanRow.deleted_at.is_(None),
                LoanRow.status.in_(("active", "deferred")),
                *_employee_scope_clauses(
                    LoanRow.employee_id,
                    employee_ids=employee_ids,
                    departments=departments,
                    emp_departments=emp_departments,
                    sub_sections=sub_sections,
                ),
            )
        )
        status_set = _merged_values(status, statuses)
        if status_set:
            lp_query = lp_query.where(LoanRow.status.in_(status_set))
        return session.scalar(lp_query) or Decimal("0")
    # excess-recovery KPI — recoverable employee amounts only (not company/entitlement).
    _NON_RECOVERY_KPI = (
        "COMPANY_PAID",
        "ENTITLEMENT_AMOUNT",
        "SELF_PAID_FULL",
        "EMPLOYEE_FULL",
    )
    _LOAN_OR_SELF_KPI = ("SELF_PAID", "CONVERT_TO_LOAN", "LOAN")
    # Prefer excess_cost (Loan KPI) when > 0 — new Make loan stores employee_payable=0.
    er_query = (
        select(
            func.coalesce(
                func.sum(
                    func.coalesce(
                        func.nullif(TicketRow.excess_cost, 0),
                        func.nullif(TicketRow.employee_payable, 0),
                        # Manual register rows: company fronted above the pot.
                        case(
                            (
                                TicketRow.company_paid > TicketRow.entitlement,
                                TicketRow.company_paid - TicketRow.entitlement,
                            ),
                            else_=None,
                        ),
                        0,
                    )
                ),
                0,
            )
        )
        .select_from(TicketRow)
        .join(EmployeeRow, EmployeeRow.id == TicketRow.employee_id)
        .where(
            TicketRow.deleted_at.is_(None),
            or_(
                TicketRow.excess_handling.is_(None),
                ~TicketRow.excess_handling.in_(_NON_RECOVERY_KPI),
            ),
            or_(
                TicketRow.excess_cost > 0,
                and_(
                    TicketRow.excess_handling.in_(_LOAN_OR_SELF_KPI),
                    TicketRow.employee_payable > 0,
                ),
                TicketRow.company_paid > TicketRow.entitlement,
            ),
            *_employee_scope_clauses(
                TicketRow.employee_id,
                employee_ids=employee_ids,
                departments=departments,
                emp_departments=emp_departments,
                sub_sections=sub_sections,
            ),
        )
    )
    status_set = _merged_values(status, statuses)
    if status_set:
        er_query = er_query.where(TicketRow.status.in_(status_set))
    if date_from:
        er_query = er_query.where(TicketRow.travel_date >= date_from)
    if date_to:
        er_query = er_query.where(TicketRow.travel_date <= date_to)
    return session.scalar(er_query) or Decimal("0")
