"""Dashboard report widgets: read-only aggregates scoped by role and hidden screens."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Set
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Row, Select, func, select
from sqlalchemy.orm import Session

from airfare_management.application.nav_badges import (
    EMPLOYEE_VIEWERS,
    ESS_STAFF,
    TICKET_APPROVERS,
)
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.schema import (
    EssRequestRow,
    LoanPaymentRow,
    LoanRow,
    TicketRow,
    format_display_code,
)
from airfare_management.infrastructure.time_tracking_schema import TtAttendanceDayRow

FINANCE_VIEWERS = TICKET_APPROVERS | {"auditor"}
UNSPENT_TICKET_STATUSES = ("draft", "rejected")
SPEND_MONTHS = 12
RECOVERY_MONTHS = 6
ATTENDANCE_DAYS = 14
EXPIRY_WINDOW_DAYS = 60
UPCOMING_TRAVEL_DAYS = 30
NEW_JOINER_DAYS = 90
TOP_N = 8
LIST_LIMIT = 8
# A missing punch still proves the employee came in (today's rows lack the out-punch until evening).
ATTENDED = ("Present", "Late", "Half Day", "Missing Punch")
SCHEDULED = (*ATTENDED, "Absent")
ZERO = Decimal("0")


def _money(value: Decimal | int | None) -> str:
    return str(Decimal(value or 0).quantize(Decimal("0.001")))


def _rows(session: Session, query: Select[Any]) -> list[Row[Any]]:
    """Fetch eagerly: MSSQL without MARS rejects a new query while a result set is still open."""
    return list(session.execute(query).all())


def _month_starts(today: date, count: int) -> list[date]:
    year, month = today.year, today.month
    months: list[date] = []
    for _ in range(count):
        months.append(date(year, month, 1))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return months[::-1]


def _month_key(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def _active_employee() -> tuple[Any, ...]:
    return (EmployeeRow.deleted_at.is_(None), EmployeeRow.active == True)  # noqa: E712 - MSSQL needs = 1


def _ranked(rows: Iterable[tuple[str | None, int]], top: int = TOP_N) -> list[dict[str, Any]]:
    """Top groups by count, with the remainder folded into one ``Other`` bucket."""
    counts: dict[str, int] = defaultdict(int)
    for name, count in rows:
        counts[(name or "").strip() or "Unassigned"] += int(count)
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    head = [{"name": name, "count": count} for name, count in ordered[:top]]
    rest = sum(count for _, count in ordered[top:])
    if rest:
        head.append({"name": "Other", "count": rest})
    return head


def _airfare(session: Session, today: date) -> dict[str, Any]:
    live = (TicketRow.deleted_at.is_(None),)
    spent = (*live, TicketRow.status.notin_(UNSPENT_TICKET_STATUSES))
    months = _month_starts(today, SPEND_MONTHS)
    buckets = {_month_key(m): {"tickets": 0, "cost": ZERO, "company_paid": ZERO} for m in months}
    rows = _rows(
        session,
        select(TicketRow.travel_date, TicketRow.ticket_cost, TicketRow.company_paid).where(
            *spent, TicketRow.travel_date >= months[0], TicketRow.travel_date <= today
        ),
    )
    for travel_date, cost, paid in rows:
        bucket = buckets.get(_month_key(travel_date))
        if bucket is not None:
            bucket["tickets"] += 1
            bucket["cost"] += cost or ZERO
            bucket["company_paid"] += paid or ZERO

    year_start = date(today.year, 1, 1)
    ytd = session.scalar(
        select(func.coalesce(func.sum(TicketRow.company_paid), 0)).where(
            *spent, TicketRow.travel_date >= year_start, TicketRow.travel_date <= today
        )
    )
    by_status = _rows(
        session,
        select(TicketRow.status, func.count(), func.coalesce(func.sum(TicketRow.ticket_cost), 0))
        .where(*live)
        .group_by(TicketRow.status),
    )
    destinations = _rows(
        session,
        select(
            TicketRow.destination_code,
            func.count(),
            func.coalesce(func.sum(TicketRow.ticket_cost), 0),
        )
        .where(*spent, TicketRow.travel_date >= today - timedelta(days=365))
        .group_by(TicketRow.destination_code)
        .order_by(func.count().desc(), TicketRow.destination_code)
        .limit(TOP_N),
    )
    horizon = today + timedelta(days=UPCOMING_TRAVEL_DAYS)
    upcoming_filter = (
        *live,
        TicketRow.status != "rejected",
        TicketRow.travel_date >= today,
        TicketRow.travel_date <= horizon,
    )
    upcoming = _rows(
        session,
        select(
            TicketRow.id,
            TicketRow.ticket_number,
            TicketRow.travel_date,
            TicketRow.destination_code,
            TicketRow.status,
            EmployeeRow.full_name,
            EmployeeRow.code,
        )
        .join(EmployeeRow, EmployeeRow.id == TicketRow.employee_id)
        .where(*upcoming_filter)
        .order_by(TicketRow.travel_date, EmployeeRow.full_name)
        .limit(LIST_LIMIT),
    )
    amount_balance = _amount_balance_total(session, today)
    return {
        "spend_ytd": _money(ytd),
        "amount_balance": amount_balance,
        "monthly": [
            {
                "month": key,
                "tickets": value["tickets"],
                "cost": _money(value["cost"]),
                "company_paid": _money(value["company_paid"]),
            }
            for key, value in buckets.items()
        ],
        "by_status": [
            {"status": status or "draft", "count": int(count), "amount": _money(amount)}
            for status, count, amount in by_status
        ],
        "top_destinations": [
            {"code": code, "count": int(count), "amount": _money(amount)}
            for code, count, amount in destinations
        ],
        "upcoming_count": int(
            session.scalar(select(func.count()).select_from(TicketRow).where(*upcoming_filter)) or 0
        ),
        "upcoming": [
            {
                "id": ticket_id,
                "ticket_code": format_display_code("T", number),
                "travel_date": travel_date.isoformat(),
                "days": (travel_date - today).days,
                "destination": destination,
                "status": status,
                "employee": name,
                "employee_code": code,
            }
            for ticket_id, number, travel_date, destination, status, name, code in upcoming
        ],
    }


def _amount_balance_total(session: Session, today: date) -> str:
    """Sum Total Available Funds (excl. Bahraini — locals are not on airfare entitlement)."""
    try:
        from airfare_management.application.airfare_payable import (
            AirfarePayableFilters,
            airfare_payable_kpi,
        )

        total = airfare_payable_kpi(
            session,
            AirfarePayableFilters(
                variant="amount_balance",
                as_of_date=today,
                date_to=today,
                bahraini_mode="exclude",
            ),
        )
        return _money(total)
    except Exception:
        # Dashboard must stay up if rates/policy are incomplete for some employees.
        return _money(ZERO)


def _people(session: Session, today: date) -> dict[str, Any]:
    active = _active_employee()
    headcount = _rows(
        session,
        select(EmployeeRow.active, func.count())
        .where(EmployeeRow.deleted_at.is_(None))
        .group_by(EmployeeRow.active),
    )
    counts = {bool(flag): int(count) for flag, count in headcount}
    by_department = _rows(
        session,
        select(EmployeeRow.department, func.count())
        .where(*active)
        .group_by(EmployeeRow.department),
    )
    by_nationality = _rows(
        session,
        select(EmployeeRow.nationality, func.count())
        .where(*active)
        .group_by(EmployeeRow.nationality),
    )
    new_joiners = session.scalar(
        select(func.count())
        .select_from(EmployeeRow)
        .where(*active, EmployeeRow.join_date >= today - timedelta(days=NEW_JOINER_DAYS))
    )

    horizon = today + timedelta(days=EXPIRY_WINDOW_DAYS)
    expiring: list[dict[str, Any]] = []
    expired = due = 0
    for kind, column in (
        ("passport", EmployeeRow.passport_expiry),
        ("visa", EmployeeRow.visa_expiry),
    ):
        rows = _rows(
            session,
            select(EmployeeRow.id, EmployeeRow.full_name, EmployeeRow.code, column).where(
                *active, column.is_not(None), column <= horizon
            ),
        )
        for employee_id, name, code, expires_on in rows:
            days = (expires_on - today).days
            if days < 0:
                expired += 1
            else:
                due += 1
            expiring.append(
                {
                    "employee_id": str(employee_id),
                    "employee": name,
                    "employee_code": code,
                    "document": kind,
                    "expires_on": expires_on.isoformat(),
                    "days": days,
                }
            )
    expiring.sort(key=lambda item: (item["days"], item["employee"]))
    return {
        "active": counts.get(True, 0),
        "inactive": counts.get(False, 0),
        "new_joiners": int(new_joiners or 0),
        "by_department": _ranked(by_department),
        "by_nationality": _ranked(by_nationality, top=6),
        "documents": {
            "expired": expired,
            "due": due,
            "window_days": EXPIRY_WINDOW_DAYS,
            "items": expiring[:LIST_LIMIT],
        },
    }


def _attendance(session: Session, today: date) -> dict[str, Any] | None:
    start = today - timedelta(days=ATTENDANCE_DAYS - 1)
    rows = _rows(
        session,
        select(TtAttendanceDayRow.work_date, TtAttendanceDayRow.status, func.count())
        .where(TtAttendanceDayRow.work_date >= start, TtAttendanceDayRow.work_date <= today)
        .group_by(TtAttendanceDayRow.work_date, TtAttendanceDayRow.status),
    )
    days: dict[date, dict[str, int]] = defaultdict(lambda: dict.fromkeys(SCHEDULED, 0))
    for work_date, status, count in rows:
        if status in SCHEDULED:
            days[work_date][status] += int(count)
    if not days:
        return None
    week = session.execute(
        select(
            func.coalesce(func.sum(TtAttendanceDayRow.late_minutes), 0),
            func.coalesce(func.sum(TtAttendanceDayRow.overtime_minutes), 0),
        ).where(
            TtAttendanceDayRow.work_date >= today - timedelta(days=6),
            TtAttendanceDayRow.work_date <= today,
        )
    ).one()
    series = [
        {
            "date": day.isoformat(),
            "present": values["Present"],
            "late": values["Late"],
            "half_day": values["Half Day"],
            "absent": values["Absent"],
            "missing_punch": values["Missing Punch"],
        }
        for day, values in sorted(days.items())
        if any(values.values())
    ]
    latest = sorted(days.items())[-1]
    scheduled = sum(latest[1].values())
    attended = sum(latest[1][status] for status in ATTENDED)
    return {
        "days": series,
        "latest": {
            **series[-1],
            "rate": round(attended * 100 / scheduled, 1) if scheduled else None,
        },
        "late_minutes_7d": int(week[0]),
        "overtime_minutes_7d": int(week[1]),
    }


def _loans(session: Session, today: date) -> dict[str, Any]:
    totals = session.execute(
        select(
            func.count(),
            func.coalesce(func.sum(LoanRow.principal), 0),
            func.coalesce(func.sum(LoanRow.outstanding), 0),
        ).where(LoanRow.deleted_at.is_(None), LoanRow.status != "settled")
    ).one()
    months = _month_starts(today, RECOVERY_MONTHS)
    recovered: dict[str, Decimal] = {_month_key(m): ZERO for m in months}
    payments = _rows(
        session,
        select(LoanPaymentRow.paid_on, LoanPaymentRow.amount).where(
            LoanPaymentRow.deleted_at.is_(None),
            LoanPaymentRow.paid_on >= months[0],
            LoanPaymentRow.paid_on <= today,
        ),
    )
    for paid_on, amount in payments:
        key = _month_key(paid_on)
        if key in recovered:
            recovered[key] += amount or ZERO
    principal, outstanding = Decimal(totals[1]), Decimal(totals[2])
    open_rows = _rows(
        session,
        select(
            LoanRow.id,
            LoanRow.loan_number,
            LoanRow.outstanding,
            LoanRow.status,
            EmployeeRow.full_name,
            EmployeeRow.code,
        )
        .join(EmployeeRow, EmployeeRow.id == LoanRow.employee_id)
        .where(
            LoanRow.deleted_at.is_(None),
            LoanRow.status != "settled",
            LoanRow.outstanding > 0,
            EmployeeRow.deleted_at.is_(None),
        )
        .order_by(LoanRow.outstanding.desc(), EmployeeRow.full_name)
        .limit(LIST_LIMIT),
    )
    return {
        "open": int(totals[0]),
        "principal": _money(principal),
        "outstanding": _money(outstanding),
        "recovered": _money(principal - outstanding),
        "monthly_recovery": [
            {"month": key, "amount": _money(amount)} for key, amount in recovered.items()
        ],
        "open_loans": [
            {
                "id": loan_id,
                "loan_code": format_display_code("L", number),
                "outstanding": _money(balance),
                "status": status,
                "employee": name,
                "employee_code": code,
            }
            for loan_id, number, balance, status, name, code in open_rows
        ],
    }


def _ess(session: Session) -> dict[str, Any]:
    rows = _rows(
        session,
        select(EssRequestRow.status, func.count())
        .where(EssRequestRow.deleted_at.is_(None))
        .group_by(EssRequestRow.status),
    )
    by_status = sorted(
        ({"status": status, "count": int(count)} for status, count in rows),
        key=lambda item: -item["count"],
    )
    return {"by_status": by_status, "total": sum(item["count"] for item in by_status)}


def _visible(path: str, hidden: Set[str], roles: Set[str], allowed: Set[str]) -> bool:
    return path not in hidden and bool(roles & allowed)


def compute_insights(
    session: Session,
    *,
    roles: Set[str],
    hidden: Set[str],
    today: date | None = None,
) -> dict[str, Any]:
    """Sections the user may not open are omitted rather than returned empty."""
    today = today or date.today()
    result: dict[str, Any] = {"as_of": today.isoformat()}
    if _visible("/allocation", hidden, roles, FINANCE_VIEWERS):
        result["airfare"] = _airfare(session, today)
    if _visible("/employees", hidden, roles, EMPLOYEE_VIEWERS):
        result["people"] = _people(session, today)
    if _visible("/time-tracking", hidden, roles, EMPLOYEE_VIEWERS) and (
        attendance := _attendance(session, today)
    ):
        result["attendance"] = attendance
    if _visible("/loans", hidden, roles, FINANCE_VIEWERS):
        result["loans"] = _loans(session, today)
    if _visible("/ess", hidden, roles, ESS_STAFF | {"auditor"}):
        result["ess"] = _ess(session)
    return result
