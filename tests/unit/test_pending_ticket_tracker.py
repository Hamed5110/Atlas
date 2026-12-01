"""Unit tests for New Ticket (Pending) dashboard tracker."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from airfare_management.application.pending_ticket_tracker import pending_ticket_tracker


def _ticket(**kwargs):
    today = date(2026, 11, 25)
    defaults = {
        "id": "t-1",
        "ticket_code": "TK-1",
        "status": "submitted",
        "travel_date": today + timedelta(days=7),
        "leave_start_date": today + timedelta(days=7),
        "leave_end_date": today + timedelta(days=20),
        "trip_type": "ROUND_TRIP",
        "notes": None,
        "deleted_at": None,
        "employee_id": "e-1",
        "version": 3,
        "created_at": None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _employee(**kwargs):
    defaults = {
        "id": "e-1",
        "code": "1001",
        "full_name": "Ada Lovelace",
        "department": "IT",
        "sub_section": "Dev",
        "deleted_at": None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def test_pending_tracker_counts_and_filters_upcoming():
    today = date(2026, 11, 25)
    ticket = _ticket()
    employee = _employee()
    session = MagicMock()
    session.execute.return_value.all.return_value = [(ticket, employee)]
    session.scalars.return_value = []

    result = pending_ticket_tracker(session, today, ahead_days=30)

    assert result["as_of"] == today.isoformat()
    assert result["counts"]["submitted"] == 1
    assert result["counts"]["approved"] == 0
    assert result["counts"]["rejected"] == 0
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["ticket_id"] == "t-1"
    assert item["application_status"] == "submitted"
    assert item["employee_name"] == "Ada Lovelace"
    assert item["trip_type"] == "Round trip"
    assert item["duration"] == 14
    assert item["version"] == 3


def test_pending_tracker_excludes_paid():
    today = date(2026, 11, 25)
    session = MagicMock()
    # Query already filters status — empty result when only paid exist.
    session.execute.return_value.all.return_value = []
    session.scalars.return_value = []

    result = pending_ticket_tracker(session, today, ahead_days=30)
    assert result["items"] == []
    assert result["counts"] == {"submitted": 0, "approved": 0, "rejected": 0}


def test_pending_tracker_includes_backdated_travel():
    """Old travel_date (application still pending) must appear — not only upcoming."""
    today = date(2026, 11, 25)
    ticket = _ticket(
        id="t-old",
        travel_date=today - timedelta(days=45),
        leave_start_date=today - timedelta(days=45),
        leave_end_date=today - timedelta(days=30),
        created_at="2026-10-01T10:00:00",
        status="submitted",
    )
    employee = _employee()
    session = MagicMock()
    session.execute.return_value.all.return_value = [(ticket, employee)]
    session.scalars.return_value = []

    result = pending_ticket_tracker(session, today, past_days=90, ahead_days=30)

    assert result["past_days"] == 90
    assert len(result["items"]) == 1
    assert result["items"][0]["ticket_id"] == "t-old"
    assert result["items"][0]["travel_date"] == (today - timedelta(days=45)).isoformat()
    assert result["items"][0]["waiting_days"] == 55


def test_pending_tracker_open_queue_oldest_first():
    today = date(2026, 11, 25)
    older = _ticket(
        id="t-old",
        created_at="2026-11-01T08:00:00",
        travel_date=today + timedelta(days=10),
        status="submitted",
    )
    newer = _ticket(
        id="t-new",
        ticket_code="TK-2",
        created_at="2026-11-20T08:00:00",
        travel_date=today + timedelta(days=5),
        status="submitted",
    )
    employee = _employee()
    session = MagicMock()
    session.execute.return_value.all.return_value = [(newer, employee), (older, employee)]
    session.scalars.return_value = []

    result = pending_ticket_tracker(session, today, past_days=30, ahead_days=30)
    assert [item["ticket_id"] for item in result["items"]] == ["t-old", "t-new"]
    assert result["items"][0]["waiting_days"] == 24
