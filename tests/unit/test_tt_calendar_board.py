"""Company calendar month board — shift weekly offs painted like Centra HCM."""

from __future__ import annotations

from airfare_management.application.tt_calendar_board import calendar_name_for


def test_calendar_name_matches_focus_style() -> None:
    assert calendar_name_for(frozenset({4})) == "Only Friday Off"
    assert calendar_name_for(frozenset({4, 5})) == "Friday/Saturday off"
    assert calendar_name_for(frozenset()) == "Working calendar"
