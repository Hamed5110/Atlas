"""Pure attendance computation: punch pairing, late/early, overnight, status.

Biometric / HCM research notes (2024–2026)
-----------------------------------------
- eSSL eTimeTrackLite / eBioServer: mandatory fields are Employee Code + **Log date & time**;
  devices emit **site local wall-clock**, not UTC
  (eBioServer Parallel Logs Export; eTimeTrack “Consider Only First And Last Punch”).
- Oracle PeopleSoft Time & Labor: store base TZ, process rules in **local** TZ.
- Odoo ZK / Deltek Replicon: interpret punch in **device/site timezone**, display in employee local.
- Equily / India HCM guides: ambiguous local timestamps + false UTC cause wrong calendar day
  and “present but marked absent”. Prefer ISO with offset **or** explicit site TZ + wall-clock.
- SQL Server DATE + TIME (or DATETIME with date 1900-01-01): must **compose** date+time
  (SQLServerCentral DATEADD/DATEDIFF pattern; pyodbc returns TIME as datetime.time).

ATLAS locked TZ: Asia/Bahrain (UTC+3, no DST). Store punches as **naive local wall-clock**
(or Asia/Bahrain-aware). Never stamp ``tzinfo=UTC`` on biometric local times.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Iterable, Literal


Status = Literal[
    "Present",
    "Late",
    "Absent",
    "Absent (Pending)",
    "On Leave",
    "Sick Leave",  # reserved — leave plan wires this later
    "Annual Leave",  # reserved — leave plan wires this later
    "Missing Punch",
    "Half Day",
    "Weekly Off",
    "Holiday",
    "No Shift",
]

# Days that are not working days: never alerted, never counted as absent.
OFF_STATUSES = frozenset({"Holiday", "Weekly Off", "No Shift"})
# Planned absence (SAP 2001 / SF Time Off): never WA late/absent digests.
LEAVE_STATUSES = frozenset({"On Leave"})
NON_WORK_STATUSES = OFF_STATUSES | LEAVE_STATUSES

# Sentinel year used by SQL Server when a TIME is coerced to DATETIME
_SQL_TIME_SENTINEL_YEAR = 1900


@dataclass(frozen=True)
class PunchEvent:
    direction: str  # IN / OUT
    at: datetime


WEEKDAY_CODES = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")


def parse_weekly_off(value: str | None) -> frozenset[int]:
    """'FRI,SAT' -> {4, 5} (date.weekday numbers); unknown tokens are ignored."""
    tokens = {part.strip().upper()[:3] for part in (value or "").split(",")}
    return frozenset(i for i, code in enumerate(WEEKDAY_CODES) if code in tokens)


def format_weekly_off(days: Iterable[int]) -> str:
    return ",".join(WEEKDAY_CODES[i] for i in sorted(set(days)) if 0 <= i < 7)


@dataclass(frozen=True)
class OvertimeRule:
    """Focus-style daily overtime: counted after `after_minutes` of work (0 = shift length),
    dropped when below `min_minutes`, capped at `max_minutes` (0 = no cap). Early arrival
    before shift start counts only when `before_shift` is set. On a weekly off or holiday
    all worked minutes are overtime."""

    enabled: bool = False
    min_minutes: int = 30
    max_minutes: int = 0
    after_minutes: int = 0
    before_shift: bool = False


@dataclass(frozen=True)
class ShiftWindow:
    start_time: time
    end_time: time
    grace_minutes: int
    half_day_minutes: int
    is_overnight: bool
    weekly_off_days: frozenset[int] = frozenset()
    overtime: OvertimeRule = OvertimeRule()
    full_day_minutes: int = 0


@dataclass(frozen=True)
class DayResult:
    first_in: datetime | None
    last_out: datetime | None
    worked_minutes: int
    late_minutes: int
    early_out_minutes: int
    status: Status
    overtime_minutes: int = 0


def _parse_hhmm(value: str) -> time:
    parts = value.strip().split(":")
    h = int(parts[0])
    m = int(parts[1]) if len(parts) > 1 else 0
    return time(hour=h, minute=m)


def shift_from_strings(
    start: str,
    end: str,
    *,
    grace_minutes: int,
    half_day_minutes: int,
    is_overnight: bool | None = None,
    weekly_off_days: str = "",
    overtime: OvertimeRule | None = None,
    full_day_minutes: int = 0,
) -> ShiftWindow:
    st = _parse_hhmm(start)
    et = _parse_hhmm(end)
    overnight = bool(is_overnight) if is_overnight is not None else et <= st
    full = int(full_day_minutes or 0) or int(half_day_minutes or 0)
    return ShiftWindow(
        st,
        et,
        grace_minutes,
        half_day_minutes,
        overnight,
        parse_weekly_off(weekly_off_days),
        overtime or OvertimeRule(),
        full,
    )


def combine(work_date: date, t: time) -> datetime:
    return datetime(work_date.year, work_date.month, work_date.day, t.hour, t.minute, t.second)


def wall_clock(dt: datetime) -> datetime:
    """Strip tz for shift math — punches are site wall-clock (Asia/Bahrain)."""
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def _as_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        return date.fromisoformat(value.strip()[:10])
    return None


def _as_time(value: object) -> time | None:
    if isinstance(value, datetime):
        return value.time().replace(microsecond=0)
    if isinstance(value, time):
        return value.replace(microsecond=0)
    if isinstance(value, str) and value.strip():
        parts = value.strip().split(":")
        if len(parts) >= 2:
            return time(int(parts[0]), int(parts[1]), int(float(parts[2])) if len(parts) > 2 else 0)
    return None


def compose_punch_datetime(
    event_date: object,
    event_time: object,
    *,
    site_tz_name: str = "Asia/Bahrain",
) -> datetime | None:
    """Build one local wall-clock punch timestamp from biometric DATE + TIME columns.

    Algorithm (HCM-aligned):
    1. Prefer composing ``dEventDate`` + time-of-day from ``sEventTime``.
    2. If ``sEventTime`` is a full DATETIME with a real calendar date (year > 1900)
       and ``dEventDate`` is missing, use that datetime's wall-clock.
    3. If ``sEventTime`` is DATETIME on 1900-01-01 (SQL time-as-datetime), take only
       its time-of-day and attach ``dEventDate``.
    4. Never attach UTC — biometric logs are site local (Bahrain). ``site_tz_name``
       is recorded for callers; storage remains naive local wall-clock.
    """
    _ = site_tz_name  # documented contract for company preference
    d = _as_date(event_date)
    t_part = _as_time(event_time)

    if isinstance(event_time, datetime):
        # Full timestamp from device middleware
        if event_time.year > _SQL_TIME_SENTINEL_YEAR:
            if d is None or d == event_time.date():
                return wall_clock(event_time).replace(microsecond=0)
            # Date column disagrees — trust date column + time-of-day (eTimeTrack split cols)
            if t_part is not None and d is not None:
                return combine(d, t_part)
            return wall_clock(event_time).replace(microsecond=0)
        # 1900-01-01 sentinel → time only
        t_part = event_time.time().replace(microsecond=0)

    if d is None and isinstance(event_date, datetime) and event_date.year > _SQL_TIME_SENTINEL_YEAR:
        d = event_date.date()
        if t_part is None:
            t_part = event_date.time().replace(microsecond=0)

    if d is None or t_part is None:
        return None
    return combine(d, t_part)


def normalize_direction(raw: str) -> str:
    d = (raw or "").strip().upper()
    if d in {"IN", "I", "0", "CHECKIN", "CHECK-IN", "ENTRY"}:
        return "IN"
    if d in {"OUT", "O", "1", "CHECKOUT", "CHECK-OUT", "EXIT"}:
        return "OUT"
    return d


MIN_DAY_SPAN_MINUTES = 120


def pair_punches(punches: Iterable[PunchEvent]) -> tuple[datetime | None, datetime | None]:
    """FILO — First IN, Last OUT (eTimeTrack / ZK fingerprint HCM pattern)."""
    ordered = sorted(punches, key=lambda p: wall_clock(p.at))
    first_in: datetime | None = None
    last_out: datetime | None = None
    for p in ordered:
        direction = normalize_direction(p.direction)
        at = wall_clock(p.at)
        if direction == "IN":
            if first_in is None:
                first_in = at
        elif direction == "OUT":
            last_out = at  # keep last OUT (FILO)
    # Direction-less devices: fall back to earliest / latest punch of the day
    if first_in is None and last_out is None and ordered:
        times = [wall_clock(p.at) for p in ordered]
        first_in = min(times)
        last_out = max(times) if len(times) > 1 else None
    elif first_in is None and ordered:
        # Only OUTs — still show last punch as out; missing in
        last_out = wall_clock(ordered[-1].at)
    # Wrong key pressed (IN at night, OUT in the morning, or two INs): when the keyed pair is
    # inverted or one-sided but the punches span a working day, use earliest / latest punch
    # (ZKTeco BioTime "auto" punch state).
    times = [wall_clock(p.at) for p in ordered]
    if len(times) >= 2 and (max(times) - min(times)) >= timedelta(minutes=MIN_DAY_SPAN_MINUTES):
        if first_in is None or last_out is None or last_out <= first_in:
            first_in, last_out = min(times), max(times)
    return first_in, last_out


def format_punch_wall_clock(dt: datetime | None) -> str | None:
    """API/UI contract: local wall-clock string without Z (avoids browser TZ shift)."""
    if dt is None:
        return None
    local = wall_clock(dt)
    return local.strftime("%Y-%m-%dT%H:%M:%S")


def format_punch_hhmm(dt: datetime | None) -> str:
    """Human punch time for WhatsApp matter (HH:MM local)."""
    if dt is None:
        return "—"
    return wall_clock(dt).strftime("%H:%M")


# WA buffer UI removed — alerts fire at late rule (shift start + late-after), no extra wait.
DEFAULT_WA_ALERT_BUFFER_MINUTES = 0
# Company rule: an employee is late when they clock in more than this many minutes after shift start.
DEFAULT_LATE_AFTER_MINUTES = 15
# Early-out grace UI removed — any leave before shift end counts (0 tolerance).
DEFAULT_EARLY_OUT_GRACE_MINUTES = 0


def wa_alert_fire_at(
    work_date: date,
    shift_start: time | str,
    *,
    grace_minutes: int,
    alert_buffer_minutes: int = DEFAULT_WA_ALERT_BUFFER_MINUTES,
) -> datetime:
    """First WA fire time = shift start + late-after minutes.

    ``alert_buffer_minutes`` is ignored (always 0): product rule is late-rule only.
    """
    st = _parse_hhmm(shift_start) if isinstance(shift_start, str) else shift_start
    grace = max(0, int(grace_minutes))
    _ = alert_buffer_minutes  # retained for call-site compatibility; never applied
    return combine(work_date, st) + timedelta(minutes=grace)


def wa_shift_end_fire_at(
    work_date: date,
    shift_end: time | str,
    *,
    is_overnight: bool,
    offset_minutes: int,
) -> datetime:
    """Missing-out / end-anchored alerts fire at shift end + offset."""
    et = _parse_hhmm(shift_end) if isinstance(shift_end, str) else shift_end
    day = work_date + timedelta(days=1) if is_overnight else work_date
    return combine(day, et) + timedelta(minutes=max(0, int(offset_minutes)))


def should_enqueue_late_wa(
    *,
    now_local: datetime,
    fire_at: datetime,
    status: str,
    late_minutes: int,
    first_in: datetime | None,
) -> bool:
    """Late / no-show WA after grace+buffer (requires shift assignment upstream)."""
    if now_local < fire_at:
        return False
    if status in NON_WORK_STATUSES:
        return False
    if first_in is None and status in ("Absent", "Absent (Pending)"):
        return True
    return status == "Late" and late_minutes > 0


def should_enqueue_no_show_escalation(
    *,
    now_local: datetime,
    fire_at: datetime,
    offset_minutes: int,
    first_in: datetime | None,
    status: str,
) -> bool:
    """Escalation ladder measured from grace+buffer fire point (not raw shift start)."""
    if first_in is not None:
        return False
    if status in NON_WORK_STATUSES:
        return False
    return now_local >= fire_at + timedelta(minutes=max(0, int(offset_minutes)))


def build_tt_whatsapp_matter(
    *,
    alert_type: str,
    employee_code: str,
    employee_name: str,
    work_date: date,
    status: str,
    late_minutes: int = 0,
    early_out_minutes: int = 0,
    first_in: datetime | None = None,
    last_out: datetime | None = None,
    shift_code: str = "",
    shift_name: str = "",
    shift_start: str = "",
    shift_end: str = "",
    grace_minutes: int = 0,
    alert_buffer_minutes: int = DEFAULT_WA_ALERT_BUFFER_MINUTES,
    company_name: str = "",
    recipient_role: str = "",
) -> str:
    """Oracle / Synktime-style matter: identity, schedule, punches, policy window."""
    titles = {
        "late": "Late / Not punched",
        "not_reported_1h": "Still not reported",
        "escalation_2h": "Escalation — no punch",
        "missing_out": "Missing clock-out",
        "resolved": "Resolved — punch received",
    }
    title = titles.get(alert_type, alert_type.replace("_", " ").title())
    shift_line = "—"
    if shift_code or shift_name or shift_start:
        label = " ".join(p for p in (shift_code, shift_name) if p).strip() or "Shift"
        window = f"{shift_start or '?'}–{shift_end or '?'}" if (shift_start or shift_end) else ""
        shift_line = f"{label} ({window})" if window else label
    role_note = {
        "rm": "To: Reporting Manager",
        "hr": "To: HR",
        "escalation": "To: Escalation",
    }.get((recipient_role or "").lower(), "")
    lines = [
        f"ATLAS Attendance — {title}",
        f"Employee: {employee_code} — {employee_name}",
        f"Date: {work_date.strftime('%d/%m/%Y')}",
        f"Shift: {shift_line}",
        f"Policy: late after {grace_minutes} min + WA buffer {alert_buffer_minutes} min",
        f"Status: {status}",
    ]
    if late_minutes > 0:
        lines.append(f"Late by: {late_minutes} min (from shift start)")
    if early_out_minutes > 0:
        lines.append(f"Early out: {early_out_minutes} min")
    lines.append(f"First IN: {format_punch_hhmm(first_in)}")
    lines.append(f"Last OUT: {format_punch_hhmm(last_out)}")
    if company_name:
        lines.append(f"Company: {company_name}")
    if role_note:
        lines.append(role_note)
    lines.append("Please follow up as per attendance policy.")
    return "\n".join(lines)


def early_out_minutes_from_end(
    last_out: datetime,
    shift_end: datetime,
    early_out_grace_minutes: int,
) -> int:
    """Minutes left early; 0 within end tolerance (SAP DPTOL end grace)."""
    if last_out >= shift_end:
        return 0
    raw = int((shift_end - last_out).total_seconds() // 60)
    return raw if raw > max(0, int(early_out_grace_minutes)) else 0


def work_day_finished(
    *,
    work_date: date,
    evaluation_now: datetime | None,
) -> bool:
    """True when Missing Punch may finalize.

    Same calendar day is still open (employee may punch out later). Historical
    recompute passes ``evaluation_now=None`` → finished. Live today only finishes
    once local date moves past ``work_date`` (next day).
    """
    if evaluation_now is None:
        return True
    return evaluation_now.date() > work_date


def compute_day(
    *,
    work_date: date,
    punches: Iterable[PunchEvent],
    shift: ShiftWindow | None,
    calendar_type: str | None,
    absent_pending: bool = False,
    evaluation_now: datetime | None = None,
    on_leave: bool = False,
    early_out_grace_minutes: int = DEFAULT_EARLY_OUT_GRACE_MINUTES,
) -> DayResult:
    """Evaluate one attendance day (SAP-style: planned leave > punches > unauthorized absence).

    ``evaluation_now`` (SAP TE20 / SF late window): with no punch, do not finalize
    ``Absent`` until after shift start + grace. Before that window the day stays
    ``Absent (Pending)`` (awaiting punch). Past days (``evaluation_now`` None or
    after the window) finalize ``Absent``.

    **Missing Punch** only after the work calendar day is finished (next day /
    historical recompute). Same day with IN and no OUT stays Present/Late so the
    open shift is not flagged incomplete. Same day with no punches → Absent
    (after the late window).
    """
    if calendar_type is None and shift is not None and work_date.weekday() in shift.weekly_off_days:
        calendar_type = "weekly_off"
    if calendar_type in ("holiday", "weekly_off"):
        off_status: Status = "Holiday" if calendar_type == "holiday" else "Weekly Off"
        first_in, last_out = pair_punches(punches)
        if first_in is None or last_out is None:
            return DayResult(None, None, 0, 0, 0, off_status)
        worked = max(0, int((last_out - first_in).total_seconds() // 60))
        overtime = overtime_minutes(work_date=work_date, first_in=first_in, last_out=last_out, shift=shift, day_off=True)
        return DayResult(first_in, last_out, worked, 0, 0, off_status, overtime)

    # SAP Time Off collision: approved leave wins over unauthorized absence.
    if on_leave:
        first_in, last_out = pair_punches(punches)
        worked = (
            max(0, int((last_out - first_in).total_seconds() // 60))
            if first_in is not None and last_out is not None
            else 0
        )
        return DayResult(first_in, last_out, worked, 0, 0, "On Leave")

    finished = work_day_finished(work_date=work_date, evaluation_now=evaluation_now)
    first_in, last_out = pair_punches(punches)

    # OUT without IN — incomplete pair; wait until next day to flag Missing Punch.
    if first_in is None and last_out is not None:
        if not finished:
            # Day still open — do not escalate; treat as no usable IN yet → Absent path below
            # only when there is truly no presence. Keep OUT visible, status Absent after window.
            if shift is None:
                return DayResult(None, last_out, 0, 0, 0, "Present")
            if evaluation_now is not None:
                start_dt = combine(work_date, shift.start_time)
                late_cutoff = start_dt + timedelta(minutes=max(0, int(shift.grace_minutes)))
                if evaluation_now < late_cutoff:
                    return DayResult(None, last_out, 0, 0, 0, "Absent (Pending)")
            return DayResult(None, last_out, 0, 0, 0, "Absent")
        return DayResult(None, last_out, 0, 0, 0, "Missing Punch")

    if first_in is None:
        # No punches → Absent (never "No Shift"). Unassigned shift is still unauthorized
        # absence for attendance display; holidays/weekly offs are handled above.
        if shift is None:
            status_ns: Status = "Absent (Pending)" if absent_pending else "Absent"
            return DayResult(None, None, 0, 0, 0, status_ns)
        # Same day / any day with zero punches → Absent (after late window), never Missing Punch.
        if evaluation_now is not None:
            start_dt = combine(work_date, shift.start_time)
            late_cutoff = start_dt + timedelta(minutes=max(0, int(shift.grace_minutes)))
            if evaluation_now < late_cutoff:
                return DayResult(None, None, 0, 0, 0, "Absent (Pending)")
        status: Status = "Absent (Pending)" if absent_pending else "Absent"
        return DayResult(None, None, 0, 0, 0, status)

    if shift is None:
        worked = int((last_out - first_in).total_seconds() // 60) if last_out else 0
        if last_out is None:
            # Open day: presence without OUT is not Missing Punch yet.
            status = "Missing Punch" if finished else "Present"
            return DayResult(first_in, None, 0, 0, 0, status)
        return DayResult(first_in, last_out, max(0, worked), 0, 0, "Present")

    start_dt = combine(work_date, shift.start_time)
    if shift.is_overnight:
        end_dt = combine(work_date + timedelta(days=1), shift.end_time)
    else:
        end_dt = combine(work_date, shift.end_time)

    late = late_minutes_from_start(first_in, start_dt, shift.grace_minutes)

    if last_out is None:
        if finished:
            return DayResult(first_in, None, 0, late, 0, "Missing Punch")
        # Same day — shift still open: show attendance from IN only.
        open_status: Status = "Late" if late > 0 else "Present"
        return DayResult(first_in, None, 0, late, 0, open_status)

    worked = max(0, int((last_out - first_in).total_seconds() // 60))
    early = early_out_minutes_from_end(last_out, end_dt, early_out_grace_minutes)

    full_min = int(shift.full_day_minutes or 0) or int(shift.half_day_minutes or 0)
    half_min = int(shift.half_day_minutes or 0)
    if half_min > 0 and half_min < full_min and worked < half_min:
        status = "Absent"
    elif full_min > 0 and worked < full_min:
        status = "Half Day"
    elif late > 0:
        status = "Late"
    else:
        status = "Present"
    overtime = overtime_minutes(work_date=work_date, first_in=first_in, last_out=last_out, shift=shift, day_off=False)
    return DayResult(first_in, last_out, worked, late, early, status, overtime)


def late_after_setting(value: int | None) -> int:
    """Company late rule in minutes; unset means the 15-minute default."""
    return DEFAULT_LATE_AFTER_MINUTES if value is None else max(0, min(int(value), 240))


def late_minutes_from_start(first_in: datetime, shift_start: datetime, late_after_minutes: int) -> int:
    """Whole minutes after shift start; late only beyond `late_after_minutes`, then counted from
    shift start (Focus fNormalLate, Zoho/Keka convention): 08:00 start, 15 min rule -> 08:15:59 is
    on time, 08:16 is 16 minutes late."""
    after_start = int((first_in - shift_start).total_seconds() // 60)
    return after_start if after_start > max(0, late_after_minutes) else 0


def shift_minutes(shift: ShiftWindow) -> int:
    start = shift.start_time.hour * 60 + shift.start_time.minute
    end = shift.end_time.hour * 60 + shift.end_time.minute
    length = end - start
    return length if length > 0 else length + 24 * 60


def overtime_minutes(
    *,
    work_date: date,
    first_in: datetime,
    last_out: datetime,
    shift: ShiftWindow | None,
    day_off: bool,
) -> int:
    if shift is None or not shift.overtime.enabled:
        return 0
    rule = shift.overtime
    if day_off:
        extra = int((last_out - first_in).total_seconds() // 60)
    else:
        counted_from = first_in if rule.before_shift else max(first_in, combine(work_date, shift.start_time))
        counted = int((last_out - counted_from).total_seconds() // 60)
        extra = counted - (rule.after_minutes or shift_minutes(shift))
    if extra <= 0 or extra < rule.min_minutes:
        return 0
    return min(extra, rule.max_minutes) if rule.max_minutes > 0 else extra
