"""Company calendar month board (Focus / Centra HCM calendar view).

Logic
-----
- Attendance already treats shift ``weekly_off_days`` as Weekly Off without needing a row
  per Friday. The month board *paints* those weekdays so admins see the same pattern
  ("Only Friday Off") HCM shows on the calendar.
- Stored ``tt_calendar_exception`` rows overlay holidays and one-off offs; they win over
  the derived shift pattern when both exist on a date.
- Calendar name is derived from the most common active-shift weekly-off set (Focus calendar
  naming: "Only Friday Off", "Friday/Saturday off").
"""

from __future__ import annotations

import calendar as pycal
from collections import Counter
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from airfare_management.domain.time_attendance import WEEKDAY_CODES, parse_weekly_off
from airfare_management.infrastructure.time_tracking_schema import (
    TtCalendarExceptionRow,
    TtEmployeeShiftRow,
    TtShiftRow,
)

_NAMES = {
    frozenset({4}): "Only Friday Off",
    frozenset({4, 5}): "Friday/Saturday off",
    frozenset({5, 6}): "Saturday/Sunday off",
    frozenset({6}): "Only Sunday Off",
    frozenset({5}): "Only Saturday Off",
}


def calendar_name_for(weekly_off_indexes: frozenset[int]) -> str:
    if not weekly_off_indexes:
        return "Working calendar"
    if weekly_off_indexes in _NAMES:
        return _NAMES[weekly_off_indexes]
    labels = [WEEKDAY_CODES[i].title() for i in sorted(weekly_off_indexes)]
    if len(labels) == 1:
        return f"Only {labels[0]} Off"
    return f"{'/'.join(labels)} off"


def company_weekly_off_days(session: Session, company_id: str) -> frozenset[int]:
    """Most common weekly-off set among active regular shifts; default Friday (Bahrain)."""
    rows = session.scalars(
        select(TtShiftRow).where(
            TtShiftRow.company_id == company_id,
            TtShiftRow.deleted_at.is_(None),
            TtShiftRow.is_active == True,  # noqa: E712 — MSSQL rejects IS 1 from .is_(True)
            TtShiftRow.shift_type != "route",
        )
    ).all()
    if not rows:
        return frozenset({4})  # FRI
    counts: Counter[frozenset[int]] = Counter()
    for row in rows:
        offs = parse_weekly_off(row.weekly_off_days or "")
        counts[offs if offs else frozenset({4})] += 1
    return counts.most_common(1)[0][0]


def month_board(session: Session, *, company_id: str, year: int, month: int) -> dict[str, Any]:
    if month < 1 or month > 12:
        raise ValueError("month must be 1..12")
    weekly = company_weekly_off_days(session, company_id)
    name = calendar_name_for(weekly)
    codes = [WEEKDAY_CODES[i] for i in sorted(weekly)]

    start = date(year, month, 1)
    last_day = pycal.monthrange(year, month)[1]
    end = date(year, month, last_day)

    exceptions = session.scalars(
        select(TtCalendarExceptionRow)
        .where(
            TtCalendarExceptionRow.company_id == company_id,
            TtCalendarExceptionRow.exception_date >= start,
            TtCalendarExceptionRow.exception_date <= end,
        )
        .order_by(TtCalendarExceptionRow.exception_date)
    ).all()
    by_date = {r.exception_date: r for r in exceptions}

    days: list[dict[str, Any]] = []
    for day_n in range(1, last_day + 1):
        d = date(year, month, day_n)
        events: list[dict[str, Any]] = []
        stored = by_date.get(d)
        if stored is not None:
            events.append(
                {
                    "id": stored.id,
                    "type": stored.exception_type,
                    "label": stored.label or (
                        "Weekly Off" if stored.exception_type == "weekly_off" else "Holiday"
                    ),
                    "source": "exception",
                }
            )
        elif d.weekday() in weekly:
            events.append(
                {
                    "id": None,
                    "type": "weekly_off",
                    "label": "Weekly Off",
                    "source": "shift",
                }
            )
        days.append(
            {
                "date": d.isoformat(),
                "day": day_n,
                "weekday": WEEKDAY_CODES[d.weekday()],
                "events": events,
            }
        )

    year_exceptions = session.scalars(
        select(TtCalendarExceptionRow)
        .where(
            TtCalendarExceptionRow.company_id == company_id,
            TtCalendarExceptionRow.exception_date >= date(year, 1, 1),
            TtCalendarExceptionRow.exception_date <= date(year, 12, 31),
        )
        .order_by(TtCalendarExceptionRow.exception_date)
    ).all()

    # Roster link: how many active assignments follow this weekly-off pattern.
    assigned = session.scalar(
        select(func.count())
        .select_from(TtEmployeeShiftRow)
        .join(TtShiftRow, TtShiftRow.id == TtEmployeeShiftRow.shift_id)
        .where(
            TtEmployeeShiftRow.company_id == company_id,
            TtEmployeeShiftRow.deleted_at.is_(None),
            TtShiftRow.deleted_at.is_(None),
            TtShiftRow.is_active == True,  # noqa: E712
            TtShiftRow.shift_type != "route",
        )
    )

    return {
        "year": year,
        "month": month,
        "calendar_name": name,
        "calendar_code": "".join(c[0] for c in codes) or "CAL",
        "weekly_off_days": codes,
        "days": days,
        "exceptions": [
            {
                "id": r.id,
                "exception_date": r.exception_date.isoformat(),
                "exception_type": r.exception_type,
                "label": r.label,
            }
            for r in year_exceptions
        ],
        "presets": [
            {"type": "weekly_off", "label": "Weekly Off", "color": "#e11d48"},
            {"type": "holiday", "label": "New Year", "color": "#0ea5e9"},
            {"type": "holiday", "label": "Eid-Adha", "color": "#8b5cf6"},
            {"type": "holiday", "label": "National Day", "color": "#16a34a"},
            {"type": "holiday", "label": "Labor Day", "color": "#ea580c"},
        ],
        "shift_link": {
            "weekly_off_days": codes,
            "calendar_name": name,
            "assigned_employees": int(assigned or 0),
            "hint": (
                "Recurring weekly offs come from Shift Master weekly-off days on assigned "
                "shifts (no End date). Add holidays here with Start + End dates; they override "
                "shift offs on those days for Attendance."
            ),
        },
    }
