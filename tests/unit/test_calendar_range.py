"""Holiday Start→End expands to one exception per day (HCM Events End By)."""

from __future__ import annotations

from datetime import date, timedelta

from airfare_management.api.routers.time_tracking import CalendarIn


def test_calendar_in_accepts_date_to() -> None:
    payload = CalendarIn(
        company_id="00000000-0000-0000-0000-000000000001",
        exception_date=date(2026, 12, 16),
        date_to=date(2026, 12, 18),
        exception_type="holiday",
        label="National Day",
    )
    assert payload.date_to == date(2026, 12, 18)
    assert (payload.date_to - payload.exception_date).days + 1 == 3


def test_single_day_when_end_omitted() -> None:
    payload = CalendarIn(
        company_id="00000000-0000-0000-0000-000000000001",
        exception_date=date(2026, 1, 1),
        exception_type="holiday",
        label="New Year",
    )
    end = payload.date_to or payload.exception_date
    assert end == payload.exception_date
    assert timedelta(days=0) == end - payload.exception_date
