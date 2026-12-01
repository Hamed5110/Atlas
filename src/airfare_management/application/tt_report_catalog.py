"""Time Tracking report catalog — periods, day classification, summaries and insights.

Research alignment (2026)
-------------------------
Zoho People (muster roll, payable/expected days), Keka (working days summary, worked on
holidays), greytHR (attendance summary, shortfall), ZKTeco BioTime (daily, total time card,
late in / early leave, exception, overtime; "no schedule = rest day") and Sage HR / PeopleHR
(Bradford Factor). Formulas used everywhere below:

- Scheduled days  = rostered days - weekly offs - holidays - days without a shift
- Attended days   = present + late + missing punch + on duty + 0.5 x half day
- Attendance %    = attended / scheduled x 100 (blank when nothing was scheduled)
- Payable days    = attended + weekly offs + holidays (Zoho "worked + paid off").
  Leave stays in its own column: ATLAS does not record whether a leave is paid.
- LOP days        = absent on a working day
- Punctuality %   = arrivals not late / arrivals x 100
- Absence spell   = run of absent working days; off days in between do not break it
- Bradford Factor = spells^2 x absent days (0-50 OK, 51-124 Watch, 125-399 Review, 400+ Action)

ATLAS catalog (Reports menu)
----------------------------
- hcm-attendance          Date-wise register
- tt-muster-roll          Month grid, one symbol per day (P L HD MP A WO H -)
- tt-latecomers           Late arrivals
- tt-early-out            Left before shift end
- tt-absences             Absent on a working day
- tt-missing-punch        IN or OUT missing (today's open shifts excluded)
- tt-overtime             Overtime per day, including work on off days
- tt-employee-summary     Per-employee rollup with attendance %, punctuality %, Bradford
- tt-department-summary   Department rollup
- tt-absence-pattern      Employees ranked by Bradford Factor

Calendar layout (weekly / monthly periods)
------------------------------------------
Date-wise reports also return an employee x day grid (Zoho present/absent view, greytHR
attendance muster, Horilla work records, Odoo attendance matrix): one coloured mark per day,
IN-OUT and the report's value (late, early, OT) in the cell, totals per employee. The same
grid is exported to Excel / PDF with ``view_layout=calendar``.

Period algorithm (ISO week Monday-Sunday; month calendar)
today | yesterday | this_week | last_week | this_month | last_month | custom
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from airfare_management.application.tt_attendance_report import (
    HCM_ATTENDANCE_COLUMNS,
    late_as_clock,
)
from airfare_management.domain.time_attendance import format_punch_hhmm
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.time_tracking_schema import TtAttendanceDayRow, TtShiftRow

PeriodKey = Literal[
    "today",
    "yesterday",
    "this_week",
    "last_week",
    "this_month",
    "last_month",
    "this_quarter",
    "last_quarter",
    "this_year",
    "ytd",
    "last_year",
    "custom",
]

TT_REPORT_KINDS = frozenset(
    {
        "hcm-attendance",
        "tt-muster-roll",
        "tt-latecomers",
        "tt-early-out",
        "tt-absences",
        "tt-missing-punch",
        "tt-overtime",
        "tt-employee-summary",
        "tt-department-summary",
        "tt-absence-pattern",
    }
)

PERIOD_CHOICES: tuple[tuple[str, str], ...] = (
    ("today", "Today"),
    ("yesterday", "Yesterday"),
    ("this_week", "This week"),
    ("last_week", "Last week"),
    ("this_month", "This month"),
    ("last_month", "Last month"),
    ("this_quarter", "This quarter"),
    ("last_quarter", "Last quarter"),
    ("this_year", "This year"),
    ("ytd", "Year to date"),
    ("last_year", "Last year"),
    ("custom", "Custom range"),
)

LATECOMER_STATUSES = frozenset({"Late", "late"})
ABSENCE_REPORT_STATUSES = frozenset(
    {"Absent", "Absent (Pending)", "No Show", "Not Reported", "absent", "NoShow"}
)
MISSING_PUNCH_STATUSES = frozenset({"Missing Punch", "missing_punch", "MissingPunch"})
OFF_KINDS = frozenset({"weekly_off", "holiday", "no_shift", "leave"})
ATTENDED_KINDS = frozenset({"present", "late", "half_day", "missing_punch", "on_duty"})

MUSTER_SYMBOL = {
    "present": "P",
    "late": "L",
    "half_day": "HD",
    "missing_punch": "MP",
    "absent": "A",
    "on_duty": "OD",
    "not_started": "",
    "weekly_off": "WO",
    "holiday": "H",
    "leave": "LV",
    "no_shift": "-",
}
MUSTER_MAX_DAYS = 31
CALENDAR_MAX_DAYS = 62
# report -> (metric, totals) for the calendar layout
CALENDAR_REPORTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "hcm-attendance": ("status", ("Attended", "Late", "Absent", "Missing", "Off", "Attendance %")),
    "tt-latecomers": ("late", ("Late Days", "Late Time")),
    "tt-early-out": ("early", ("Early Days", "Time Lost")),
    "tt-absences": ("absent", ("Absent Days",)),
    "tt-missing-punch": ("missing", ("Missing", "No IN", "No OUT")),
    "tt-overtime": ("ot", ("OT Days", "OT Hours")),
}
DETAIL_ROW_LIMIT = 60000

EMPLOYEE_SUMMARY_COLUMNS: tuple[str, ...] = (
    "Name",
    "Code",
    "Department",
    "Emp. Department",
    "Scheduled Days",
    "Present",
    "Late",
    "Half Day",
    "Missing Punch",
    "Absent",
    "Worked Off Days",
    "Late Min",
    "Early Out Min",
    "Worked Hours",
    "OT Hours",
    "Attendance %",
    "Punctuality %",
    "Absence Spells",
    "Bradford",
    "Worked Days",
    "Weekly Off",
    "Holiday",
    "Leave",
    "Paid Off",
    "LOP Days",
    "Payable Days",
)

DEPARTMENT_SUMMARY_COLUMNS: tuple[str, ...] = (
    "Department",
    "Employees",
    "Scheduled Days",
    "Present",
    "Late",
    "Half Day",
    "Missing Punch",
    "Absent",
    "Late Min",
    "OT Hours",
    "Attendance %",
    "Punctuality %",
    "Worked Days",
    "Paid Off",
    "LOP Days",
    "Payable Days",
)

EARLY_OUT_COLUMNS: tuple[str, ...] = (
    "Name",
    "Code",
    "Date",
    "Day",
    "Shift",
    "Shift End",
    "TimeOut",
    "Early Out",
    "Status",
    "Reporting To",
    "Department",
)

OVERTIME_COLUMNS: tuple[str, ...] = (
    "Name",
    "Code",
    "Date",
    "Day",
    "Day Type",
    "Shift",
    "TimeIn",
    "TimeOut",
    "Worked",
    "OT",
    "OT Hours",
    "Reporting To",
    "Department",
)

ABSENCE_PATTERN_COLUMNS: tuple[str, ...] = (
    "Name",
    "Code",
    "Department",
    "Emp. Department",
    "Reporting To",
    "Scheduled Days",
    "Absent Days",
    "Spells",
    "Longest Spell",
    "Next To Off Day",
    "Bradford",
    "Band",
)


@dataclass
class TtReportResult:
    columns: list[str]
    rows: list[tuple[Any, ...]]
    insights: list[dict[str, Any]] = field(default_factory=list)
    calendar: dict[str, Any] | None = None


def resolve_report_period(
    period: str | None,
    *,
    today: date | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> tuple[date, date, str]:
    """Return (from, to, normalized_period). Custom uses provided dates (default today)."""
    today = today or date.today()
    key = (period or "custom").strip().lower().replace("-", "_").replace(" ", "_")
    if key in {"", "range", "custom"}:
        df = date_from or today
        dt = date_to or df
        if dt < df:
            df, dt = dt, df
        return df, dt, "custom"
    if key == "today":
        return today, today, "today"
    if key == "yesterday":
        d = today - timedelta(days=1)
        return d, d, "yesterday"
    if key == "this_week":
        start = today - timedelta(days=today.weekday())
        return start, today, "this_week"
    if key == "last_week":
        this_monday = today - timedelta(days=today.weekday())
        start = this_monday - timedelta(days=7)
        end = this_monday - timedelta(days=1)
        return start, end, "last_week"
    if key == "this_month":
        return today.replace(day=1), today, "this_month"
    if key == "last_month":
        first = today.replace(day=1)
        end = first - timedelta(days=1)
        return end.replace(day=1), end, "last_month"
    if key == "this_quarter":
        return _quarter_start(today), today, "this_quarter"
    if key == "last_quarter":
        start = _quarter_start(today)
        end = start - timedelta(days=1)
        return _quarter_start(end), end, "last_quarter"
    if key == "this_year":
        return date(today.year, 1, 1), date(today.year, 12, 31), "this_year"
    if key in {"ytd", "year_to_date"}:
        return date(today.year, 1, 1), today, "ytd"
    if key == "last_year":
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31), "last_year"
    df = date_from or today
    dt = date_to or df
    return df, dt, "custom"


def _quarter_start(day: date) -> date:
    """First day of the calendar quarter that contains ``day`` (Jan, Apr, Jul, Oct)."""
    month = ((day.month - 1) // 3) * 3 + 1
    return date(day.year, month, 1)


def payroll_days(kinds: dict[str, int]) -> dict[str, int | float]:
    """Zoho payroll attendance summary, from the day kinds ATLAS actually stores.

    Worked days count a half day as 0.5. Paid off is weekly off plus public holiday.
    Leave is returned on its own because paid and unpaid leave are not distinguished.
    Payable days are worked days plus paid off; LOP days are absences.
    """
    worked = (
        kinds.get("present", 0)
        + kinds.get("late", 0)
        + kinds.get("missing_punch", 0)
        + kinds.get("on_duty", 0)
        + 0.5 * kinds.get("half_day", 0)
    )
    weekly = kinds.get("weekly_off", 0)
    holiday = kinds.get("holiday", 0)
    leave = kinds.get("leave", 0)
    paid_off = weekly + holiday

    def days(value: float) -> int | float:
        return int(value) if value == int(value) else round(value, 1)

    return {
        "worked": days(worked),
        "weekly_off": weekly,
        "holiday": holiday,
        "leave": leave,
        "paid_off": paid_off,
        "lop": kinds.get("absent", 0),
        "payable": days(worked + paid_off),
    }


def bradford_band(score: int) -> str:
    if score >= 400:
        return "Action"
    if score >= 125:
        return "Review"
    if score > 50:
        return "Watch"
    return "OK"


def _hhmm_minutes(value: str | None) -> int | None:
    try:
        h, m = (value or "").strip()[:5].split(":")
        return int(h) * 60 + int(m)
    except ValueError:
        return None


def _shift_end(shift: TtShiftRow, work_date: date) -> datetime | None:
    end = _hhmm_minutes(shift.end_time)
    if end is None:
        return None
    base = datetime.combine(work_date, datetime.min.time()) + timedelta(minutes=end)
    return base + timedelta(days=1) if shift.is_overnight else base


def _shift_start(shift: TtShiftRow, work_date: date) -> datetime | None:
    start = _hhmm_minutes(shift.start_time)
    if start is None:
        return None
    return datetime.combine(work_date, datetime.min.time()) + timedelta(minutes=start)


def classify_day(
    day: TtAttendanceDayRow,
    shift: TtShiftRow | None,
    *,
    now: datetime,
) -> str:
    """One kind per stored day; today's unfinished shifts are on duty / not started, not exceptions."""
    status = (day.status or "").strip()
    low = status.lower()
    if low == "weekly off":
        return "weekly_off"
    if low == "holiday":
        return "holiday"
    if low == "no shift":
        return "no_shift"
    if low in {"leave", "on leave"}:
        return "leave"
    if day.work_date == now.date() and shift is not None:
        end = _shift_end(shift, day.work_date)
        start = _shift_start(shift, day.work_date)
        if day.first_in is not None and day.last_out is None and end is not None and now < end:
            return "on_duty"
        if day.first_in is None and status in ABSENCE_REPORT_STATUSES and start is not None and now < start:
            return "not_started"
    if status in ABSENCE_REPORT_STATUSES:
        return "absent"
    if status in MISSING_PUNCH_STATUSES or (day.first_in is None) != (day.last_out is None):
        return "missing_punch"
    if low == "half day":
        return "half_day"
    if status in LATECOMER_STATUSES or int(day.late_minutes or 0) > 0:
        return "late"
    if day.first_in is not None or low == "present":
        return "present"
    return "absent"


def _mgr_map(session: Session, company_id: str | None, codes: set[str]) -> dict[str, str]:
    if not codes:
        return {}
    mq = select(EmployeeRow).where(
        EmployeeRow.code.in_(sorted(codes)),
        EmployeeRow.deleted_at.is_(None),
    )
    if company_id:
        mq = mq.where(EmployeeRow.company_id == company_id)
    return {mgr.code: mgr.full_name for mgr in session.scalars(mq)}


def _load_day_rows(
    session: Session,
    *,
    date_from: date,
    date_to: date,
    company_id: str | None,
    department: str | None,
    departments: Sequence[str] | None = None,
    emp_departments: Sequence[str] | None = None,
) -> list[tuple[TtAttendanceDayRow, EmployeeRow, TtShiftRow | None]]:
    q = (
        select(TtAttendanceDayRow, EmployeeRow, TtShiftRow)
        .join(EmployeeRow, EmployeeRow.id == TtAttendanceDayRow.employee_id)
        .outerjoin(TtShiftRow, TtShiftRow.id == TtAttendanceDayRow.shift_id)
        .where(
            TtAttendanceDayRow.work_date >= date_from,
            TtAttendanceDayRow.work_date <= date_to,
            EmployeeRow.deleted_at.is_(None),
        )
    )
    if company_id:
        q = q.where(TtAttendanceDayRow.company_id == company_id)
    department_set = [d.strip() for d in (departments or []) if d.strip()]
    if department and department.strip():
        department_set.append(department.strip())
    if department_set:
        q = q.where(EmployeeRow.department.in_(list(dict.fromkeys(department_set))))
    emp_department_set = [d.strip() for d in (emp_departments or []) if d.strip()]
    if emp_department_set:
        q = q.where(
            func.coalesce(EmployeeRow.emp_department, "").in_(list(dict.fromkeys(emp_department_set)))
        )
    return list(
        session.execute(
            q.order_by(TtAttendanceDayRow.work_date.desc(), EmployeeRow.code).limit(DETAIL_ROW_LIMIT)
        ).all()
    )


def _mgr(emp: EmployeeRow, mgr_map: dict[str, str]) -> str:
    code = (emp.reporting_officer_id or "").strip()
    return mgr_map.get(code) or code


def _date_wise_tuple(
    day: TtAttendanceDayRow,
    emp: EmployeeRow,
    shift: TtShiftRow | None,
    mgr_map: dict[str, str],
    kind: str | None = None,
) -> tuple[Any, ...]:
    status = day.status or ""
    if kind == "on_duty":
        status = "On Duty"
    elif kind == "not_started":
        status = "Not Started"
    return (
        emp.full_name or "",
        emp.code or "",
        day.work_date.strftime("%d-%m-%Y"),
        day.work_date.strftime("%a"),
        (shift.code if shift else "") or "",
        format_punch_hhmm(day.first_in) if day.first_in else "",
        format_punch_hhmm(day.last_out) if day.last_out else "",
        late_as_clock(int(day.late_minutes or 0)),
        status,
        _mgr(emp, mgr_map),
        emp.department or "",
        getattr(emp, "sub_section", None) or "",
        getattr(emp, "nationality", None) or "",
    )


def _pct(part: float, whole: float) -> float | str:
    return round(100.0 * part / whole, 1) if whole else ""


def _card(label: str, value: Any, tone: str = "neutral") -> dict[str, Any]:
    return {"label": label, "value": value, "tone": tone}


@dataclass
class _Bucket:
    name: str
    code: str
    department: str
    manager: str
    emp_department: str = ""
    kinds: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    late_min: int = 0
    early_min: int = 0
    worked_min: int = 0
    ot_min: int = 0
    worked_off: int = 0
    arrivals: int = 0
    late_arrivals: int = 0
    days: list[tuple[date, str]] = field(default_factory=list)

    @property
    def scheduled(self) -> int:
        return sum(n for k, n in self.kinds.items() if k in ATTENDED_KINDS or k == "absent")

    @property
    def attended(self) -> float:
        k = self.kinds
        return k["present"] + k["late"] + k["missing_punch"] + k["on_duty"] + 0.5 * k["half_day"]

    def absence_stats(self) -> tuple[int, int, int, int]:
        """(absent days, spells, longest spell, absences next to an off day)."""
        absent = spells = longest = run = adjacent = 0
        ordered = sorted(self.days)
        for i, (_d, kind) in enumerate(ordered):
            if kind == "absent":
                absent += 1
                if run == 0:
                    spells += 1
                run += 1
                longest = max(longest, run)
                prev_kind = ordered[i - 1][1] if i > 0 else None
                next_kind = ordered[i + 1][1] if i + 1 < len(ordered) else None
                if prev_kind in OFF_KINDS or next_kind in OFF_KINDS:
                    adjacent += 1
            elif kind in ATTENDED_KINDS:
                run = 0
        return absent, spells, longest, adjacent


def _buckets(
    raw: list[tuple[TtAttendanceDayRow, EmployeeRow, TtShiftRow | None]],
    mgr_map: dict[str, str],
    now: datetime,
) -> dict[str, _Bucket]:
    buckets: dict[str, _Bucket] = {}
    for day, emp, shift in raw:
        key = str(emp.id)
        b = buckets.get(key)
        if b is None:
            b = buckets[key] = _Bucket(
                emp.full_name or "",
                emp.code or "",
                emp.department or "",
                _mgr(emp, mgr_map),
                getattr(emp, "emp_department", None) or "",
            )
        kind = classify_day(day, shift, now=now)
        if kind == "not_started":
            continue
        b.kinds[kind] += 1
        b.days.append((day.work_date, kind))
        b.worked_min += int(day.worked_minutes or 0)
        b.ot_min += int(day.overtime_minutes or 0)
        if kind in OFF_KINDS:
            if day.first_in is not None and day.last_out is not None:
                b.worked_off += 1
            continue
        b.late_min += int(day.late_minutes or 0)
        b.early_min += int(day.early_out_minutes or 0)
        if day.first_in is not None:
            b.arrivals += 1
            if int(day.late_minutes or 0) > 0:
                b.late_arrivals += 1
    return buckets


def _tone(value: float | str, good: float, fair: float) -> str:
    if value == "":
        return "neutral"
    return "success" if value >= good else "warning" if value >= fair else "danger"


def _headline(buckets: dict[str, _Bucket]) -> list[dict[str, Any]]:
    scheduled = sum(b.scheduled for b in buckets.values())
    attended = sum(b.attended for b in buckets.values())
    arrivals = sum(b.arrivals for b in buckets.values())
    on_time = arrivals - sum(b.late_arrivals for b in buckets.values())
    absent = sum(b.kinds["absent"] for b in buckets.values())
    missing = sum(b.kinds["missing_punch"] for b in buckets.values())
    never = sum(1 for b in buckets.values() if b.scheduled >= 3 and b.attended == 0)
    att = _pct(attended, scheduled)
    punct = _pct(on_time, arrivals)
    cards = [
        _card("Attendance", f"{att}%" if att != "" else "-", _tone(att, 95, 85)),
        _card("Punctuality", f"{punct}%" if punct != "" else "-", _tone(punct, 95, 85)),
        _card("Absent days", absent, "warning" if absent else "success"),
        _card("Missing punches", missing, "warning" if missing else "success"),
    ]
    if never:
        cards.append(_card("Rostered, never punched", never, "danger"))
    return cards


def _muster(
    raw: list[tuple[TtAttendanceDayRow, EmployeeRow, TtShiftRow | None]],
    df: date,
    dt: date,
    now: datetime,
) -> tuple[list[str], list[tuple[Any, ...]]]:
    last = min(dt, df + timedelta(days=MUSTER_MAX_DAYS - 1))
    dates = [df + timedelta(days=i) for i in range((last - df).days + 1)]
    columns = ["Name", "Code", "Department"] + [d.strftime("%d %a") for d in dates] + [
        "Present",
        "Absent",
        "Off",
        "Attendance %",
    ]
    grid: dict[str, dict[str, Any]] = {}
    for day, emp, shift in raw:
        if day.work_date > last:
            continue
        g = grid.setdefault(
            str(emp.id),
            {"emp": emp, "cells": {}, "attended": 0.0, "scheduled": 0, "absent": 0, "off": 0},
        )
        kind = classify_day(day, shift, now=now)
        g["cells"][day.work_date] = MUSTER_SYMBOL.get(kind, "")
        if kind in ATTENDED_KINDS:
            g["scheduled"] += 1
            g["attended"] += 0.5 if kind == "half_day" else 1
        elif kind == "absent":
            g["scheduled"] += 1
            g["absent"] += 1
        elif kind in OFF_KINDS:
            g["off"] += 1
    rows: list[tuple[Any, ...]] = []
    for g in sorted(grid.values(), key=lambda x: ((x["emp"].department or ""), x["emp"].code or "")):
        emp = g["emp"]
        rows.append(
            (emp.full_name or "", emp.code or "", emp.department or "")
            + tuple(g["cells"].get(d, "") for d in dates)
            + (g["attended"], g["absent"], g["off"], _pct(g["attended"], g["scheduled"]))
        )
    return columns, rows


def _calendar_focus(metric: str, day: TtAttendanceDayRow, kind: str) -> str | None:
    """Value shown in the cell when the day belongs to the report, else None."""
    if metric == "status":
        return ""
    if kind in OFF_KINDS and metric != "ot":
        return None
    if metric == "late":
        late = int(day.late_minutes or 0)
        return late_as_clock(late) if late > 0 else None
    if metric == "early":
        early = int(day.early_out_minutes or 0)
        return late_as_clock(early) if early > 0 and day.last_out is not None else None
    if metric == "absent":
        return "" if kind == "absent" else None
    if metric == "missing":
        if kind != "missing_punch":
            return None
        return "No IN" if day.first_in is None else "No OUT"
    if metric == "ot":
        ot = int(day.overtime_minutes or 0)
        return late_as_clock(ot) if ot > 0 else None
    return None


def calendar_end(df: date, dt: date, period: str) -> date:
    """Running week / month periods show the whole week or month; days still to come stay empty."""
    if period == "this_week":
        return df + timedelta(days=6)
    if period == "this_month":
        nxt = (df.replace(day=28) + timedelta(days=4)).replace(day=1)
        return nxt - timedelta(days=1)
    return dt


def build_calendar(
    report_name: str,
    kinds: list[tuple[TtAttendanceDayRow, EmployeeRow, TtShiftRow | None, str]],
    df: date,
    dt: date,
    now: datetime,
) -> dict[str, Any] | None:
    """Employee x day grid for weekly / monthly periods (None for one day or very long ranges)."""
    spec = CALENDAR_REPORTS.get(report_name)
    span = (dt - df).days + 1
    if spec is None or span < 2 or span > CALENDAR_MAX_DAYS:
        return None
    metric, totals = spec
    dates = [df + timedelta(days=i) for i in range(span)]
    off_votes: dict[date, int] = defaultdict(int)
    day_votes: dict[date, int] = defaultdict(int)
    rows: dict[str, dict[str, Any]] = {}
    for day, emp, shift, kind in kinds:
        if day.work_date < df or day.work_date > dt:
            continue
        day_votes[day.work_date] += 1
        if kind in {"weekly_off", "holiday"}:
            off_votes[day.work_date] += 1
        r = rows.setdefault(
            str(emp.id),
            {
                "name": emp.full_name or "",
                "code": emp.code or "",
                "dept": emp.department or "",
                "cells": {},
                "_hit": 0,
                "_kinds": defaultdict(int),
                "_min": 0,
                "_no_in": 0,
            },
        )
        value = _calendar_focus(metric, day, kind)
        if value is None and kind not in OFF_KINDS:
            continue
        cell: dict[str, Any] = {"s": MUSTER_SYMBOL.get(kind, ""), "k": kind}
        if day.first_in is not None:
            cell["i"] = format_punch_hhmm(day.first_in)
        if day.last_out is not None:
            cell["o"] = format_punch_hhmm(day.last_out)
        if shift is not None:
            cell["sh"] = shift.code
        if value is not None:
            cell["f"] = 1
            if value:
                cell["v"] = value
            r["_hit"] += 1
            r["_kinds"][kind] += 1
            r["_min"] += {
                "late": int(day.late_minutes or 0),
                "early": int(day.early_out_minutes or 0),
                "ot": int(day.overtime_minutes or 0),
            }.get(metric, 0)
            if metric == "missing" and day.first_in is None:
                r["_no_in"] += 1
        if metric == "status":
            late = int(day.late_minutes or 0)
            if late > 0 and kind not in OFF_KINDS:
                cell["v"] = late_as_clock(late)
            if int(day.overtime_minutes or 0) > 0:
                cell["ot"] = late_as_clock(int(day.overtime_minutes or 0))
        r["cells"][day.work_date.isoformat()] = cell

    out_rows: list[dict[str, Any]] = []
    def order(r: dict[str, Any]) -> tuple[bool, bool, str, str]:
        idle = all(c["k"] == "no_shift" for c in r["cells"].values())
        return (idle, not r["dept"], r["dept"], r["code"])

    for r in sorted(rows.values(), key=order):
        if metric != "status" and not r["_hit"]:
            continue
        k = r.pop("_kinds")
        hit, minutes, no_in = r.pop("_hit"), r.pop("_min"), r.pop("_no_in")
        if metric == "status":
            attended = k["present"] + k["late"] + k["missing_punch"] + k["on_duty"] + 0.5 * k["half_day"]
            scheduled = attended + 0.5 * k["half_day"] + k["absent"]
            off = sum(1 for c in r["cells"].values() if c["k"] in OFF_KINDS)
            r["t"] = [attended, k["late"], k["absent"], k["missing_punch"], off, _pct(attended, scheduled)]
        elif metric in {"late", "early"}:
            r["t"] = [hit, late_as_clock(minutes)]
        elif metric == "ot":
            r["t"] = [hit, round(minutes / 60.0, 2)]
        elif metric == "missing":
            r["t"] = [hit, no_in, hit - no_in]
        else:
            r["t"] = [hit]
        out_rows.append(r)

    days = [
        {
            "d": d.isoformat(),
            "dow": d.strftime("%a"),
            "n": d.day,
            "today": d == now.date(),
            "future": d > now.date(),
            "off": bool(day_votes[d]) and off_votes[d] * 2 >= day_votes[d],
        }
        for d in dates
    ]
    return {
        "from": df.isoformat(),
        "to": dt.isoformat(),
        "metric": metric,
        "days": days,
        "totals": list(totals),
        "rows": out_rows,
    }


def calendar_table(calendar: dict[str, Any]) -> tuple[list[str], list[tuple[Any, ...]]]:
    """Flatten the grid for Excel / PDF: one text mark per day plus the totals."""
    days = calendar["days"]
    columns = ["Name", "Code", "Department"] + [f"{d['n']:02d} {d['dow']}" for d in days] + list(calendar["totals"])
    status = calendar["metric"] == "status"
    rows: list[tuple[Any, ...]] = []
    for r in calendar["rows"]:
        marks = []
        for d in days:
            c = r["cells"].get(d["d"])
            if c is None:
                marks.append("")
            elif status or not c.get("f"):
                marks.append(c["s"])
            else:
                marks.append(c.get("v") or c["s"])
        rows.append((r["name"], r["code"], r["dept"], *marks, *r["t"]))
    return columns, rows


def collect_tt_report(
    session: Session,
    report_name: str,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    company_id: str | None = None,
    department: str | None = None,
    departments: Sequence[str] | None = None,
    emp_departments: Sequence[str] | None = None,
    period: str | None = None,
    as_of_date: date | None = None,
    now: datetime | None = None,
) -> TtReportResult:
    """Columns, rows and headline insight cards for any TT report kind."""
    if report_name not in TT_REPORT_KINDS:
        raise ValueError(f"Unsupported TT report: {report_name}")
    now = now or datetime.now()
    df, dt, norm = resolve_report_period(
        period,
        today=as_of_date or now.date(),
        date_from=date_from,
        date_to=date_to,
    )
    raw = _load_day_rows(
        session,
        date_from=df,
        date_to=dt,
        company_id=company_id,
        department=department,
        departments=departments,
        emp_departments=emp_departments,
    )
    mgr_codes = {
        (emp.reporting_officer_id or "").strip()
        for _d, emp, _s in raw
        if (emp.reporting_officer_id or "").strip()
    }
    mgr_map = _mgr_map(session, company_id, mgr_codes)
    buckets = _buckets(raw, mgr_map, now)
    insights = _headline(buckets)
    kinds = [(day, emp, shift, classify_day(day, shift, now=now)) for day, emp, shift in raw]
    result = _collect(report_name, raw, kinds, buckets, insights, mgr_map, df, dt, now)
    result.calendar = build_calendar(report_name, kinds, df, calendar_end(df, dt, norm), now)
    return result


def _collect(
    report_name: str,
    raw: list[tuple[TtAttendanceDayRow, EmployeeRow, TtShiftRow | None]],
    kinds: list[tuple[TtAttendanceDayRow, EmployeeRow, TtShiftRow | None, str]],
    buckets: dict[str, _Bucket],
    insights: list[dict[str, Any]],
    mgr_map: dict[str, str],
    df: date,
    dt: date,
    now: datetime,
) -> TtReportResult:

    if report_name == "hcm-attendance":
        rows = [_date_wise_tuple(day, emp, shift, mgr_map, kind) for day, emp, shift, kind in kinds]
        return TtReportResult(list(HCM_ATTENDANCE_COLUMNS), rows, insights)

    if report_name == "tt-muster-roll":
        columns, rows = _muster(raw, df, dt, now)
        if (dt - df).days + 1 > MUSTER_MAX_DAYS:
            insights.append(_card("Days shown", f"first {MUSTER_MAX_DAYS}", "warning"))
        return TtReportResult(columns, rows, insights)

    if report_name == "tt-latecomers":
        late = [(d, e, s, k) for d, e, s, k in kinds if k not in OFF_KINDS and int(d.late_minutes or 0) > 0]
        rows = [_date_wise_tuple(d, e, s, mgr_map, k) for d, e, s, k in late]
        total = sum(int(d.late_minutes or 0) for d, _e, _s, _k in late)
        repeat: dict[str, int] = defaultdict(int)
        for _d, e, _s, _k in late:
            repeat[e.code] += 1
        habitual = sum(1 for n in repeat.values() if n >= 3)
        return TtReportResult(list(HCM_ATTENDANCE_COLUMNS), rows, [
            _card("Late arrivals", len(rows), "warning" if rows else "success"),
            _card("Late time lost", late_as_clock(total) + " h"),
            _card("Late 3+ times", habitual, "danger" if habitual else "success"),
            insights[1],
        ])

    if report_name == "tt-early-out":
        rows = []
        total = 0
        for d, e, s, k in kinds:
            early = int(d.early_out_minutes or 0)
            if k in OFF_KINDS or early <= 0 or d.last_out is None:
                continue
            total += early
            end = _shift_end(s, d.work_date) if s else None
            rows.append((
                e.full_name or "",
                e.code or "",
                d.work_date.strftime("%d-%m-%Y"),
                d.work_date.strftime("%a"),
                (s.code if s else "") or "",
                end.strftime("%H:%M") if end else "",
                format_punch_hhmm(d.last_out),
                late_as_clock(early),
                d.status or "",
                _mgr(e, mgr_map),
                e.department or "",
            ))
        return TtReportResult(list(EARLY_OUT_COLUMNS), rows, [
            _card("Early departures", len(rows), "warning" if rows else "success"),
            _card("Time lost", late_as_clock(total) + " h"),
            _card("Employees", len({r[1] for r in rows})),
        ])

    if report_name == "tt-absences":
        rows = [_date_wise_tuple(d, e, s, mgr_map, k) for d, e, s, k in kinds if k == "absent"]
        return TtReportResult(list(HCM_ATTENDANCE_COLUMNS), rows, insights)

    if report_name == "tt-missing-punch":
        rows = [_date_wise_tuple(d, e, s, mgr_map, k) for d, e, s, k in kinds if k == "missing_punch"]
        no_in = sum(1 for d, _e, _s, k in kinds if k == "missing_punch" and d.first_in is None)
        return TtReportResult(list(HCM_ATTENDANCE_COLUMNS), rows, [
            _card("Missing punches", len(rows), "warning" if rows else "success"),
            _card("No IN punch", no_in),
            _card("No OUT punch", len(rows) - no_in),
            _card("Employees", len({r[1] for r in rows})),
        ])

    if report_name == "tt-overtime":
        rows = []
        total = 0
        for d, e, s, k in kinds:
            ot = int(d.overtime_minutes or 0)
            if ot <= 0:
                continue
            total += ot
            day_type = {"weekly_off": "Weekly Off", "holiday": "Holiday"}.get(k, "Working Day")
            rows.append((
                e.full_name or "",
                e.code or "",
                d.work_date.strftime("%d-%m-%Y"),
                d.work_date.strftime("%a"),
                day_type,
                (s.code if s else "") or "",
                format_punch_hhmm(d.first_in) if d.first_in else "",
                format_punch_hhmm(d.last_out) if d.last_out else "",
                late_as_clock(int(d.worked_minutes or 0)),
                late_as_clock(ot),
                round(ot / 60.0, 2),
                _mgr(e, mgr_map),
                e.department or "",
            ))
        off_day = sum(1 for r in rows if r[4] != "Working Day")
        return TtReportResult(list(OVERTIME_COLUMNS), rows, [
            _card("OT hours", round(total / 60.0, 1)),
            _card("Employees with OT", len({r[1] for r in rows})),
            _card("OT on off days", off_day, "warning" if off_day else "neutral"),
        ])

    ordered = sorted(buckets.values(), key=lambda b: (b.department, b.code))
    if report_name == "tt-employee-summary":
        rows = []
        for b in ordered:
            absent, spells, _longest, _adj = b.absence_stats()
            pay = payroll_days(b.kinds)
            rows.append((
                b.name,
                b.code,
                b.department,
                b.emp_department,
                b.scheduled,
                b.kinds["present"] + b.kinds["on_duty"],
                b.kinds["late"],
                b.kinds["half_day"],
                b.kinds["missing_punch"],
                absent,
                b.worked_off,
                b.late_min,
                b.early_min,
                round(b.worked_min / 60.0, 2),
                round(b.ot_min / 60.0, 2),
                _pct(b.attended, b.scheduled),
                _pct(b.arrivals - b.late_arrivals, b.arrivals),
                spells,
                spells * spells * absent,
                pay["worked"],
                pay["weekly_off"],
                pay["holiday"],
                pay["leave"],
                pay["paid_off"],
                pay["lop"],
                pay["payable"],
            ))
        lop = sum(r[-2] for r in rows)
        payable = sum(r[-1] for r in rows)
        return TtReportResult(list(EMPLOYEE_SUMMARY_COLUMNS), rows, [
            *insights,
            _card("Payable days", payable),
            _card("LOP days", lop, "warning" if lop else "success"),
        ])

    if report_name == "tt-absence-pattern":
        rows = []
        for b in ordered:
            absent, spells, longest, adjacent = b.absence_stats()
            if not absent:
                continue
            score = spells * spells * absent
            rows.append((
                b.name, b.code, b.department, b.emp_department, b.manager, b.scheduled,
                absent, spells, longest, adjacent,
                score, bradford_band(score),
            ))
        rows.sort(key=lambda r: (-r[10], r[1]))
        bands: dict[str, int] = defaultdict(int)
        for r in rows:
            bands[r[11]] += 1
        serious = bands["Review"] + bands["Action"]
        return TtReportResult(list(ABSENCE_PATTERN_COLUMNS), rows, [
            _card("Employees with absences", len(rows), "warning" if rows else "success"),
            _card("Review or action", serious, "danger" if serious else "success"),
            _card("Watch", bands["Watch"], "warning" if bands["Watch"] else "success"),
            _card("Absences next to off days", sum(r[9] for r in rows)),
        ])

    by_dept: dict[str, list[_Bucket]] = defaultdict(list)
    for b in buckets.values():
        by_dept[b.department or "-"].append(b)
    rows = []
    for dept, group in sorted(by_dept.items()):
        scheduled = sum(b.scheduled for b in group)
        arrivals = sum(b.arrivals for b in group)
        pay = [payroll_days(b.kinds) for b in group]
        rows.append((
            dept,
            len(group),
            scheduled,
            sum(b.kinds["present"] + b.kinds["on_duty"] for b in group),
            sum(b.kinds["late"] for b in group),
            sum(b.kinds["half_day"] for b in group),
            sum(b.kinds["missing_punch"] for b in group),
            sum(b.kinds["absent"] for b in group),
            sum(b.late_min for b in group),
            round(sum(b.ot_min for b in group) / 60.0, 2),
            _pct(sum(b.attended for b in group), scheduled),
            _pct(arrivals - sum(b.late_arrivals for b in group), arrivals),
            sum(p["worked"] for p in pay),
            sum(p["paid_off"] for p in pay),
            sum(p["lop"] for p in pay),
            sum(p["payable"] for p in pay),
        ))
    return TtReportResult(list(DEPARTMENT_SUMMARY_COLUMNS), rows, insights)


def collect_tt_report_rows(
    session: Session,
    report_name: str,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    company_id: str | None = None,
    department: str | None = None,
    departments: Sequence[str] | None = None,
    emp_departments: Sequence[str] | None = None,
    period: str | None = None,
    as_of_date: date | None = None,
) -> tuple[list[str], list[tuple[Any, ...]]]:
    """Collect columns + rows for any TT report kind."""
    result = collect_tt_report(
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
    return result.columns, result.rows


def _insight_title(report_name: str) -> str:
    from airfare_management.application.insight_reports import INSIGHT_REPORTS

    return INSIGHT_REPORTS.get(report_name) or report_name.replace("-", " ").title()


def tt_report_title(report_name: str) -> str:
    return {
        "airfare-payable-summary": "Airfare Allocation",
        "airfare-payable": "Airfare Allocation Detail",
        "airfare-payable-exceptions": "Airfare Allocation Exceptions",
        "airfare-amount-balance": "Airfare Amount Balance",
        # Display names (API keys unchanged).
        "ticket-register": "Travel Summary",
        "travel-summary": "New Ticket (Pending)",
        "commission-bi": "Commission BI Analysis",
        "hcm-attendance": "HCM Attendance Date-Wise Report",
        "tt-muster-roll": "Attendance Muster Roll",
        "tt-latecomers": "Latecomers Report",
        "tt-early-out": "Early Departure Report",
        "tt-absences": "Absenteeism Report",
        "tt-missing-punch": "Missing Punch Report",
        "tt-overtime": "Overtime Report",
        "tt-employee-summary": "Employee Attendance Summary",
        "tt-department-summary": "Department Attendance Summary",
        "tt-absence-pattern": "Absence Pattern (Bradford Factor)",
    }.get(report_name) or _insight_title(report_name)
