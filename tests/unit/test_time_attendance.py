"""Unit tests for attendance pairing, overnight, half-day, and shift overlap."""

from __future__ import annotations

from datetime import date, datetime, time

from airfare_management.application.time_tracking_service import shifts_overlap
from airfare_management.domain.time_attendance import (
    PunchEvent,
    ShiftWindow,
    compute_day,
    normalize_direction,
    pair_punches,
)


def test_normalize_direction_variants() -> None:
    assert normalize_direction("in") == "IN"
    assert normalize_direction("CHECK-OUT") == "OUT"
    assert normalize_direction("1") == "OUT"


def test_pair_first_in_last_out() -> None:
    punches = [
        PunchEvent("OUT", datetime(2026, 9, 13, 7, 0)),
        PunchEvent("IN", datetime(2026, 9, 13, 8, 5)),
        PunchEvent("IN", datetime(2026, 9, 13, 8, 10)),
        PunchEvent("OUT", datetime(2026, 9, 13, 12, 0)),
        PunchEvent("OUT", datetime(2026, 9, 13, 17, 0)),
    ]
    first_in, last_out = pair_punches(punches)
    assert first_in == datetime(2026, 9, 13, 8, 5)
    assert last_out == datetime(2026, 9, 13, 17, 0)


def test_late_beyond_grace() -> None:
    shift = ShiftWindow(time(8, 0), time(17, 0), grace_minutes=10, half_day_minutes=240, is_overnight=False)
    result = compute_day(
        work_date=date(2026, 9, 13),
        punches=[
            PunchEvent("IN", datetime(2026, 9, 13, 8, 25)),
            PunchEvent("OUT", datetime(2026, 9, 13, 17, 0)),
        ],
        shift=shift,
        calendar_type=None,
    )
    assert result.status == "Late"
    assert result.late_minutes == 25  # counted from shift start


def test_within_grace_is_present() -> None:
    shift = ShiftWindow(time(8, 0), time(17, 0), grace_minutes=15, half_day_minutes=240, is_overnight=False)
    result = compute_day(
        work_date=date(2026, 9, 13),
        punches=[
            PunchEvent("IN", datetime(2026, 9, 13, 8, 10)),
            PunchEvent("OUT", datetime(2026, 9, 13, 17, 0)),
        ],
        shift=shift,
        calendar_type=None,
    )
    assert result.status == "Present"
    assert result.late_minutes == 0


def test_overnight_window() -> None:
    shift = ShiftWindow(time(22, 0), time(6, 0), grace_minutes=0, half_day_minutes=240, is_overnight=True)
    result = compute_day(
        work_date=date(2026, 9, 13),
        punches=[
            PunchEvent("IN", datetime(2026, 9, 13, 22, 5)),
            PunchEvent("OUT", datetime(2026, 9, 14, 6, 0)),
        ],
        shift=shift,
        calendar_type=None,
    )
    assert result.status == "Late"
    assert result.late_minutes == 5
    assert result.worked_minutes == 475


def test_missing_punch_and_absent_pending() -> None:
    shift = ShiftWindow(time(8, 0), time(17, 0), grace_minutes=0, half_day_minutes=240, is_overnight=False)
    # Historical / next-day recompute (evaluation_now=None) → Missing Punch.
    missing = compute_day(
        work_date=date(2026, 9, 13),
        punches=[PunchEvent("IN", datetime(2026, 9, 13, 8, 0))],
        shift=shift,
        calendar_type=None,
    )
    assert missing.status == "Missing Punch"
    # Same calendar day — day not finished → Present/Late, not Missing Punch.
    open_day = compute_day(
        work_date=date(2026, 9, 13),
        punches=[PunchEvent("IN", datetime(2026, 9, 13, 8, 0))],
        shift=shift,
        calendar_type=None,
        evaluation_now=datetime(2026, 9, 13, 14, 0),
    )
    assert open_day.status == "Present"
    # No punches same day → Absent (after late window), never Missing Punch.
    no_punch = compute_day(
        work_date=date(2026, 9, 13),
        punches=[],
        shift=shift,
        calendar_type=None,
        evaluation_now=datetime(2026, 9, 13, 14, 0),
    )
    assert no_punch.status == "Absent"
    absent = compute_day(
        work_date=date(2026, 9, 13),
        punches=[],
        shift=shift,
        calendar_type=None,
        absent_pending=True,
    )
    assert absent.status == "Absent (Pending)"


def test_sap_te20_absent_only_after_late_window() -> None:
    """Before shift start + grace → Absent (Pending); after → Absent (SAP TE20)."""
    shift = ShiftWindow(time(8, 0), time(17, 0), grace_minutes=15, half_day_minutes=240, is_overnight=False)
    waiting = compute_day(
        work_date=date(2026, 9, 13),
        punches=[],
        shift=shift,
        calendar_type=None,
        evaluation_now=datetime(2026, 9, 13, 8, 10),
    )
    assert waiting.status == "Absent (Pending)"
    finalized = compute_day(
        work_date=date(2026, 9, 13),
        punches=[],
        shift=shift,
        calendar_type=None,
        evaluation_now=datetime(2026, 9, 13, 8, 16),
    )
    assert finalized.status == "Absent"


def test_on_leave_beats_unauthorized_absent() -> None:
    """SAP Time Off collision: planned leave wins over no-punch Absent."""
    shift = ShiftWindow(time(8, 0), time(17, 0), grace_minutes=15, half_day_minutes=240, is_overnight=False)
    result = compute_day(
        work_date=date(2026, 9, 13),
        punches=[],
        shift=shift,
        calendar_type=None,
        evaluation_now=datetime(2026, 9, 13, 12, 0),
        on_leave=True,
    )
    assert result.status == "On Leave"


def test_early_out_grace_dptol() -> None:
    """Within end grace → 0 early minutes; beyond grace → counted (SAP DPTOL)."""
    shift = ShiftWindow(time(8, 0), time(17, 0), grace_minutes=15, half_day_minutes=240, is_overnight=False)
    within = compute_day(
        work_date=date(2026, 9, 13),
        punches=[
            PunchEvent("IN", datetime(2026, 9, 13, 8, 0)),
            PunchEvent("OUT", datetime(2026, 9, 13, 16, 50)),
        ],
        shift=shift,
        calendar_type=None,
        early_out_grace_minutes=15,
    )
    assert within.early_out_minutes == 0
    beyond = compute_day(
        work_date=date(2026, 9, 13),
        punches=[
            PunchEvent("IN", datetime(2026, 9, 13, 8, 0)),
            PunchEvent("OUT", datetime(2026, 9, 13, 16, 30)),
        ],
        shift=shift,
        calendar_type=None,
        early_out_grace_minutes=15,
    )
    assert beyond.early_out_minutes == 30


def test_half_day_and_holiday() -> None:
    shift = ShiftWindow(
        time(8, 0), time(17, 0), grace_minutes=0, half_day_minutes=180, is_overnight=False, full_day_minutes=360
    )
    half = compute_day(
        work_date=date(2026, 9, 13),
        punches=[
            PunchEvent("IN", datetime(2026, 9, 13, 8, 0)),
            PunchEvent("OUT", datetime(2026, 9, 13, 12, 0)),
        ],
        shift=shift,
        calendar_type=None,
    )
    assert half.status == "Half Day"
    short = compute_day(
        work_date=date(2026, 9, 13),
        punches=[
            PunchEvent("IN", datetime(2026, 9, 13, 8, 0)),
            PunchEvent("OUT", datetime(2026, 9, 13, 10, 0)),
        ],
        shift=shift,
        calendar_type=None,
    )
    assert short.status == "Absent"
    holiday = compute_day(
        work_date=date(2026, 9, 13),
        punches=[],
        shift=shift,
        calendar_type="holiday",
    )
    assert holiday.status == "Holiday"


def test_shift_overlap_overnight() -> None:
    assert shifts_overlap("08:00", "17:00", False, "16:00", "20:00", False) is True
    assert shifts_overlap("08:00", "12:00", False, "13:00", "17:00", False) is False
    assert shifts_overlap("22:00", "06:00", True, "05:00", "09:00", False) is True
