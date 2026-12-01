"""Analytics reports benchmarked on leading HCM and travel-expense products.

travel-spend-trend     SAP Concur "Airfare Summary": monthly spend, average fare and trend.
top-routes             SAP Concur "Top City Pairs": trips, average fare and spend share per route.
ticket-cost-anomalies  Robust outliers by median absolute deviation (Leys et al. 2013;
                       Iglewicz & Hoaglin 1993): 2.5 = review, 3.5 = outlier.
travel-gap             Employees longest without an air ticket (entitlement building up unused).
document-expiry        GCC HRMS 90/60/30-day passport and visa expiry bands.
headcount-summary      Zoho People / BambooHR headcount and diversity by department.
service-milestones     Work anniversaries and probation ends inside a date window.
loan-arrears           Loan balance behind its EMI schedule, aged 1-30 / 31-60 / 61-90 / 90+ days.

Every report also returns headline "insights" (Power BI style cards), including data-quality
gaps such as employees with no passport expiry recorded.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from airfare_management.application.loan_terms import fallback_plan
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.repositories import LoanRepository
from airfare_management.infrastructure.schema import LoanRow, TicketRow

INSIGHT_REPORTS: dict[str, str] = {
    "travel-spend-trend": "Travel Spend Trend",
    "top-routes": "Top Routes (City Pairs)",
    "ticket-cost-anomalies": "Ticket Cost Anomalies",
    "travel-gap": "Employees Without Recent Travel",
    "document-expiry": "Passport and Visa Expiry",
    "headcount-summary": "Headcount and Diversity",
    "service-milestones": "Service Milestones and Probation",
    "loan-arrears": "Loan Arrears Aging",
}

REVIEW_SCORE = 2.5
OUTLIER_SCORE = 3.5
MIN_PEER_GROUP = 5
SERVICE_MILESTONES = (1, 2, 3, 5, 10, 15, 20, 25, 30)
_MILLS = Decimal("0.001")


@dataclass
class InsightResult:
    columns: list[str]
    rows: list[tuple[Any, ...]]
    insights: list[dict[str, Any]] = field(default_factory=list)


def _money(value: Decimal | int | float | None) -> Decimal:
    return Decimal(str(value or 0)).quantize(_MILLS)


def _card(label: str, value: Any, tone: str = "neutral") -> dict[str, Any]:
    return {"label": label, "value": value, "tone": tone}


def _scope(
    employee_column: Any,
    employee_ids: Sequence[str] | None,
    departments: Sequence[str] | None,
    pay_groups: Sequence[str] | None = None,
    emp_departments: Sequence[str] | None = None,
) -> list[Any]:
    from airfare_management.application.reporting import _employee_scope_clauses

    return _employee_scope_clauses(
        employee_column,
        employee_ids=employee_ids,
        departments=departments,
        pay_groups=pay_groups,
        emp_departments=emp_departments,
    )


def _active_employees(
    session: Session,
    employee_ids,
    departments,
    pay_groups,
    emp_departments: Sequence[str] | None = None,
) -> list[EmployeeRow]:
    query = (
        select(EmployeeRow)
        .where(EmployeeRow.deleted_at.is_(None), EmployeeRow.active == True)  # noqa: E712 - MSSQL needs = 1
        .where(*_scope(EmployeeRow.id, employee_ids, departments, pay_groups, emp_departments))
        .order_by(EmployeeRow.code)
    )
    return list(session.scalars(query))


def _tickets(session: Session, f: dict[str, Any]) -> list[tuple[TicketRow, EmployeeRow]]:
    query = (
        select(TicketRow, EmployeeRow)
        .join(EmployeeRow, EmployeeRow.id == TicketRow.employee_id)
        .where(TicketRow.deleted_at.is_(None), TicketRow.status != "rejected")
        .where(
            *_scope(
                TicketRow.employee_id,
                f.get("employee_ids"),
                f.get("departments"),
                emp_departments=f.get("emp_departments"),
            )
        )
        .order_by(TicketRow.travel_date)
    )
    if f.get("statuses"):
        query = query.where(TicketRow.status.in_(f["statuses"]))
    if f.get("date_from"):
        query = query.where(TicketRow.travel_date >= f["date_from"])
    if f.get("date_to"):
        query = query.where(TicketRow.travel_date <= f["date_to"])
    return [(t, e) for t, e in session.execute(query)]


def _ticket_fare(ticket: TicketRow) -> Decimal:
    """Allocation fare (recovers historical ENTITLEMENT_AMOUNT caps)."""
    from airfare_management.application.reporting import _allocation_ticket_fare

    return _allocation_ticket_fare(ticket)


def _excess(ticket: TicketRow) -> Decimal:
    handling = (ticket.excess_handling or "").strip().upper()
    # Self paid (full ticket): no recoverable excess — pot was not drawn.
    if handling in {"SELF_PAID_FULL", "EMPLOYEE_FULL"}:
        return Decimal("0")
    fare = _ticket_fare(ticket)
    drawn = Decimal(str(ticket.entitlement or 0))
    stored = Decimal(str(getattr(ticket, "excess_amount", None) or ticket.excess_cost or 0))
    # Prefer fare − pot when fare was recovered above stored cost.
    computed = fare - drawn if fare > drawn else Decimal("0")
    return computed if computed > 0 else stored


def _years_between(start: date, end: date) -> float:
    return round((end - start).days / 365.25, 1)


def _anniversary(start: date, years: int) -> date:
    try:
        return start.replace(year=start.year + years)
    except ValueError:  # 29 February in a non-leap year
        return start.replace(year=start.year + years, day=28)


def travel_spend_trend(session: Session, f: dict[str, Any]) -> InsightResult:
    columns = ["Month", "Trips", "Travellers", "Ticket cost", "Company paid", "Excess",
               "Average fare", "Change vs prior month %", "3-month average"]
    months: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"trips": 0, "people": set(), "cost": Decimal(0), "paid": Decimal(0), "excess": Decimal(0)}
    )
    for ticket, employee in _tickets(session, f):
        bucket = months[ticket.travel_date.strftime("%Y-%m")]
        bucket["trips"] += 1
        bucket["people"].add(employee.id)
        bucket["cost"] += _ticket_fare(ticket)
        bucket["paid"] += ticket.company_paid or 0
        bucket["excess"] += _excess(ticket)
    rows: list[tuple[Any, ...]] = []
    costs: list[Decimal] = []
    for month in sorted(months):
        b = months[month]
        prior = costs[-1] if costs else None
        costs.append(b["cost"])
        change = round(float((b["cost"] - prior) / prior * 100), 1) if prior else ""
        window = costs[-3:]
        rows.append((month, b["trips"], len(b["people"]), _money(b["cost"]), _money(b["paid"]),
                     _money(b["excess"]), _money(b["cost"] / b["trips"]), change,
                     _money(sum(window) / len(window))))
    trips = sum(r[1] for r in rows)
    total = sum((r[3] for r in rows), Decimal(0))
    insights = [_card("Total ticket cost", _money(total)), _card("Trips", trips),
                _card("Average fare", _money(total / trips) if trips else "-")]
    if len(costs) >= 3:
        slope = statistics.linear_regression(range(len(costs)), [float(c) for c in costs]).slope
        insights.append(_card("Trend per month", f"{'+' if slope >= 0 else ''}{slope:,.3f}",
                              "warning" if slope > 0 else "success"))
    if rows:
        busiest = max(rows, key=lambda r: r[3])
        insights.append(_card("Highest-spend month", busiest[0]))
    return InsightResult(columns, rows, insights)


def top_routes(session: Session, f: dict[str, Any]) -> InsightResult:
    columns = ["Route", "Trips", "Travellers", "Total cost", "Average fare", "Lowest", "Highest",
               "Share of spend %"]
    routes: dict[str, list[tuple[Decimal, Any]]] = defaultdict(list)
    for ticket, employee in _tickets(session, f):
        routes[f"{ticket.origin_code}-{ticket.destination_code}"].append((_ticket_fare(ticket), employee.id))
    grand = sum((c for items in routes.values() for c, _ in items), Decimal(0))
    rows = []
    for route, items in routes.items():
        costs = [c for c, _ in items]
        total = sum(costs, Decimal(0))
        share = round(float(total / grand * 100), 1) if grand else 0.0
        rows.append((route, len(items), len({e for _, e in items}), _money(total),
                     _money(total / len(items)), _money(min(costs)), _money(max(costs)), share))
    rows.sort(key=lambda r: r[3], reverse=True)
    insights = [_card("Routes flown", len(rows))]
    if rows:
        insights.append(_card("Top route", f"{rows[0][0]} ({rows[0][1]} trips)"))
        top3 = round(sum(r[7] for r in rows[:3]), 1)
        insights.append(_card("Top 3 routes share", f"{top3}%", "warning" if top3 >= 80 else "neutral"))
    return InsightResult(columns, rows, insights)


def _robust_scores(values: list[float]) -> tuple[float, list[float]] | None:
    median = statistics.median(values)
    deviations = [abs(v - median) for v in values]
    mad = statistics.median(deviations)
    if mad > 0:
        return median, [0.6745 * (v - median) / mad for v in values]
    mean_ad = statistics.fmean(deviations)
    if mean_ad > 0:  # more than half the values identical: Iglewicz-Hoaglin mean-AD form
        return median, [(v - median) / (1.253314 * mean_ad) for v in values]
    return None


def ticket_cost_anomalies(session: Session, f: dict[str, Any]) -> InsightResult:
    columns = ["Travel date", "Employee Code", "Employee Name", "Department", "Emp. Department",
               "Sub Section",
               "Route", "Ticket cost", "Peer median",
               "Times median", "Robust score", "Compared with", "Finding", "Status"]
    tickets = _tickets(session, f)
    insights = [_card("Tickets analysed", len(tickets)),
                _card("Method", f"Median absolute deviation; review at {REVIEW_SCORE}, outlier at {OUTLIER_SCORE}")]
    if len(tickets) < MIN_PEER_GROUP:
        insights.append(_card("Status", f"Needs at least {MIN_PEER_GROUP} tickets", "warning"))
        return InsightResult(columns, [], insights)
    by_route: dict[str, list[tuple[TicketRow, EmployeeRow]]] = defaultdict(list)
    for item in tickets:
        by_route[f"{item[0].origin_code}-{item[0].destination_code}"].append(item)
    groups: list[tuple[str, list[tuple[TicketRow, EmployeeRow]]]] = []
    pooled: list[tuple[TicketRow, EmployeeRow]] = []
    for route, items in by_route.items():
        if len(items) >= MIN_PEER_GROUP:
            groups.append((f"Same route ({len(items)} tickets)", items))
        else:
            pooled.extend(items)
    if pooled:
        groups.append((f"All small routes ({len(pooled)} tickets)", pooled))
    rows = []
    for label, items in groups:
        if len(items) < MIN_PEER_GROUP:
            continue
        scored = _robust_scores([float(_ticket_fare(t)) for t, _ in items])
        if scored is None:
            continue
        median, scores = scored
        for (ticket, employee), score in zip(items, scores, strict=True):
            if abs(score) < REVIEW_SCORE:
                continue
            level = "Outlier" if abs(score) >= OUTLIER_SCORE else "Review"
            finding = f"{level}: unusually {'high' if score > 0 else 'low'} fare"
            fare = float(_ticket_fare(ticket))
            ratio = round(fare / median, 2) if median else ""
            rows.append((ticket.travel_date.isoformat(), employee.code, employee.full_name,
                         employee.department or "", (getattr(employee, "emp_department", None) or "") or "",
                         getattr(employee, "sub_section", None) or "",
                         f"{ticket.origin_code}-{ticket.destination_code}", _money(fare),
                         _money(median), ratio, round(score, 2), label, finding, ticket.status))
    rows.sort(key=lambda r: abs(r[10]), reverse=True)
    outliers = sum(1 for r in rows if r[12].startswith("Outlier"))
    insights.insert(1, _card("Flagged for review", len(rows), "warning" if rows else "success"))
    insights.insert(2, _card("Strong outliers", outliers, "danger" if outliers else "success"))
    return InsightResult(columns, rows, insights)


def travel_gap(session: Session, f: dict[str, Any]) -> InsightResult:
    columns = ["Employee Code", "Employee Name", "Department", "Emp. Department", "Sub Section",
               "Join date", "Last ticket", "Days since last ticket", "Years of service", "Band"]
    as_of = f.get("as_of_date") or date.today()
    last_trip = dict(
        session.execute(
            select(TicketRow.employee_id, func.max(TicketRow.travel_date))
            .where(TicketRow.deleted_at.is_(None), TicketRow.status.notin_(("rejected", "draft")),
                   TicketRow.travel_date <= as_of)
            .group_by(TicketRow.employee_id)
        ).all()
    )
    rows = []
    never = 0
    for emp in _active_employees(
        session, f.get("employee_ids"), f.get("departments"), f.get("pay_groups"),
        f.get("emp_departments"),
    ):
        candidates = [d for d in (last_trip.get(emp.id), emp.last_airticket_date) if d and d <= as_of]
        last = max(candidates) if candidates else None
        start = last or emp.join_date
        days = (as_of - start).days
        if last is None:
            never += 1
        band = "Over 2 years" if days > 730 else "1-2 years" if days > 365 else "Under 1 year"
        rows.append((emp.code, emp.full_name, emp.department or "",
                     (getattr(emp, "emp_department", None) or "") or "",
                     getattr(emp, "sub_section", None) or "",
                     emp.join_date.isoformat(),
                     last.isoformat() if last else "Never", days, _years_between(emp.join_date, as_of), band))
    rows.sort(key=lambda r: r[7], reverse=True)
    over2 = sum(1 for r in rows if r[9] == "Over 2 years")
    insights = [_card("Employees", len(rows)), _card("Never travelled", never, "warning" if never else "success"),
                _card("Over 2 years without a ticket", over2, "danger" if over2 else "success")]
    if rows:
        insights.append(_card("Average days since last ticket", round(statistics.fmean(r[7] for r in rows))))
    return InsightResult(columns, rows, insights)


def document_expiry(session: Session, f: dict[str, Any]) -> InsightResult:
    columns = ["Employee Code", "Employee Name", "Department", "Emp. Department", "Sub Section",
               "Nationality", "Document", "Number", "Expiry date", "Days left", "Band"]
    today = date.today()
    horizon = f.get("date_to") or today + timedelta(days=90)
    rows = []
    missing = {"Passport": 0, "Visa": 0}
    employees = _active_employees(
        session, f.get("employee_ids"), f.get("departments"), f.get("pay_groups"),
        f.get("emp_departments"),
    )
    for emp in employees:
        for doc, number, expiry in (("Passport", emp.passport_no, emp.passport_expiry),
                                    ("Visa", emp.visa_no, emp.visa_expiry)):
            if expiry is None:
                missing[doc] += 1
                continue
            if expiry > horizon:
                continue
            left = (expiry - today).days
            band = ("Expired" if left < 0 else "Within 30 days" if left <= 30
                    else "Within 60 days" if left <= 60 else "Within 90 days" if left <= 90 else "Later")
            rows.append((emp.code, emp.full_name, emp.department or "",
                         (getattr(emp, "emp_department", None) or "") or "",
                         getattr(emp, "sub_section", None) or "", emp.nationality, doc, number or "",
                         expiry.isoformat(), left, band))
    rows.sort(key=lambda r: r[9])
    expired = sum(1 for r in rows if r[10] == "Expired")
    soon = sum(1 for r in rows if r[10] == "Within 30 days")
    insights = [_card("Expired", expired, "danger" if expired else "success"),
                _card("Expiring within 30 days", soon, "warning" if soon else "success"),
                _card("Checked up to", horizon.isoformat())]
    for doc, count in missing.items():
        if count:
            insights.append(_card(f"No {doc.lower()} expiry recorded", f"{count} of {len(employees)}", "warning"))
    return InsightResult(columns, rows, insights)


def headcount_summary(session: Session, f: dict[str, Any]) -> InsightResult:
    columns = ["Department", "Headcount", "Share %", "Male", "Female", "Nationalities",
               "Average tenure (years)", "Average age", "Joined last 12 months", "In probation"]
    today = date.today()
    employees = _active_employees(
        session, None, f.get("departments"), f.get("pay_groups"), f.get("emp_departments")
    )
    groups: dict[str, list[EmployeeRow]] = defaultdict(list)
    for emp in employees:
        groups[emp.department.strip() or "Unassigned"].append(emp)

    def summarise(name: str, people: list[EmployeeRow]) -> tuple[Any, ...]:
        genders = [(p.gender or "").strip().lower()[:1] for p in people]
        ages = [_years_between(p.date_of_birth, today) for p in people if p.date_of_birth]
        return (name, len(people), round(len(people) / len(employees) * 100, 1),
                genders.count("m"), genders.count("f"),
                len({p.nationality.strip() for p in people if p.nationality.strip()}),
                round(statistics.fmean(_years_between(p.join_date, today) for p in people), 1),
                round(statistics.fmean(ages), 1) if ages else "",
                sum(1 for p in people if (today - p.join_date).days <= 365),
                sum(1 for p in people if p.probation_end_date and p.probation_end_date >= today))

    rows = [summarise(name, people) for name, people in sorted(groups.items(), key=lambda g: -len(g[1]))]
    if employees:
        rows.append(summarise("All departments", employees))
    no_gender = sum(1 for p in employees if not (p.gender or "").strip())
    insights = [_card("Active headcount", len(employees)), _card("Departments", len(groups))]
    if employees:
        insights.append(_card("Nationalities", rows[-1][5]))
        insights.append(_card("Average tenure (years)", rows[-1][6]))
    if no_gender:
        insights.append(_card("Gender not recorded", f"{no_gender} of {len(employees)}", "warning"))
    return InsightResult(columns, rows, insights)


def service_milestones(session: Session, f: dict[str, Any]) -> InsightResult:
    columns = ["Date", "Days away", "Employee Code", "Employee Name", "Department",
               "Emp. Department", "Sub Section", "Event"]
    today = date.today()
    start = f.get("date_from") or today
    end = f.get("date_to") or start + timedelta(days=60)
    rows = []
    for emp in _active_employees(
        session, None, f.get("departments"), f.get("pay_groups"), f.get("emp_departments")
    ):
        for years in SERVICE_MILESTONES:
            when = _anniversary(emp.join_date, years)
            if start <= when <= end:
                rows.append((when.isoformat(), (when - today).days, emp.code, emp.full_name,
                             emp.department or "", (getattr(emp, "emp_department", None) or "") or "",
                             getattr(emp, "sub_section", None) or "",
                             f"{years} year{'s' if years > 1 else ''} of service"))
        if emp.probation_end_date and start <= emp.probation_end_date <= end:
            rows.append((emp.probation_end_date.isoformat(), (emp.probation_end_date - today).days, emp.code,
                         emp.full_name, emp.department or "",
                         (getattr(emp, "emp_department", None) or "") or "",
                         getattr(emp, "sub_section", None) or "",
                         "Probation ends - confirm or extend"))
    rows.sort(key=lambda r: r[0])
    probation = sum(1 for r in rows if r[6].startswith("Probation"))
    return InsightResult(columns, rows, [
        _card("Window", f"{start.isoformat()} to {end.isoformat()}"),
        _card("Work anniversaries", len(rows) - probation),
        _card("Probation reviews due", probation, "warning" if probation else "neutral"),
    ])


def loan_arrears(session: Session, f: dict[str, Any]) -> InsightResult:
    columns = ["Employee Code", "Employee Name", "Department", "Emp. Department", "Sub Section",
               "Loan", "Monthly EMI",
               "Installments due", "Scheduled balance", "Actual outstanding", "Arrears",
               "Installments behind", "Oldest unpaid due", "Days past due", "Aging"]
    as_of = f.get("as_of_date") or date.today()
    statuses = f.get("statuses") or ["active"]
    query = (
        select(LoanRow, EmployeeRow)
        .join(EmployeeRow, EmployeeRow.id == LoanRow.employee_id)
        .where(LoanRow.deleted_at.is_(None), LoanRow.status.in_(statuses))
        .where(*_scope(
            LoanRow.employee_id, f.get("employee_ids"), f.get("departments"),
            None, f.get("emp_departments"),
        ))
        .order_by(EmployeeRow.code)
    )
    repo = LoanRepository(session)
    rows = []
    checked = 0
    for loan, emp in session.execute(query):
        checked += 1
        schedule = repo.schedule(loan.id) or fallback_plan(loan)
        due = [p for p in schedule if p.due_date <= as_of]
        if not due:
            continue
        outstanding = Decimal(loan.outstanding or 0)
        scheduled = Decimal(due[-1].closing_balance)
        arrears = outstanding - scheduled
        if arrears <= Decimal("0.0005"):
            continue
        emi = Decimal(loan.monthly_installment or 0)
        behind = int((arrears / emi).to_integral_value(rounding=ROUND_CEILING)) if emi > 0 else ""
        oldest = next(p.due_date for p in due if Decimal(p.closing_balance) < outstanding - Decimal("0.0005"))
        days = (as_of - oldest).days
        aging = "90+ days" if days > 90 else "61-90 days" if days > 60 else "31-60 days" if days > 30 else "1-30 days"
        rows.append((emp.code, emp.full_name, emp.department or "",
                     (getattr(emp, "emp_department", None) or "") or "",
                     getattr(emp, "sub_section", None) or "",
                     loan.loan_number or loan.id, _money(emi), len(due),
                     _money(scheduled), _money(outstanding), _money(arrears), behind, oldest.isoformat(), days, aging))
    rows.sort(key=lambda r: r[13], reverse=True)
    total = sum((r[10] for r in rows), Decimal(0))
    severe = sum(1 for r in rows if r[14] == "90+ days")
    share = f"{round(len(rows) / checked * 100)}%" if checked else "-"
    return InsightResult(columns, rows, [
        _card("Loans in arrears", f"{len(rows)} of {checked}", "warning" if rows else "success"),
        _card("Total arrears", _money(total), "warning" if total else "success"),
        _card("Over 90 days", severe, "danger" if severe else "success"),
        _card("Share of loans behind", share),
    ])


_COLLECTORS = {
    "travel-spend-trend": travel_spend_trend,
    "top-routes": top_routes,
    "ticket-cost-anomalies": ticket_cost_anomalies,
    "travel-gap": travel_gap,
    "document-expiry": document_expiry,
    "headcount-summary": headcount_summary,
    "service-milestones": service_milestones,
    "loan-arrears": loan_arrears,
}


def collect_insight_report(session: Session, report_name: str, **filters: Any) -> InsightResult:
    """Rows plus headline insights for one analytics report."""
    result = _COLLECTORS[report_name](session, filters)
    if not result.rows:
        result.insights.append(_card("Rows", 0))
    return result


__all__ = ["INSIGHT_REPORTS", "InsightResult", "collect_insight_report"]
