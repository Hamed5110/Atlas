"""Give each HCM employee the same day-by-day shifts as their Focus roster, for active shifts only.

Focus keeps old roster rows running years ahead underneath newer ones, so an employee's shift on a
day is the row from their latest Focus shift assignment for that day (highest assignment id).
Employees are matched by code against live Focus records (iStatus 0; status 5 marks closed
duplicates that reuse the code); shifts must already be imported (codes FS<Focus id>).

The roster is written as Time Tracking assignments: one open-ended assignment per lasting shift,
and a dated assignment for each exception run (e.g. the weekly Thursday short shift), which wins
because attendance takes the covering assignment with the latest start. Days on a shift that is
not active in Focus get no shift. Every plan is replayed day by day and must equal Focus.

Route shifts ("(R)" names) are only taken on working days near at hand. Old 2024 route documents
still put route rows on Fridays, which Focus payroll treats as the weekly off, and scattered
route days a year ahead; such days keep the regular shift around them instead.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from airfare_management.application.focus_shift_import import hcm_code
from airfare_management.domain.time_attendance import parse_weekly_off
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.schema import new_id, utc_now
from airfare_management.infrastructure.time_tracking_schema import (
    TtAlertRuleRow,
    TtCompanyAlertSettingsRow,
    TtEmployeeShiftRow,
    TtShiftRow,
)

LOOKAHEAD_DAYS = 62

FOCUS_ROSTER_SQL = """
WITH day_rows AS (
    SELECT d.iEmpId, d.dDateIn, d.iShiftId,
           ROW_NUMBER() OVER (PARTITION BY d.iEmpId, d.dDateIn ORDER BY d.iShiftAssignmentId DESC, d.iBodyId DESC) AS rn
    FROM [{database}].dbo.tuPay_ShiftDailyAssignment_Details d
    WHERE d.dDateIn BETWEEN :first_day AND :last_day
)
SELECT LTRIM(RTRIM(e.sCode)) AS employee_code, r.iEmpId AS focus_employee_id, r.dDateIn AS focus_day,
       r.iShiftId AS focus_shift_id
FROM day_rows r
JOIN [{database}].dbo.mPay_Employee e ON e.iMasterId = r.iEmpId
WHERE r.rn = 1 AND e.iStatus = 0
"""

FOCUS_EMPLOYEE_CODES_SQL = (
    "SELECT LTRIM(RTRIM(sCode)) AS code, iMasterId FROM [{database}].dbo.mPay_Employee WHERE iMasterId > 0 AND iStatus = 0"
)

RosterAction = Literal["assign", "keep", "replace", "conflict", "skip_no_roster", "skip_not_in_focus"]


@dataclass
class Segment:
    start: date
    end: date | None
    shift_code: str


@dataclass
class RosterLine:
    action: RosterAction
    employee_id: Any
    employee_code: str
    employee_name: str
    segments: list[Segment] = field(default_factory=list)
    close_ids: list[str] = field(default_factory=list)
    delete_ids: list[str] = field(default_factory=list)
    main_shift: str = ""
    exception_shifts: dict[str, int] = field(default_factory=dict)
    days_without_shift: int = 0
    route_days_dropped: int = 0
    reason: str = ""


def focus_day(day: date) -> int:
    """Focus packs dates as year << 16 | month << 8 | day."""
    return (day.year << 16) | (day.month << 8) | day.day


def from_focus_day(value: int) -> date:
    return date(value >> 16, (value >> 8) & 0xFF, value & 0xFF)


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def resolve_day(segments: list[Segment], day: date) -> str | None:
    """Same rule as attendance: of the assignments covering the day, the latest start wins."""
    covering = [s for s in segments if s.start <= day and (s.end is None or s.end >= day)]
    return max(covering, key=lambda s: s.start).shift_code if covering else None


def settle_route_days(
    daily: dict[date, str | None],
    shifts_by_code: dict[str, TtShiftRow],
    route_until: date | None,
    own_shifts: frozenset[str] = frozenset(),
) -> tuple[dict[date, str | None], list[date]]:
    """Route days on the route shift's weekly off or after `route_until` take the nearest regular
    shift (the one before, else the one after), or no shift when there is none. A route shift in
    `own_shifts` is the employee's everyday shift and counts as regular. Returns the settled days
    and the days changed."""

    def is_route(code: str | None) -> bool:
        return code is not None and code not in own_shifts and shifts_by_code[code].shift_type == "route"

    days = sorted(daily)
    before: dict[date, str | None] = {}
    after: dict[date, str | None] = {}
    last: str | None = None
    for day in days:
        if daily[day] is not None and not is_route(daily[day]):
            last = daily[day]
        before[day] = last
    last = None
    for day in reversed(days):
        if daily[day] is not None and not is_route(daily[day]):
            last = daily[day]
        after[day] = last

    settled = dict(daily)
    changed: list[date] = []
    for day in days:
        code = daily[day]
        if not is_route(code):
            continue
        regular = before[day] or after[day]
        off = day.weekday() in parse_weekly_off(shifts_by_code[code].weekly_off_days)
        if (off and regular is not None) or (route_until is not None and day > route_until):
            settled[day] = regular
            changed.append(day)
    return settled, changed


def build_segments(daily: dict[date, str | None], start: date, until: date, lookahead: date) -> list[Segment]:
    """Compress a day -> shift map into open-ended shifts plus dated exception runs."""
    runs: list[list[Any]] = []
    for day in _days(start, lookahead):
        code = daily.get(day)
        if runs and runs[-1][2] == code:
            runs[-1][1] = day
        else:
            runs.append([day, day, code])

    segments: list[Segment] = []
    open_seg: Segment | None = None
    for i, (first, last, code) in enumerate(runs):
        if first > until:
            break
        open_code = open_seg.shift_code if open_seg else None
        if code == open_code:
            continue
        returns_to_open = i + 1 < len(runs) and runs[i + 1][2] == open_code
        if code is None:
            if open_seg is not None:
                open_seg.end = first - timedelta(days=1)
                open_seg = None
            continue
        if returns_to_open:
            segments.append(Segment(first, min(last, until), code))
            continue
        if open_seg is not None:
            open_seg.end = first - timedelta(days=1)
        open_seg = Segment(first, None, code)
        segments.append(open_seg)
    return segments


def plan_roster(
    *,
    start: date,
    until: date,
    employees: list[EmployeeRow],
    focus_codes: set[str],
    focus_days: dict[str, dict[date, int]],
    shifts_by_code: dict[str, TtShiftRow],
    assignments: list[TtEmployeeShiftRow],
    replace_future: bool = False,
    ambiguous_codes: frozenset[str] = frozenset(),
    route_until: date | None = None,
) -> list[RosterLine]:
    """focus_days: employee code -> {day: Focus shift id}, covering start .. until + lookahead.
    Route days after `route_until` (None = no limit) are not taken."""
    lookahead = until + timedelta(days=LOOKAHEAD_DAYS)
    usable = {code for code, row in shifts_by_code.items() if row.deleted_at is None and row.is_active}
    code_by_shift_id = {row.id: row.code for row in shifts_by_code.values()}
    by_employee: dict[str, list[TtEmployeeShiftRow]] = {}
    for item in assignments:
        if item.deleted_at is None:
            by_employee.setdefault(str(item.employee_id), []).append(item)
    window = _days(start, until)

    plan: list[RosterLine] = []
    for emp in sorted(employees, key=lambda e: e.code):
        line = RosterLine("assign", emp.id, emp.code, emp.full_name)
        plan.append(line)
        if emp.code in ambiguous_codes:
            line.action, line.reason = "conflict", "code is used by more than one live Focus employee"
            continue
        if emp.code not in focus_codes:
            line.action, line.reason = "skip_not_in_focus", "employee code not found in Focus"
            continue
        raw = focus_days.get(emp.code, {})
        daily: dict[date, str | None] = {}
        for day in _days(start, lookahead):
            code = hcm_code(raw[day]) if day in raw else None
            daily[day] = code if code in usable else None
        worked = Counter(daily[day] for day in window if daily[day])
        own = frozenset(code for code, n in worked.items() if n * 2 >= len(window))
        daily, changed = settle_route_days(daily, shifts_by_code, route_until, own)
        line.route_days_dropped = sum(1 for day in changed if day <= until)
        wanted = {day: daily[day] for day in window}
        if not any(wanted.values()):
            line.action, line.reason = "skip_no_roster", "no active Focus shift in the period"
            continue

        line.segments = build_segments(daily, start, until, lookahead)
        if any(resolve_day(line.segments, day) != wanted[day] for day in window):
            raise AssertionError(f"roster for {emp.code} does not replay to the Focus days")
        counts = Counter(code for code in wanted.values() if code)
        line.main_shift = counts.most_common(1)[0][0]
        line.exception_shifts = {code: n for code, n in counts.items() if code != line.main_shift}
        line.days_without_shift = sum(1 for code in wanted.values() if code is None)

        own = by_employee.get(str(emp.id), [])
        existing = [Segment(a.effective_from, a.effective_to, code_by_shift_id.get(a.shift_id, "?")) for a in own]
        if own and all(resolve_day(existing, day) == wanted[day] for day in window):
            line.action, line.segments = "keep", []
            continue
        touching = [a for a in own if a.effective_to is None or a.effective_to >= start]
        if not touching:
            continue
        starting_later = [a for a in touching if a.effective_from >= start]
        if starting_later and not replace_future:
            first = min(a.effective_from for a in starting_later)
            line.action = "conflict"
            line.reason = f"HCM already has a different shift plan from {first.isoformat()}; pass --replace-future to use Focus"
            line.segments = []
            continue
        line.action = "replace"
        line.close_ids = [a.id for a in touching if a.effective_from < start]
        line.delete_ids = [a.id for a in starting_later]
        ended = sorted({code_by_shift_id.get(a.shift_id, "?") for a in touching})
        line.reason = f"{', '.join(ended)} ends {(start - timedelta(days=1)).isoformat()}"
    return plan


def load_hcm_side(session: Session, company_id: str) -> dict[str, Any]:
    employees = list(
        session.scalars(
            select(EmployeeRow).where(
                EmployeeRow.company_id == company_id,
                EmployeeRow.deleted_at.is_(None),
                EmployeeRow.active == True,  # noqa: E712 - MSSQL rejects IS 1 from .is_(True)
            )
        )
    )
    shifts = {row.code: row for row in session.scalars(select(TtShiftRow).where(TtShiftRow.company_id == company_id))}
    assignments = list(
        session.scalars(
            select(TtEmployeeShiftRow).where(
                TtEmployeeShiftRow.company_id == company_id,
                TtEmployeeShiftRow.deleted_at.is_(None),
            )
        )
    )
    return {"employees": employees, "shifts_by_code": shifts, "assignments": assignments}


def whatsapp_alerts_on(session: Session, company_id: str) -> bool:
    settings = session.scalar(select(TtCompanyAlertSettingsRow).where(TtCompanyAlertSettingsRow.company_id == company_id))
    if settings is None or not (settings.hr_whatsapp or settings.escalation_whatsapp):
        return False
    return (
        session.scalar(
            select(TtAlertRuleRow.id).where(
                TtAlertRuleRow.company_id == company_id,
                TtAlertRuleRow.is_active == True,  # noqa: E712 - MSSQL rejects IS 1 from .is_(True)
            )
        )
        is not None
    )


def apply_roster(
    session: Session, company_id: str, start: date, plan: list[RosterLine], shifts_by_code: dict[str, TtShiftRow]
) -> dict[str, int]:
    now = utc_now()
    counts: dict[str, int] = {}
    for line in plan:
        counts[line.action] = counts.get(line.action, 0) + 1
        if line.action not in ("assign", "replace"):
            continue
        for assignment_id in line.close_ids:
            row = session.get(TtEmployeeShiftRow, assignment_id)
            row.effective_to = start - timedelta(days=1)
            row.updated_at = now
        for assignment_id in line.delete_ids:
            row = session.get(TtEmployeeShiftRow, assignment_id)
            row.deleted_at = now
            row.updated_at = now
        for seg in line.segments:
            session.add(
                TtEmployeeShiftRow(
                    id=new_id(),
                    company_id=company_id,
                    employee_id=line.employee_id,
                    shift_id=shifts_by_code[seg.shift_code].id,
                    effective_from=seg.start,
                    effective_to=seg.end,
                    created_at=now,
                    updated_at=now,
                )
            )
        counts["rows_written"] = counts.get("rows_written", 0) + len(line.segments)
    session.flush()
    return counts
