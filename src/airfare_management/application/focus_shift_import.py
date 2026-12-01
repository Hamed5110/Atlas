"""Bring the active Focus shift master (tPay_Shift) into the Time Tracking shift master (tt_shift).

Focus is read once by an operator script; nothing here connects to Focus at runtime.

Field rules (checked against Focus8080 attendance history):
- Times are packed integers: hour << 16 | minute << 8 | second.
- Focus marks a day late from minute `fInTimeLateMark` after shift start (mark 16 means 08:16:00 is
  late, 08:15:59 is not). Time Tracking marks late from minute grace + 1, so grace = mark - 1.
- Time Tracking shows "Half Day" when worked minutes fall below `full_day_minutes` (Focus
  `fMinimumHrsforFullDay`). `half_day_minutes` is the lower floor (below it → Absent).
- Only shifts with bIsActive = 1 are imported. Focus leaves the flag NULL on old shifts and no
  employee is rostered on any of them. Focus still rosters live employees on a few shifts flagged
  inactive (e.g. a personal maternity shift); those are imported when passed as `in_use`.
- Names starting "(R)" are route shifts: worked on single days on top of the regular shift.
- Weekly off days come from the shift's Focus calendar, which names them ("Only Friday Off",
  "Friday/Saturday off"); Focus payroll marks those days weekly off (status 86) even when a
  route row sits on them. No calendar means the Bahrain Friday.
- Overtime is on when Focus allows any (iMaxOTHrsPerDay > 0): minimum and maximum OT per day,
  OT starting after iMinWorkingForOT hours of work, and iCalcOTBeforeShift for early arrival.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from airfare_management.infrastructure.schema import new_id, utc_now
from airfare_management.infrastructure.time_tracking_schema import TtShiftRow

CODE_PREFIX = "FS"
DEFAULT_HALF_DAY_MINUTES = 240
MAX_HALF_DAY_MINUTES = 720
MAX_GRACE_MINUTES = 240

DEFAULT_WEEKLY_OFF = "FRI"
MAX_OT_MINUTES = 1440
ROUTE_PREFIX = re.compile(r"^\(\s*R\s*\)", re.IGNORECASE)
WEEKDAY_WORDS = {
    "MON": "monday",
    "TUE": "tuesday",
    "WED": "wednesday",
    "THU": "thursday",
    "FRI": "friday",
    "SAT": "saturday",
    "SUN": "sunday",
}

FOCUS_SHIFT_SQL = """
SELECT s.iShiftId, s.sName, s.bIsActive, s.iWorkingInTime, s.iWorkingOutTime, s.fInTimeLateMark,
       s.fMinimumHrsforFullDay, c.sName AS calendar_name, s.iMinOTHrsPerDay, s.iMaxOTHrsPerDay,
       s.iMinWorkingForOT, s.iCalcOTBeforeShift
FROM [{database}].dbo.tPay_Shift s
LEFT JOIN [{database}].dbo.tPay_Calendar c ON c.iTransId = s.iCalendarId
ORDER BY s.iShiftId
"""

Action = Literal["create", "update", "unchanged", "deactivate", "skip_inactive", "skip_deleted", "invalid"]


@dataclass(frozen=True)
class FocusShift:
    shift_id: int
    name: str
    is_active: bool | None
    working_in: int | None
    working_out: int | None
    late_mark: Decimal | None
    full_day_hours: Decimal | None
    calendar_name: str = ""
    min_ot_hours: Decimal | None = None
    max_ot_hours: Decimal | None = None
    min_working_for_ot_hours: Decimal | None = None
    ot_before_shift: bool = False

    @classmethod
    def from_row(cls, row: Any) -> FocusShift:
        return cls(
            shift_id=int(row.iShiftId),
            name=row.sName or "",
            is_active=None if row.bIsActive is None else bool(row.bIsActive),
            working_in=row.iWorkingInTime,
            working_out=row.iWorkingOutTime,
            late_mark=_decimal(row.fInTimeLateMark),
            full_day_hours=_decimal(row.fMinimumHrsforFullDay),
            calendar_name=row.calendar_name or "",
            min_ot_hours=_decimal(row.iMinOTHrsPerDay),
            max_ot_hours=_decimal(row.iMaxOTHrsPerDay),
            min_working_for_ot_hours=_decimal(row.iMinWorkingForOT),
            ot_before_shift=bool(row.iCalcOTBeforeShift),
        )


def _decimal(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


@dataclass
class PlannedShift:
    action: Action
    code: str
    focus_id: int
    values: dict[str, Any] = field(default_factory=dict)
    changes: dict[str, tuple[Any, Any]] = field(default_factory=dict)
    reason: str = ""


def decode_focus_time(value: int | None) -> str:
    """Packed Focus time to HH:MM; seconds are dropped because shift times are whole minutes."""
    if value is None or value < 0:
        raise ValueError(f"Focus time {value!r} is not set.")
    hour, minute = value >> 16, (value >> 8) & 0xFF
    if hour > 23 or minute > 59:
        raise ValueError(f"Focus time {value} decodes to {hour}:{minute:02d}.")
    return f"{hour:02d}:{minute:02d}"


def hcm_code(focus_shift_id: int) -> str:
    return f"{CODE_PREFIX}{focus_shift_id:03d}"


def clean_name(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip()[:120]


def grace_from_late_mark(late_mark: Decimal | None) -> int:
    if late_mark is None or late_mark <= 0:
        return 0
    minutes = int(late_mark.to_integral_value(rounding=ROUND_HALF_UP))
    return min(MAX_GRACE_MINUTES, max(0, minutes - 1))


def _minutes(hhmm: str) -> int:
    hour, minute = hhmm.split(":")
    return int(hour) * 60 + int(minute)


def shift_length_minutes(start: str, end: str) -> int:
    length = _minutes(end) - _minutes(start)
    return length if length > 0 else length + 24 * 60


def full_day_from_focus(full_day_hours: Decimal | None, start: str, end: str) -> int:
    if full_day_hours is None or full_day_hours <= 0:
        return min(DEFAULT_HALF_DAY_MINUTES, shift_length_minutes(start, end))
    minutes = int((full_day_hours * 60).to_integral_value(rounding=ROUND_HALF_UP))
    return min(MAX_HALF_DAY_MINUTES, max(1, minutes))


def half_day_from_full_day(full_day_hours: Decimal | None, start: str, end: str) -> int:
    """Legacy helper — returns Focus full-day minutes (kept for older call sites)."""
    return full_day_from_focus(full_day_hours, start, end)


def shift_type_for(name: str) -> str:
    return "route" if ROUTE_PREFIX.match(name.strip()) else "regular"


def weekly_off_from_calendar(calendar_name: str) -> str:
    words = calendar_name.lower()
    days = [code for code, word in WEEKDAY_WORDS.items() if word in words]
    return ",".join(days) or DEFAULT_WEEKLY_OFF


def hours_to_minutes(hours: Decimal | None, cap: int = MAX_OT_MINUTES) -> int:
    if hours is None or hours <= 0:
        return 0
    return min(cap, int((hours * 60).to_integral_value(rounding=ROUND_HALF_UP)))


def to_hcm_values(shift: FocusShift) -> dict[str, Any]:
    start = decode_focus_time(shift.working_in)
    end = decode_focus_time(shift.working_out)
    if start == end:
        raise ValueError("start and end time are the same")
    name = clean_name(shift.name)
    if not name:
        raise ValueError("shift has no name")
    return {
        "name": name,
        "start_time": start,
        "end_time": end,
        "grace_minutes": grace_from_late_mark(shift.late_mark),
        "full_day_minutes": full_day_from_focus(shift.full_day_hours, start, end),
        "half_day_minutes": max(
            1, full_day_from_focus(shift.full_day_hours, start, end) // 2
        ),
        "is_overnight": _minutes(end) <= _minutes(start),
        "is_active": True,
        "shift_type": shift_type_for(name),
        "weekly_off_days": weekly_off_from_calendar(shift.calendar_name),
        "ot_enabled": hours_to_minutes(shift.max_ot_hours) > 0,
        "ot_min_minutes": hours_to_minutes(shift.min_ot_hours, cap=720),
        "ot_max_minutes": hours_to_minutes(shift.max_ot_hours),
        "ot_after_minutes": hours_to_minutes(shift.min_working_for_ot_hours),
        "ot_before_shift": shift.ot_before_shift,
    }


def plan_import(
    focus_shifts: list[FocusShift],
    existing: dict[str, TtShiftRow],
    *,
    update_existing: bool = False,
    in_use: frozenset[int] = frozenset(),
) -> list[PlannedShift]:
    """Decide per Focus shift; `existing` maps code to the company's tt_shift rows (deleted included).
    Shifts in `in_use` (Focus ids still rostered on live employees) are imported even when not active."""
    plan: list[PlannedShift] = []
    for shift in focus_shifts:
        code = hcm_code(shift.shift_id)
        row = existing.get(code)
        if shift.is_active is not True and shift.shift_id not in in_use:
            if row is not None and row.deleted_at is None and row.is_active and update_existing:
                plan.append(PlannedShift("deactivate", code, shift.shift_id, reason="no longer active in Focus"))
            else:
                state = "inactive" if shift.is_active is False else "not flagged active"
                plan.append(PlannedShift("skip_inactive", code, shift.shift_id, reason=f"{state} in Focus"))
            continue
        try:
            values = to_hcm_values(shift)
        except ValueError as exc:
            plan.append(PlannedShift("invalid", code, shift.shift_id, reason=str(exc)))
            continue
        if row is None:
            plan.append(PlannedShift("create", code, shift.shift_id, values))
            continue
        if row.deleted_at is not None:
            plan.append(PlannedShift("skip_deleted", code, shift.shift_id, values, reason="deleted in HCM; left deleted"))
            continue
        changes = {k: (getattr(row, k), v) for k, v in values.items() if getattr(row, k) != v}
        if not changes:
            plan.append(PlannedShift("unchanged", code, shift.shift_id, values))
        elif update_existing:
            plan.append(PlannedShift("update", code, shift.shift_id, values, changes))
        else:
            plan.append(
                PlannedShift("unchanged", code, shift.shift_id, values, changes, reason="differs; pass --update-existing")
            )
    return plan


def existing_shifts(session: Session, company_id: str) -> dict[str, TtShiftRow]:
    rows = session.scalars(select(TtShiftRow).where(TtShiftRow.company_id == company_id))
    return {row.code: row for row in rows}


def apply_plan(session: Session, company_id: str, plan: list[PlannedShift]) -> dict[str, int]:
    """Write the plan in the caller's transaction; returns counts per action."""
    rows = existing_shifts(session, company_id)
    now = utc_now()
    counts: dict[str, int] = {}
    for item in plan:
        counts[item.action] = counts.get(item.action, 0) + 1
        if item.action == "create":
            session.add(TtShiftRow(id=new_id(), company_id=company_id, code=item.code, created_at=now, updated_at=now, **item.values))
        elif item.action == "update":
            row = rows[item.code]
            for key, value in item.values.items():
                setattr(row, key, value)
            row.updated_at = now
        elif item.action == "deactivate":
            row = rows[item.code]
            row.is_active = False
            row.updated_at = now
    session.flush()
    return counts
