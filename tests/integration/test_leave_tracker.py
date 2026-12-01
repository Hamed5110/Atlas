"""Leave tracker: dashboard statuses and recording the actual return from leave."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from airfare_management.api.main import DEFAULT_COMPANY_ID, create_app
from airfare_management.config import Settings
from airfare_management.infrastructure.security import issue_access_token

TODAY = date.today()


def _day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def _client() -> tuple[TestClient, dict[str, str]]:
    settings = Settings(
        environment="test",
        database_url="sqlite+pysqlite:///:memory:",
        jwt_secret="a" * 32,
        jwt_issuer="airfare-tests",
        bootstrap_admin_password="StrongPassword!2026",
    )
    token = issue_access_token(uuid4(), {"admin", "hr", "manager", "finance"}, settings)
    return TestClient(create_app(settings)), {"Authorization": f"Bearer {token}"}


def _ticket(client: TestClient, headers: dict[str, str], code: str, start: int, end: int) -> str:
    employee = client.post(
        "/v1/employees",
        headers=headers,
        json={
            "code": code,
            "full_name": f"Employee {code}",
            "company_id": DEFAULT_COMPANY_ID,
            "join_date": "2020-01-01",
        },
    )
    assert employee.status_code == 201, employee.text
    ticket = client.post(
        "/v1/tickets",
        headers=headers,
        json={
            "employee_id": employee.json()["id"],
            "travel_date": _day(start),
            "origin_code": "BAH",
            "destination_code": "DXB",
            "ticket_cost": "100",
            "entitlement": "100",
            "company_paid": "100",
            "leave_start_date": _day(start),
            "leave_end_date": _day(end),
        },
    )
    assert ticket.status_code == 201, ticket.text
    body = ticket.json()
    ticket_id = body["id"]
    version = int(body["version"])
    # Leave tracker only includes Mark-paid tickets.
    for status in ("submitted", "approved", "paid"):
        changed = client.patch(
            f"/v1/tickets/{ticket_id}/status",
            headers={**headers, "If-Match": str(version)},
            json={"status": status},
        )
        assert changed.status_code == 200, changed.text
        version = int(changed.json()["version"])
    return ticket_id


def _by_ticket(client: TestClient, headers: dict[str, str]) -> dict[str, dict[str, object]]:
    tracker = client.get("/v1/leave/tracker", headers=headers)
    assert tracker.status_code == 200, tracker.text
    return {item["ticket_id"]: item for item in tracker.json()["items"]}


def test_tracker_statuses_and_recording_the_return() -> None:
    """Each leave gets a status; HR records, corrects and undoes the actual return."""
    client, headers = _client()
    overdue = _ticket(client, headers, "LV-01", -40, -20)
    on_leave = _ticket(client, headers, "LV-02", -10, 5)
    due_back = _ticket(client, headers, "LV-03", -12, -1)
    upcoming = _ticket(client, headers, "LV-04", 10, 20)
    long_open = _ticket(client, headers, "LV-05", -200, -150)
    _ticket(client, headers, "LV-06", -500, -450)

    items = _by_ticket(client, headers)
    assert len(items) == 5
    assert items[long_open]["status"] == "overdue"
    assert items[long_open]["days_late"] == 149
    assert items[overdue]["status"] == "overdue"
    assert items[overdue]["days_late"] == 19
    assert items[overdue]["employee_name"] == "Employee LV-01"
    assert items[on_leave]["status"] == "on_leave"
    assert items[due_back]["status"] == "due_back"
    assert items[upcoming]["status"] == "upcoming"
    assert next(iter(items.values()))["status"] == "overdue"

    future = client.put(
        f"/v1/leave/returns/{overdue}",
        headers=headers,
        json={"actual_return_date": _day(1)},
    )
    assert future.status_code == 422, future.text
    assert future.json()["code"] == "return_in_future"
    too_early = client.put(
        f"/v1/leave/returns/{overdue}",
        headers=headers,
        json={"actual_return_date": _day(-40)},
    )
    assert too_early.status_code == 422, too_early.text
    assert too_early.json()["code"] == "return_before_leave"

    recorded = client.put(
        f"/v1/leave/returns/{overdue}",
        headers=headers,
        json={"actual_return_date": _day(-15), "note": "Flight delayed"},
    )
    assert recorded.status_code == 200, recorded.text
    returned = _by_ticket(client, headers)[overdue]
    assert returned["status"] == "returned"
    assert returned["actual_return_date"] == _day(-15)
    assert returned["days_late"] == 4
    assert returned["return_note"] == "Flight delayed"
    employee_id = client.get(f"/v1/tickets/{overdue}", headers=headers).json()["employee_id"]
    preview = client.post(
        "/v1/allocations/preview",
        headers=headers,
        json={"employee_id": employee_id, "as_of_date": _day(0)},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["last_leave_returned_on"] == _day(-15)

    corrected = client.put(
        f"/v1/leave/returns/{overdue}",
        headers=headers,
        json={"actual_return_date": _day(-19)},
    )
    assert corrected.status_code == 200, corrected.text
    assert _by_ticket(client, headers)[overdue]["days_late"] == 0

    undone = client.delete(f"/v1/leave/returns/{overdue}", headers=headers)
    assert undone.status_code == 204, undone.text
    assert _by_ticket(client, headers)[overdue]["status"] == "overdue"


def test_employee_cancel_closes_open_leave_without_return() -> None:
    """Not returned → Employee cancel closes the case; undo reopens it."""
    client, headers = _client()
    overdue = _ticket(client, headers, "LV-20", -40, -20)
    assert _by_ticket(client, headers)[overdue]["status"] == "overdue"

    bare = client.put(
        f"/v1/leave/returns/{overdue}",
        headers=headers,
        json={"actual_return_date": _day(0), "outcome": "cancelled", "note": "ab"},
    )
    assert bare.status_code == 422, bare.text
    assert bare.json()["code"] == "cancel_reason_required"

    cancelled = client.put(
        f"/v1/leave/returns/{overdue}",
        headers=headers,
        json={
            "actual_return_date": _day(0),
            "outcome": "cancelled",
            "note": "Employee cancelled trip — will not return",
        },
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["outcome"] == "cancelled"
    row = _by_ticket(client, headers)[overdue]
    assert row["status"] == "cancelled"
    assert row["outcome"] == "cancelled"
    assert row["actual_return_date"] == _day(0)
    assert "cancelled trip" in row["return_note"].lower()

    undone = client.delete(f"/v1/leave/returns/{overdue}", headers=headers)
    assert undone.status_code == 204, undone.text
    assert _by_ticket(client, headers)[overdue]["status"] == "overdue"


def test_open_leave_stays_until_return_is_recorded() -> None:
    """An old unreturned leave stays listed; once returned it follows the period window."""
    client, headers = _client()
    old = _ticket(client, headers, "LV-11", -200, -150)
    assert _by_ticket(client, headers)[old]["status"] == "overdue"

    recorded = client.put(
        f"/v1/leave/returns/{old}", headers=headers, json={"actual_return_date": _day(-149)}
    )
    assert recorded.status_code == 200, recorded.text
    assert old not in _by_ticket(client, headers)

    wide = client.get("/v1/leave/tracker?past_days=365&ahead_days=365", headers=headers)
    assert wide.status_code == 200, wide.text
    returned = {item["ticket_id"]: item for item in wide.json()["items"]}[old]
    assert returned["status"] == "returned"
    assert returned["days_late"] == 0


def _one_way_ticket(
    client: TestClient,
    headers: dict[str, str],
    *,
    code: str,
    travel_offset: int,
    purpose: str,
    employee_id: str | None = None,
) -> tuple[str, str]:
    """Paid one-way ticket with Allocation purpose note; optional shared employee."""
    if employee_id is None:
        employee = client.post(
            "/v1/employees",
            headers=headers,
            json={
                "code": code,
                "full_name": f"Employee {code}",
                "company_id": DEFAULT_COMPANY_ID,
                "join_date": "2020-01-01",
            },
        )
        assert employee.status_code == 201, employee.text
        employee_id = employee.json()["id"]
    ticket = client.post(
        "/v1/tickets",
        headers=headers,
        json={
            "employee_id": employee_id,
            "travel_date": _day(travel_offset),
            "origin_code": "BAH",
            "destination_code": "DXB",
            "ticket_cost": "100",
            "entitlement": "100",
            "company_paid": "100",
            "notes": f"Trip type: One way\nOne-way purpose: {purpose}",
        },
    )
    assert ticket.status_code == 201, ticket.text
    body = ticket.json()
    ticket_id = body["id"]
    version = int(body["version"])
    for status in ("submitted", "approved", "paid"):
        changed = client.patch(
            f"/v1/tickets/{ticket_id}/status",
            headers={**headers, "If-Match": str(version)},
            json={"status": status},
        )
        assert changed.status_code == 200, changed.text
        version = int(changed.json()["version"])
    return ticket_id, employee_id


def test_return_booked_later_stays_on_leave_cancel_only() -> None:
    """Outbound return-booked-later: on leave, Employee cancel only (no Mark returned)."""
    client, headers = _client()
    outbound, _ = _one_way_ticket(
        client, headers, code="OW-01", travel_offset=-5, purpose="Return booked later"
    )
    row = _by_ticket(client, headers)[outbound]
    assert row["status"] == "on_leave"
    assert row["one_way_status"] == "Return booked later"
    assert row["can_mark_returned"] is False
    assert "Return booked later" in (row.get("leave_end_display") or "")

    blocked = client.put(
        f"/v1/leave/returns/{outbound}",
        headers=headers,
        json={"actual_return_date": _day(0), "outcome": "returned"},
    )
    assert blocked.status_code == 422, blocked.text
    assert blocked.json()["code"] == "return_back_required"

    cancelled = client.put(
        f"/v1/leave/returns/{outbound}",
        headers=headers,
        json={
            "actual_return_date": _day(0),
            "outcome": "cancelled",
            "note": "Trip cancelled — will book again later",
        },
    )
    assert cancelled.status_code == 200, cancelled.text
    assert _by_ticket(client, headers)[outbound]["status"] == "cancelled"


def test_return_back_supersedes_outbound_on_dashboard() -> None:
    """Return-back ticket hides prior return-booked-later from desk; mark-returned allowed."""
    client, headers = _client()
    outbound, employee_id = _one_way_ticket(
        client, headers, code="OW-10", travel_offset=-20, purpose="Return booked later"
    )
    assert outbound in _by_ticket(client, headers)
    assert _by_ticket(client, headers)[outbound]["can_mark_returned"] is False

    inbound, _ = _one_way_ticket(
        client,
        headers,
        code="OW-11",
        travel_offset=0,
        purpose="Return back ticket",
        employee_id=employee_id,
    )
    items = _by_ticket(client, headers)
    assert outbound not in items
    assert inbound in items
    assert items[inbound]["status"] == "on_leave"
    assert items[inbound]["one_way_status"] == "Return back ticket"
    assert items[inbound]["can_mark_returned"] is True

    marked = client.put(
        f"/v1/leave/returns/{inbound}",
        headers=headers,
        json={"actual_return_date": _day(0), "outcome": "returned", "note": "Back at work"},
    )
    assert marked.status_code == 200, marked.text
    assert _by_ticket(client, headers)[inbound]["status"] == "returned"
