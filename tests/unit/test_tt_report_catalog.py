"""Unit + period algorithm tests for TT report catalog (no live DB)."""

from __future__ import annotations

from datetime import date

from airfare_management.application.tt_report_catalog import (
    DEPARTMENT_SUMMARY_COLUMNS,
    EMPLOYEE_SUMMARY_COLUMNS,
    PERIOD_CHOICES,
    TT_REPORT_KINDS,
    payroll_days,
    resolve_report_period,
    tt_report_title,
)


def test_period_today_yesterday() -> None:
    today = date(2026, 9, 16)  # Wednesday
    assert resolve_report_period("today", today=today) == (today, today, "today")
    assert resolve_report_period("yesterday", today=today) == (
        date(2026, 9, 15),
        date(2026, 9, 15),
        "yesterday",
    )


def test_period_this_week_monday_start() -> None:
    today = date(2026, 9, 16)  # Wed
    df, dt, key = resolve_report_period("this_week", today=today)
    assert key == "this_week"
    assert df == date(2026, 9, 14)  # Monday
    assert dt == today


def test_period_last_week() -> None:
    today = date(2026, 9, 16)
    df, dt, key = resolve_report_period("last_week", today=today)
    assert key == "last_week"
    assert df == date(2026, 9, 7)
    assert dt == date(2026, 9, 13)


def test_period_this_and_last_month() -> None:
    today = date(2026, 9, 16)
    df, dt, key = resolve_report_period("this_month", today=today)
    assert (df, dt, key) == (date(2026, 9, 1), today, "this_month")
    df2, dt2, key2 = resolve_report_period("last_month", today=today)
    assert (df2, dt2, key2) == (date(2026, 8, 1), date(2026, 8, 31), "last_month")


def test_period_custom_swaps_inverted_range() -> None:
    df, dt, key = resolve_report_period(
        "custom",
        today=date(2026, 9, 16),
        date_from=date(2026, 9, 20),
        date_to=date(2026, 9, 10),
    )
    assert key == "custom"
    assert df == date(2026, 9, 10)
    assert dt == date(2026, 9, 20)


def test_period_quarter_and_year_match_the_screen() -> None:
    """Same boundaries as atlas-next/lib/report-period.ts (calendar quarters, full year, year to date)."""
    today = date(2026, 11, 19)
    assert resolve_report_period("this_quarter", today=today) == (date(2026, 10, 1), today, "this_quarter")
    assert resolve_report_period("last_quarter", today=today) == (
        date(2026, 7, 1),
        date(2026, 9, 30),
        "last_quarter",
    )
    assert resolve_report_period("this_year", today=today) == (date(2026, 1, 1), date(2026, 12, 31), "this_year")
    assert resolve_report_period("ytd", today=today) == (date(2026, 1, 1), today, "ytd")
    assert resolve_report_period("year_to_date", today=today)[:2] == (date(2026, 1, 1), today)
    assert resolve_report_period("last_year", today=today) == (date(2025, 1, 1), date(2025, 12, 31), "last_year")
    # January: last quarter crosses into the previous year.
    january = date(2026, 2, 10)
    assert resolve_report_period("last_quarter", today=january) == (
        date(2025, 10, 1),
        date(2025, 12, 31),
        "last_quarter",
    )


def test_payroll_days_follow_the_zoho_summary() -> None:
    """Worked + weekly off + holiday are payable. Leave is shown, not assumed paid. A half day is 0.5."""
    pay = payroll_days(
        {"present": 8, "late": 1, "half_day": 1, "missing_punch": 1, "absent": 2,
         "weekly_off": 4, "holiday": 1, "leave": 3}
    )
    assert pay == {
        "worked": 10.5,
        "weekly_off": 4,
        "holiday": 1,
        "leave": 3,
        "paid_off": 5,
        "lop": 2,
        "payable": 15.5,
    }
    for name in ("Worked Days", "Paid Off", "LOP Days", "Payable Days", "Leave"):
        assert name in EMPLOYEE_SUMMARY_COLUMNS
    for name in ("Payable Days", "LOP Days", "Paid Off"):
        assert name in DEPARTMENT_SUMMARY_COLUMNS


def test_catalog_kinds_and_titles() -> None:
    assert "hcm-attendance" in TT_REPORT_KINDS
    assert "tt-latecomers" in TT_REPORT_KINDS
    assert "tt-employee-summary" in TT_REPORT_KINDS
    assert len(PERIOD_CHOICES) >= 7
    assert "Attendance %" in EMPLOYEE_SUMMARY_COLUMNS
    assert tt_report_title("tt-latecomers") == "Latecomers Report"
