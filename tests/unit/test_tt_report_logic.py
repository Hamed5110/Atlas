"""Report logic benchmarked on Zoho People / Keka / greytHR / ZKTeco BioTime / Bradford Factor."""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

from airfare_management.application.tt_report_catalog import (
    EMPLOYEE_SUMMARY_COLUMNS,
    build_calendar,
    calendar_end,
    calendar_table,
    TT_REPORT_KINDS,
    _Bucket,
    bradford_band,
    classify_day,
    tt_report_title,
)
from airfare_management.domain.time_attendance import PunchEvent, compute_day, pair_punches, shift_from_strings

DAY = date(2026, 10, 20)
SHIFT = SimpleNamespace(code="FS01", start_time="08:00", end_time="17:00", is_overnight=False)


def _day(status: str, *, first_in=None, last_out=None, late=0, work_date=DAY):
    return SimpleNamespace(
        status=status, first_in=first_in, last_out=last_out, late_minutes=late, work_date=work_date
    )


def _at(h: int, m: int = 0, d: date = DAY) -> datetime:
    return datetime(d.year, d.month, d.day, h, m)


LATER = datetime(2026, 10, 27, 12, 0)


def test_off_days_are_not_scheduled() -> None:
    assert classify_day(_day("Weekly Off"), SHIFT, now=LATER) == "weekly_off"
    assert classify_day(_day("Holiday"), SHIFT, now=LATER) == "holiday"
    assert classify_day(_day("No Shift"), None, now=LATER) == "no_shift"


def test_present_late_half_day_absent() -> None:
    assert classify_day(_day("Present", first_in=_at(8), last_out=_at(17)), SHIFT, now=LATER) == "present"
    assert classify_day(_day("Late", first_in=_at(8, 20), last_out=_at(17), late=20), SHIFT, now=LATER) == "late"
    assert classify_day(_day("Half Day", first_in=_at(8), last_out=_at(11)), SHIFT, now=LATER) == "half_day"
    assert classify_day(_day("Absent"), SHIFT, now=LATER) == "absent"
    assert classify_day(_day("Absent (Pending)"), SHIFT, now=LATER) == "absent"


def test_one_sided_punch_is_missing_punch() -> None:
    assert classify_day(_day("Missing Punch", first_in=_at(8)), SHIFT, now=LATER) == "missing_punch"
    assert classify_day(_day("Missing Punch", last_out=_at(17)), SHIFT, now=LATER) == "missing_punch"


def test_today_open_shift_is_on_duty_not_missing_punch() -> None:
    today = date(2026, 10, 27)
    row = _day("Missing Punch", first_in=_at(8, 0, today), work_date=today)
    assert classify_day(row, SHIFT, now=datetime(2026, 10, 27, 11, 0)) == "on_duty"
    assert classify_day(row, SHIFT, now=datetime(2026, 10, 27, 18, 0)) == "missing_punch"


def test_today_before_shift_start_is_not_absent() -> None:
    today = date(2026, 10, 27)
    row = _day("Absent", work_date=today)
    assert classify_day(row, SHIFT, now=datetime(2026, 10, 27, 7, 0)) == "not_started"
    assert classify_day(row, SHIFT, now=datetime(2026, 10, 27, 9, 0)) == "absent"


def test_attendance_counts_half_day_as_half() -> None:
    b = _Bucket("A", "1", "D", "")
    b.kinds.update({"present": 20, "late": 2, "half_day": 2, "absent": 2, "weekly_off": 4})
    assert b.scheduled == 26
    assert b.attended == 23.0


def test_absence_spells_ignore_off_days_between() -> None:
    b = _Bucket("A", "1", "D", "")
    seq = ["present", "absent", "weekly_off", "absent", "present", "absent", "present"]
    b.days = [(date(2026, 10, i + 1), k) for i, k in enumerate(seq)]
    absent, spells, longest, adjacent = b.absence_stats()
    assert (absent, spells, longest) == (3, 2, 2)
    assert adjacent == 2
    assert spells * spells * absent == 12


def test_bradford_bands() -> None:
    assert bradford_band(50) == "OK"
    assert bradford_band(51) == "Watch"
    assert bradford_band(125) == "Review"
    assert bradford_band(400) == "Action"


def test_out_only_punch_is_missing_punch_not_absent() -> None:
    shift = shift_from_strings("08:00", "17:00", grace_minutes=15, half_day_minutes=240, weekly_off_days="FRI")
    r = compute_day(work_date=DAY, punches=[PunchEvent("OUT", _at(17, 5))], shift=shift, calendar_type=None)
    assert r.status == "Missing Punch"
    assert r.first_in is None and r.last_out is not None


def test_no_shift_and_no_punch_is_absent() -> None:
    """Unassigned shift + no punch → Absent (do not display No Shift on attendance)."""
    r = compute_day(work_date=DAY, punches=[], shift=None, calendar_type=None)
    assert r.status == "Absent"


def test_rostered_no_punch_is_still_absent() -> None:
    shift = shift_from_strings("08:00", "17:00", grace_minutes=15, half_day_minutes=240, weekly_off_days="FRI")
    r = compute_day(work_date=DAY, punches=[], shift=shift, calendar_type=None)
    assert r.status == "Absent"


def test_new_reports_registered() -> None:
    for kind in ("tt-muster-roll", "tt-early-out", "tt-overtime", "tt-absence-pattern"):
        assert kind in TT_REPORT_KINDS
        assert tt_report_title(kind) != kind
    assert {"Scheduled Days", "Punctuality %", "Bradford"} <= set(EMPLOYEE_SUMMARY_COLUMNS)


def test_swapped_keys_use_earliest_and_latest_punch() -> None:
    first_in, last_out = pair_punches([PunchEvent("OUT", _at(7, 14)), PunchEvent("IN", _at(17, 1))])
    assert (first_in, last_out) == (_at(7, 14), _at(17, 1))


def test_two_in_punches_a_day_apart_pair_as_in_and_out() -> None:
    assert pair_punches([PunchEvent("IN", _at(7)), PunchEvent("IN", _at(16))]) == (_at(7), _at(16))


def test_double_tap_is_still_missing_out() -> None:
    assert pair_punches([PunchEvent("IN", _at(7)), PunchEvent("IN", _at(7, 1))]) == (_at(7), None)


def test_normal_keyed_pair_unchanged() -> None:
    assert pair_punches([PunchEvent("IN", _at(7, 55)), PunchEvent("OUT", _at(17, 2))]) == (_at(7, 55), _at(17, 2))


def _emp(code: str, name: str):
    return SimpleNamespace(id=code, code=code, full_name=name, department="Factory")


def _row(work_date, status, *, first_in=None, last_out=None, late=0, early=0, ot=0):
    return SimpleNamespace(
        work_date=work_date, status=status, first_in=first_in, last_out=last_out,
        late_minutes=late, early_out_minutes=early, overtime_minutes=ot,
    )


def test_calendar_end_shows_whole_week_and_month() -> None:
    assert calendar_end(date(2026, 10, 26), date(2026, 10, 27), "this_week") == date(2026, 11, 1)
    assert calendar_end(date(2026, 10, 1), date(2026, 10, 27), "this_month") == date(2026, 10, 31)
    assert calendar_end(date(2026, 2, 1), date(2026, 2, 3), "this_month") == date(2026, 2, 28)
    assert calendar_end(date(2026, 9, 1), date(2026, 9, 30), "last_month") == date(2026, 9, 30)


def test_status_calendar_marks_every_day_and_totals() -> None:
    a = _emp("0001", "Ali")
    d1, d2, d3 = date(2026, 10, 22), date(2026, 10, 23), date(2026, 10, 24)
    kinds = [
        (_row(d1, "Late", first_in=_at(8, 20, d1), last_out=_at(17, 0, d1), late=20), a, SHIFT, "late"),
        (_row(d2, "Weekly Off"), a, SHIFT, "weekly_off"),
        (_row(d3, "Absent"), a, SHIFT, "absent"),
    ]
    cal = build_calendar("hcm-attendance", kinds, d1, d3, LATER)
    assert [d["n"] for d in cal["days"]] == [22, 23, 24]
    cells = cal["rows"][0]["cells"]
    assert cells[d1.isoformat()]["s"] == "L" and cells[d1.isoformat()]["v"] == "00:20"
    assert cells[d2.isoformat()]["s"] == "WO" and cal["days"][1]["off"] is True
    assert cal["rows"][0]["t"] == [1, 1, 1, 0, 1, 50.0]
    assert cal["totals"][0] == "Attended"
    cols, rows = calendar_table(cal)
    assert cols[3:6] == ["22 Thu", "23 Fri", "24 Sat"]
    assert rows[0][3:6] == ("L", "WO", "A")


def test_exception_calendar_keeps_only_people_with_exceptions() -> None:
    a, b = _emp("0001", "Ali"), _emp("0002", "Bina")
    d1, d2 = date(2026, 10, 22), date(2026, 10, 23)
    kinds = [
        (_row(d1, "Late", first_in=_at(8, 40, d1), last_out=_at(17, 0, d1), late=40), a, SHIFT, "late"),
        (_row(d2, "Weekly Off"), a, SHIFT, "weekly_off"),
        (_row(d1, "Present", first_in=_at(8, 0, d1), last_out=_at(17, 0, d1)), b, SHIFT, "present"),
    ]
    cal = build_calendar("tt-latecomers", kinds, d1, d2, LATER)
    assert [r["code"] for r in cal["rows"]] == ["0001"]
    assert cal["rows"][0]["t"] == [1, "00:40"]
    _cols, rows = calendar_table(cal)
    assert rows[0][3:5] == ("00:40", "WO")


def test_no_calendar_for_one_day_or_summary_reports() -> None:
    assert build_calendar("hcm-attendance", [], DAY, DAY, LATER) is None
    assert build_calendar("tt-employee-summary", [], DAY, date(2026, 10, 25), LATER) is None


def test_calendar_lists_rostered_staff_before_unassigned_records() -> None:
    idle = SimpleNamespace(id="T1", code="BUG1", full_name="Bug Check", department="")
    a = _emp("0002", "Ali")
    d1, d2 = date(2026, 10, 22), date(2026, 10, 23)
    kinds = [
        (_row(d1, "No Shift"), idle, None, "no_shift"),
        (_row(d2, "No Shift"), idle, None, "no_shift"),
        (_row(d1, "Present", first_in=_at(8, 0, d1), last_out=_at(17, 0, d1)), a, SHIFT, "present"),
    ]
    cal = build_calendar("hcm-attendance", kinds, d1, d2, LATER)
    assert [r["code"] for r in cal["rows"]] == ["0002", "BUG1"]
