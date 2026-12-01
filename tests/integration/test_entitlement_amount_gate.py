"""API verification: ENTITLEMENT_AMOUNT is blocked when the entitlement is zero.

Runs against an in-memory database, so the gate is checked on every run instead of
depending on one live employee's balance.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from airfare_management.api.main import DEFAULT_COMPANY_ID, create_app
from airfare_management.config import Settings
from airfare_management.domain.models import ValidationError
from airfare_management.domain.services import ExcessSettlementOption, settle_excess_ticket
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


def test_domain_rejects_entitlement_amount_at_zero() -> None:
    with pytest.raises(ValidationError, match="positive entitlement"):
        settle_excess_ticket(
            Decimal("200"),
            Decimal("0"),
            ExcessSettlementOption.ENTITLEMENT_AMOUNT,
        )


def test_api_rejects_entitlement_amount_when_entitlement_is_zero() -> None:
    """A second same-day ticket finds the balance drawn, so ENTITLEMENT_AMOUNT must fail."""
    client, headers = _client()
    employee = client.post(
        "/v1/employees",
        headers=headers,
        json={
            "code": "GATE-01",
            "full_name": "Zero Entitlement",
            "company_id": DEFAULT_COMPANY_ID,
            "join_date": "2025-01-01",
            "custom_airfare_rate": "150",
            "max_entitlement_cap_rate": "150",
        },
    )
    assert employee.status_code == 201, employee.text
    quote = {
        "employee_id": employee.json()["id"],
        "as_of_date": AS_OF,
        "requested_ticket_amount": "200",
    }
    trip = {**quote, "origin_code": "BOM", "destination_code": "BLR"}

    first = client.post(
        "/v1/allocations/issue",
        headers=headers,
        json={**trip, "excess_option": "SELF_PAID"},
    )
    assert first.status_code == 201, first.text
    assert Decimal(str(first.json()["final_entitlement_amount"])) > 0

    preview = client.post(
        "/v1/allocations/preview",
        headers=headers,
        json={**quote, "excess_option": "ENTITLEMENT_AMOUNT"},
    )
    assert preview.status_code == 200, preview.text
    assert Decimal(str(preview.json()["final_entitlement_amount"])) == 0

    same_day = client.post(
        "/v1/allocations/issue",
        headers=headers,
        json={**trip, "excess_option": "ENTITLEMENT_AMOUNT", "notes": "entitlement-amount gate"},
    )
    assert same_day.status_code == 422, same_day.text
    assert same_day.json()["code"] == "duplicate_travel_date"

    newcomer = client.post(
        "/v1/employees",
        headers=headers,
        json={
            "code": "GATE-02",
            "full_name": "Joins Tomorrow",
            "company_id": DEFAULT_COMPANY_ID,
            "join_date": "2026-03-02",
            "custom_airfare_rate": "150",
        },
    )
    assert newcomer.status_code == 201, newcomer.text
    blocked = client.post(
        "/v1/allocations/issue",
        headers=headers,
        json={
            **trip,
            "employee_id": newcomer.json()["id"],
            "excess_option": "ENTITLEMENT_AMOUNT",
            "notes": "entitlement-amount gate",
        },
    )
    assert blocked.status_code in {400, 409, 422}, blocked.text
    assert "entitlement" in str(blocked.json()).lower()
    assert len(client.get("/v1/tickets", headers=headers).json()) == 1


def test_same_date_ticket_blocked_on_create_edit_and_reopen() -> None:
    """Manual create, date edits and rejected->draft reopen all refuse a second live ticket."""
    client, headers = _client()
    employee = client.post(
        "/v1/employees",
        headers=headers,
        json={
            "code": "DUP-01",
            "full_name": "Same Day",
            "company_id": DEFAULT_COMPANY_ID,
            "join_date": "2020-01-01",
        },
    ).json()
    base = {
        "employee_id": employee["id"],
        "origin_code": "BAH",
        "destination_code": "DXB",
        "ticket_cost": "100",
        "entitlement": "100",
        "company_paid": "100",
    }
    first = client.post("/v1/tickets", headers=headers, json={**base, "travel_date": AS_OF})
    assert first.status_code == 201, first.text
    clash = client.post("/v1/tickets", headers=headers, json={**base, "travel_date": AS_OF})
    assert clash.status_code == 422, clash.text
    assert clash.json()["code"] == "duplicate_travel_date"

    second = client.post(
        "/v1/tickets", headers=headers, json={**base, "travel_date": "2026-03-02"}
    ).json()
    edit = {k: v for k, v in base.items() if k != "employee_id"} | {
        "excess_handling": "SELF_PAID",
        "travel_date": AS_OF,
    }
    moved = client.put(
        f"/v1/tickets/{second['id']}",
        headers={**headers, "If-Match": str(second["version"])},
        json=edit,
    )
    assert moved.status_code == 422, moved.text
    assert moved.json()["code"] == "duplicate_travel_date"

    version = first.json()["version"]
    for status in ("submitted", "rejected"):
        body: dict[str, str] = {"status": status}
        if status == "rejected":
            body["reason"] = "Clear slot for replacement ticket"
        changed = client.patch(
            f"/v1/tickets/{first.json()['id']}/status",
            headers={**headers, "If-Match": str(version)},
            json=body,
        )
        assert changed.status_code == 200, changed.text
        version = changed.json()["version"]
    removed = client.delete(
        f"/v1/tickets/{second['id']}",
        headers={**headers, "If-Match": str(second["version"])},
    )
    assert removed.status_code == 204, removed.text
    replacement = client.post("/v1/tickets", headers=headers, json={**base, "travel_date": AS_OF})
    assert replacement.status_code == 201, replacement.text
    reopen = client.patch(
        f"/v1/tickets/{first.json()['id']}/status",
        headers={**headers, "If-Match": str(version)},
        json={"status": "draft"},
    )
    assert reopen.status_code == 422, reopen.text
    assert reopen.json()["code"] == "duplicate_travel_date"


def test_ticket_dates_stay_in_order_until_the_later_ticket_is_deleted() -> None:
    """No new ticket on or before the latest one; edits cannot jump over another ticket."""
    client, headers = _client()
    employee = client.post(
        "/v1/employees",
        headers=headers,
        json={
            "code": "ORD-01",
            "full_name": "Date Order",
            "company_id": DEFAULT_COMPANY_ID,
            "join_date": "2020-01-01",
        },
    ).json()
    base = {
        "employee_id": employee["id"],
        "origin_code": "BAH",
        "destination_code": "DXB",
        "ticket_cost": "100",
        "entitlement": "100",
        "company_paid": "100",
    }
    january = client.post(
        "/v1/tickets", headers=headers, json={**base, "travel_date": "2026-01-10"}
    ).json()
    june = client.post(
        "/v1/tickets", headers=headers, json={**base, "travel_date": "2026-06-10"}
    ).json()

    for earlier in ("2026-03-01", "2025-12-01"):
        blocked = client.post(
            "/v1/tickets", headers=headers, json={**base, "travel_date": earlier}
        )
        assert blocked.status_code == 422, blocked.text
        assert blocked.json()["code"] == "ticket_date_before_latest"
    issued = client.post(
        "/v1/allocations/issue",
        headers=headers,
        json={
            "employee_id": employee["id"],
            "as_of_date": "2026-03-01",
            "requested_ticket_amount": "50",
            "excess_option": "SELF_PAID",
            "origin_code": "BAH",
            "destination_code": "DXB",
            "manager_approval": "HR Manager",
        },
    )
    assert issued.status_code == 422, issued.text
    assert issued.json()["code"] == "ticket_date_before_latest"

    edit = {k: v for k, v in base.items() if k != "employee_id"} | {
        "excess_handling": "SELF_PAID"
    }
    jumped = client.put(
        f"/v1/tickets/{january['id']}",
        headers={**headers, "If-Match": str(january["version"])},
        json={**edit, "travel_date": "2026-07-01"},
    )
    assert jumped.status_code == 422, jumped.text
    assert jumped.json()["code"] == "ticket_date_crosses_ticket"
    shifted = client.put(
        f"/v1/tickets/{january['id']}",
        headers={**headers, "If-Match": str(january["version"])},
        json={**edit, "travel_date": "2026-02-01"},
    )
    assert shifted.status_code == 200, shifted.text

    removed = client.delete(
        f"/v1/tickets/{june['id']}",
        headers={**headers, "If-Match": str(june["version"])},
    )
    assert removed.status_code == 204, removed.text
    allowed = client.post(
        "/v1/tickets", headers=headers, json={**base, "travel_date": "2026-03-01"}
    )
    assert allowed.status_code == 201, allowed.text
