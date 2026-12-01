"""API verification: a red fare check blocks issue until a reason is given, then is noted."""

from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient

from airfare_management.api.main import DEFAULT_COMPANY_ID, create_app
from airfare_management.config import Settings
from airfare_management.infrastructure.security import issue_access_token

AS_OF = "2026-03-01"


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


def test_red_fare_requires_reason_and_records_it() -> None:
    """Three paid BAH-DXB fares of 100 make 300 red: blocked, then issued with a reason."""
    client, headers = _client()
    employee = client.post(
        "/v1/employees",
        headers=headers,
        json={
            "code": "FARE-01",
            "full_name": "Fare Check",
            "company_id": DEFAULT_COMPANY_ID,
            "join_date": "2020-01-01",
            "custom_airfare_rate": "1000",
        },
    )
    assert employee.status_code == 201, employee.text
    trip = {
        "employee_id": employee.json()["id"],
        "as_of_date": AS_OF,
        "origin_code": "BAH",
        "destination_code": "DXB",
        "excess_option": "SELF_PAID",
        "manager_approval": "HR Head",
    }
    for day in ("2026-02-01", "2026-02-02", "2026-02-03"):
        issued = client.post(
            "/v1/allocations/issue",
            headers=headers,
            json={**trip, "as_of_date": day, "requested_ticket_amount": "100"},
        )
        assert issued.status_code == 201, issued.text
        assert issued.json()["fare_check"]["light"] in {"none", "green"}

    check = client.get(
        "/v1/fares/check",
        headers=headers,
        params={"origin": "DXB", "destination": "BAH", "amount": "300", "as_of": AS_OF},
    )
    assert check.status_code == 200, check.text
    assert check.json()["light"] == "red"
    assert check.json()["benchmark"] == "100.000"

    expensive = {**trip, "requested_ticket_amount": "300"}
    blocked = client.post("/v1/allocations/issue", headers=headers, json=expensive)
    assert blocked.status_code in {400, 409, 422}, blocked.text
    assert "fare_reason_required" in str(blocked.json())

    allowed = client.post(
        "/v1/allocations/issue",
        headers=headers,
        json={**expensive, "fare_reason": "Peak season, booked late"},
    )
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["fare_check"]["light"] == "red"
    ticket = client.get(f"/v1/tickets/{allowed.json()['ticket_id']}", headers=headers).json()
    assert "Fare check: RED" in ticket["notes"]
    assert "Fare reason: Peak season, booked late" in ticket["notes"]


def test_fare_check_requires_finance_role() -> None:
    """The fare check is not public."""
    client, _ = _client()
    response = client.get(
        "/v1/fares/check", params={"origin": "BAH", "destination": "DXB", "amount": "1"}
    )
    assert response.status_code == 401
