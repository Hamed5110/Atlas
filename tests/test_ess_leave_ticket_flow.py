"""ESS leave + return ticket requests linked to Airfare Allocation."""

from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import airfare_management.api.main as main_module
from airfare_management.api.main import DEFAULT_COMPANY_ID, create_app
from airfare_management.config import Settings
from airfare_management.infrastructure.security import issue_access_token


@pytest.fixture(autouse=True)
def sent(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Capture WhatsApp fan-out instead of calling Evolution."""
    outbox: list[dict[str, Any]] = []

    def fake_fanout(**kwargs: Any) -> dict[str, Any]:
        outbox.append(kwargs)
        return {"sent": True, "recipients": list(kwargs["recipients"])}

    monkeypatch.setattr(main_module, "_fanout_whatsapp_pdf", fake_fanout)
    return outbox


def _client() -> tuple[TestClient, dict[str, str]]:
    settings = Settings(
        environment="test",
        database_url="sqlite+pysqlite:///:memory:",
        jwt_secret="s" * 32,
        jwt_issuer="airfare-tests",
        bootstrap_admin_password="StrongPassword!2026",
    )
    app = create_app(settings)
    token = issue_access_token(uuid4(), {"admin", "hr", "manager", "finance"}, settings)
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def _employee(client: TestClient, headers: dict[str, str], code: str, **extra: object) -> str:
    response = client.post(
        "/v1/employees",
        headers=headers,
        json={
            "code": code,
            "full_name": f"Leave Traveller {code}",
            "company_id": DEFAULT_COMPANY_ID,
            "join_date": "2024-01-01",
            "pay_group": "OPS",
            "custom_airfare_rate": "365",
            **extra,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _request(client: TestClient, headers: dict[str, str], employee_id: str, **extra: object):
    payload = {
        "employee_id": employee_id,
        "request_type": "ticket",
        "travel_date": "2026-07-01",
        "origin_code": "bah",
        "destination_code": "khi",
        "leave_start_date": "2026-07-01",
        "leave_end_date": "2026-07-30",
        "trip_type": "round_trip",
        "return_date": "2026-07-30",
        **extra,
    }
    return client.post("/v1/ess/requests", headers=headers, json=payload)


def _status(client: TestClient, headers: dict[str, str], item: dict, status: str, **extra: object):
    return client.patch(
        f"/v1/ess/requests/{item['id']}/status",
        headers={**headers, "If-Match": str(item["version"])},
        json={"status": status, **extra},
    )


def _issue(client: TestClient, headers: dict[str, str], employee_id: str, ess_id: str | None):
    body = {
        "employee_id": employee_id,
        "as_of_date": "2026-06-30",
        "requested_ticket_amount": "50",
        "excess_option": "COMPANY_PAID",
        "origin_code": "BAH",
        "destination_code": "KHI",
        "trip_type": "ROUND_TRIP",
        "leave_start_date": "2026-07-01",
        "leave_end_date": "2026-07-30",
    }
    if ess_id is not None:
        body["ess_request_id"] = ess_id
    return client.post("/v1/allocations/issue", headers=headers, json=body)


def test_ess_request_captures_leave_days_return_trip_and_employee() -> None:
    client, headers = _client()
    employee_id = _employee(client, headers, "ESS-L1")
    created = _request(client, headers, employee_id)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["trip_type"] == "ROUND_TRIP"
    assert body["leave_days"] == 30
    assert body["return_date"] == "2026-07-30"
    assert body["origin_code"] == "BAH"
    assert body["employee_name"] == "Leave Traveller ESS-L1"
    assert body["employee_code"] == "ESS-L1"
    assert body["ticket_id"] is None

    one_way = _request(
        client,
        headers,
        employee_id,
        trip_type="ONE_WAY",
        travel_date="2026-09-01",
        leave_start_date="2026-09-01",
        leave_end_date="2026-09-10",
    )
    assert one_way.status_code == 201
    assert one_way.json()["return_date"] is None

    listed = client.get("/v1/ess/requests", headers=headers).json()
    assert {row["employee_name"] for row in listed} == {"Leave Traveller ESS-L1"}
    detail = client.get(f"/v1/ess/requests/{body['id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["leave_days"] == 30


def test_ess_request_rejects_inconsistent_dates() -> None:
    client, headers = _client()
    employee_id = _employee(client, headers, "ESS-L2")
    assert _request(client, headers, employee_id, leave_end_date="2026-06-01").status_code == 422
    assert _request(client, headers, employee_id, leave_end_date=None).status_code == 422
    assert _request(client, headers, employee_id, return_date="2026-06-01").status_code == 422
    legacy = _request(
        client,
        headers,
        employee_id,
        leave_start_date=None,
        leave_end_date=None,
        return_date=None,
        trip_type=None,
    )
    assert legacy.status_code == 201
    assert legacy.json()["leave_days"] is None
    assert legacy.json()["trip_type"] == "ROUND_TRIP"


def test_ess_approved_request_links_to_allocation_and_follows_ticket() -> None:
    client, headers = _client()
    employee_id = _employee(client, headers, "ESS-L3")
    item = _request(client, headers, employee_id).json()

    premature = _issue(client, headers, employee_id, item["id"])
    assert premature.status_code in {409, 422}, premature.text

    item = _status(client, headers, item, "approved").json()
    assert item["status"] == "approved"
    blocked_paid = _status(client, headers, item, "paid")
    assert blocked_paid.status_code in {409, 422}
    assert "Allocate" in blocked_paid.text

    other = _employee(client, headers, "ESS-L4")
    mismatch = _issue(client, headers, other, item["id"])
    assert mismatch.status_code in {409, 422}

    issued = _issue(client, headers, employee_id, item["id"])
    assert issued.status_code == 201, issued.text
    ticket = issued.json()
    linked = client.get(f"/v1/ess/requests/{item['id']}", headers=headers).json()
    assert linked["status"] == "allocated"
    assert linked["ticket_id"] == ticket["ticket_id"]
    # Issue lands in Waiting for approval (submitted), not Waiting for payment.
    assert linked["ticket_status"] == "submitted"
    assert ticket.get("status") == "submitted"
    assert linked["ticket_code"]

    again = _issue(client, headers, employee_id, item["id"])
    assert again.status_code in {409, 422}
    delete_blocked = client.delete(
        f"/v1/ess/requests/{item['id']}",
        headers={**headers, "If-Match": str(linked["version"])},
    )
    assert delete_blocked.status_code in {409, 422}

    approved = client.patch(
        f"/v1/tickets/{ticket['ticket_id']}/status",
        headers={**headers, "If-Match": str(ticket["version"])},
        json={"status": "approved"},
    )
    assert approved.status_code == 200, approved.text
    paid = client.patch(
        f"/v1/tickets/{ticket['ticket_id']}/status",
        headers={**headers, "If-Match": str(approved.json()["version"])},
        json={"status": "paid"},
    )
    assert paid.status_code == 200, paid.text
    synced = client.get(f"/v1/ess/requests/{item['id']}", headers=headers).json()
    assert synced["status"] == "paid"
    assert synced["ticket_status"] == "paid"


def test_ess_deleting_ticket_returns_request_to_approved() -> None:
    client, headers = _client()
    employee_id = _employee(client, headers, "ESS-L5")
    item = _request(client, headers, employee_id).json()
    item = _status(client, headers, item, "approved").json()
    ticket = _issue(client, headers, employee_id, item["id"]).json()
    linked = client.get(f"/v1/ess/requests/{item['id']}", headers=headers).json()

    # The ESS card deep-links to the ticket; Allocation loads it by id, beyond the first register page.
    opened = client.get(f"/v1/tickets/{linked['ticket_id']}", headers=headers)
    assert opened.status_code == 200, opened.text
    assert opened.json()["id"] == ticket["ticket_id"]
    assert opened.json()["employee_id"] == employee_id
    assert {"version", "status", "ticket_cost", "loan_id"} <= set(opened.json())

    deleted = client.delete(
        f"/v1/tickets/{ticket['ticket_id']}",
        headers={**headers, "If-Match": str(opened.json()["version"])},
    )
    assert deleted.status_code == 204, deleted.text
    released = client.get(f"/v1/ess/requests/{item['id']}", headers=headers).json()
    assert released["status"] == "approved"
    assert released["ticket_id"] is None
    assert client.get(f"/v1/tickets/{ticket['ticket_id']}", headers=headers).status_code == 404
    assert client.get(f"/v1/tickets/{ticket['ticket_id']}").status_code in {401, 403}


def test_ess_loan_request_can_still_be_marked_paid() -> None:
    client, headers = _client()
    employee_id = _employee(client, headers, "ESS-L6")
    item = _request(client, headers, employee_id, request_type="loan").json()
    item = _status(client, headers, item, "approved").json()
    paid = _status(client, headers, item, "paid")
    assert paid.status_code == 200, paid.text
    assert paid.json()["status"] == "paid"


def test_ess_whatsapp_follows_every_step(sent: list[dict[str, Any]]) -> None:
    client, headers = _client()
    _employee(client, headers, "ESS-MGR", whatsapp_mobile="+973 3600 0001")
    employee_id = _employee(
        client,
        headers,
        "ESS-W1",
        whatsapp_mobile="97336000002",
        reporting_officer_id="ESS-MGR",
    )
    created = _request(client, headers, employee_id, notes="Family visit")
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["employee_whatsapp_on_file"] is True
    assert item["whatsapp"]["audience"] == "approver"
    assert sent[-1]["recipients"] == ["97336000001"]
    text = sent[-1]["text"]
    # Short utility copy: who, what happened, leave window, route — no essays.
    assert "awaiting approval" in text
    assert "ESS-W1" in text
    assert "Leave 01-07-2026→30-07-2026 (30d)" in text
    assert "BAH→KHI" in text
    assert len(text) < 200

    approved = _status(client, headers, item, "approved").json()
    assert approved["whatsapp"]["audience"] == "employee"
    assert sent[-1]["recipients"] == ["97336000002"]
    assert "approved for ESS-W1" in sent[-1]["text"]

    ticket = _issue(client, headers, employee_id, item["id"])
    assert ticket.status_code == 201, ticket.text
    assert ticket.json()["ess_whatsapp"] is None  # allocation saved without WhatsApp

    # Ticket workflow is Waiting for approval → approve → Waiting for payment → paid.
    approved_ticket = client.patch(
        f"/v1/tickets/{ticket.json()['ticket_id']}/status",
        headers={**headers, "If-Match": str(ticket.json()["version"])},
        json={"status": "approved"},
    )
    assert approved_ticket.status_code == 200, approved_ticket.text
    before = len(sent)
    paid = client.patch(
        f"/v1/tickets/{ticket.json()['ticket_id']}/status",
        headers={**headers, "If-Match": str(approved_ticket.json()["version"])},
        json={"status": "paid"},
    )
    assert paid.status_code == 200, paid.text
    assert len(sent) == before + 1
    assert "paid. ESS closed." in sent[-1]["text"]
    assert sent[-1]["recipients"] == ["97336000002"]

    resend = client.post(f"/v1/ess/requests/{item['id']}/whatsapp-notify", headers=headers)
    assert resend.status_code == 200
    assert resend.json()["audience"] == "employee"


def test_ess_allocation_with_whatsapp_tells_the_employee(sent: list[dict[str, Any]]) -> None:
    client, headers = _client()
    employee_id = _employee(client, headers, "ESS-W2", whatsapp_mobile="97336000003")
    item = _request(client, headers, employee_id, notify_whatsapp=False).json()
    assert "whatsapp" not in item
    item = _status(client, headers, item, "approved", notify_whatsapp=False).json()
    assert sent == []
    body = {
        "employee_id": employee_id,
        "as_of_date": "2026-06-30",
        "requested_ticket_amount": "50",
        "excess_option": "COMPANY_PAID",
        "origin_code": "BAH",
        "destination_code": "KHI",
        "trip_type": "ROUND_TRIP",
        "leave_start_date": "2026-07-01",
        "leave_end_date": "2026-07-30",
        "ess_request_id": item["id"],
        "notify_whatsapp": True,
        "manager_whatsapp": "97336000009",
    }
    issued = client.post("/v1/allocations/issue", headers=headers, json=body)
    assert issued.status_code == 201, issued.text
    assert issued.json()["ess_whatsapp"]["audience"] == "employee"
    employee_texts = [m for m in sent if m["recipients"] == ["97336000003"]]
    assert employee_texts and "issued for ESS-W2" in employee_texts[-1]["text"]
    assert "Ticket T" in employee_texts[-1]["text"]


def test_ess_rejection_needs_reason_and_is_recorded(sent: list[dict[str, Any]]) -> None:
    client, headers = _client()
    employee_id = _employee(client, headers, "ESS-W3", whatsapp_mobile="97336000004")
    item = _request(client, headers, employee_id).json()
    assert item["whatsapp"]["skipped"] == "no_number"  # no manager or HR number on file
    assert _status(client, headers, item, "rejected").status_code == 422
    rejected = _status(client, headers, item, "rejected", reason="Peak season, move to August")
    assert rejected.status_code == 200, rejected.text
    body = rejected.json()
    assert body["status"] == "rejected"
    assert "Rejected by" in body["notes"]
    assert "Peak season, move to August" in body["notes"]
    assert "Reason: Peak season, move to August" in sent[-1]["text"]


def test_ess_blocks_overlapping_leave_for_same_employee() -> None:
    client, headers = _client()
    employee_id = _employee(client, headers, "ESS-W4")
    first = _request(client, headers, employee_id)
    assert first.status_code == 201
    clash = _request(
        client, headers, employee_id, leave_start_date="2026-07-20", leave_end_date="2026-08-05",
        travel_date="2026-07-20", return_date="2026-08-05",
    )
    assert clash.status_code in {409, 422}
    assert "already has a leave request" in clash.text
    _status(client, headers, first.json(), "rejected", reason="Dates changed")
    retry = _request(
        client, headers, employee_id, leave_start_date="2026-07-20", leave_end_date="2026-08-05",
        travel_date="2026-07-20", return_date="2026-08-05",
    )
    assert retry.status_code == 201, retry.text


def _put(client: TestClient, headers: dict[str, str], item: dict, employee_id: str, **changes: object):
    body = {
        "employee_id": employee_id,
        "request_type": item["request_type"],
        "trip_type": item["trip_type"],
        "travel_date": item["travel_date"],
        "return_date": item["return_date"],
        "leave_start_date": item["leave_start_date"],
        "leave_end_date": item["leave_end_date"],
        "origin_code": item["origin_code"],
        "destination_code": item["destination_code"],
        "notes": "",
        **changes,
    }
    return client.put(
        f"/v1/ess/requests/{item['id']}",
        headers={**headers, "If-Match": str(item["version"])},
        json=body,
    )


def _delete(client: TestClient, headers: dict[str, str], item: dict, reason: str = ""):
    url = f"/v1/ess/requests/{item['id']}" + (f"?reason={reason}" if reason else "")
    return client.delete(url, headers={**headers, "If-Match": str(item["version"])})


def test_ess_edit_pending_request_in_place(sent: list[dict[str, Any]]) -> None:
    client, headers = _client()
    _employee(client, headers, "ESS-E0", whatsapp_mobile="97336000010")
    employee_id = _employee(client, headers, "ESS-E1", reporting_officer_id="ESS-E0")
    item = _request(client, headers, employee_id).json()
    edited = _put(
        client, headers, item, employee_id,
        leave_end_date="2026-07-14", return_date="2026-07-14", destination_code="dxb",
        notify_whatsapp=True,  # explicit "Save & WhatsApp" opt-in
    )
    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert body["status"] == "submitted"
    assert body["leave_days"] == 14
    assert body["destination_code"] == "DXB"
    assert body["version"] == item["version"] + 1
    assert body["reapproval_required"] is False
    assert "Edited by" in body["notes"]
    assert "changed, awaiting approval" in sent[-1]["text"]
    assert sent[-1]["recipients"] == ["97336000010"]
    stale = _put(client, headers, item, employee_id, notes="old version")
    assert stale.status_code in {409, 412, 422}
    other = _employee(client, headers, "ESS-E2")
    assert _put(client, headers, body, other).status_code in {400, 409, 422}


def test_ess_edit_after_approval_goes_back_for_approval() -> None:
    client, headers = _client()
    employee_id = _employee(client, headers, "ESS-E3")
    item = _request(client, headers, employee_id).json()
    item = _status(client, headers, item, "approved").json()
    edited = _put(client, headers, item, employee_id, leave_end_date="2026-08-05", return_date="2026-08-05")
    assert edited.status_code == 200, edited.text
    assert edited.json()["status"] == "submitted"
    assert edited.json()["reapproval_required"] is True
    assert "sent back for approval" in edited.json()["notes"]


def test_ess_edit_is_locked_after_ticket_payment_or_rejection() -> None:
    client, headers = _client()
    employee_id = _employee(client, headers, "ESS-E4")
    item = _request(client, headers, employee_id).json()
    item = _status(client, headers, item, "approved").json()
    _issue(client, headers, employee_id, item["id"])
    allocated = client.get(f"/v1/ess/requests/{item['id']}", headers=headers).json()
    locked = _put(client, headers, allocated, employee_id, destination_code="dxb")
    assert locked.status_code in {400, 409, 422}
    assert "Airfare Allocation" in locked.text
    noted = _put(client, headers, allocated, employee_id, notes="Window seat")
    assert noted.status_code == 200, noted.text
    assert noted.json()["status"] == "allocated"
    assert noted.json()["notes"].startswith("Window seat")
    assert _delete(client, headers, noted.json(), reason="x").status_code in {400, 409, 422}

    rejected = _request(
        client, headers, employee_id, leave_start_date="2026-10-01", leave_end_date="2026-10-05",
        travel_date="2026-10-01", return_date="2026-10-05",
    ).json()
    rejected = _status(client, headers, rejected, "rejected", reason="No cover").json()
    assert _put(client, headers, rejected, employee_id, notes="x").status_code == 200
    moved = _put(client, headers, rejected, employee_id, leave_end_date="2026-10-06")
    assert moved.status_code in {400, 409, 422}


def test_ess_edit_respects_overlap_but_not_with_itself() -> None:
    client, headers = _client()
    employee_id = _employee(client, headers, "ESS-E5")
    first = _request(client, headers, employee_id).json()
    second = _request(
        client, headers, employee_id, leave_start_date="2026-09-01", leave_end_date="2026-09-10",
        travel_date="2026-09-01", return_date="2026-09-10",
    ).json()
    assert _put(client, headers, first, employee_id, notes="same dates").status_code == 200
    clash = _put(
        client, headers, second, employee_id, leave_start_date="2026-07-25", travel_date="2026-07-25",
    )
    assert clash.status_code in {409, 422}
    assert "already has a leave request" in clash.text


def test_ess_delete_rules(sent: list[dict[str, Any]]) -> None:
    client, headers = _client()
    _employee(client, headers, "ESS-D0", whatsapp_mobile="97336000020")
    employee_id = _employee(client, headers, "ESS-D1", reporting_officer_id="ESS-D0")
    pending = _request(client, headers, employee_id).json()
    assert _delete(client, headers, pending).status_code == 204
    assert "withdrawn" in sent[-1]["text"]
    assert client.get(f"/v1/ess/requests/{pending['id']}", headers=headers).status_code == 404

    approved = _request(client, headers, employee_id).json()
    approved = _status(client, headers, approved, "approved").json()
    no_reason = _delete(client, headers, approved)
    assert no_reason.status_code in {400, 409, 422}
    assert "reason" in no_reason.text.lower()
    assert _delete(client, headers, approved, reason="Trip cancelled").status_code == 204
    assert "Reason: Trip cancelled" in sent[-1]["text"]

    loan = _request(client, headers, employee_id, request_type="loan",
                    leave_start_date=None, leave_end_date=None, return_date=None).json()
    loan = _status(client, headers, loan, "approved", notify_whatsapp=False).json()
    loan = _status(client, headers, loan, "paid", notify_whatsapp=False).json()
    hr_only = _delete(client, _token_headers("hr"), loan, reason="x")
    assert hr_only.status_code in {400, 409, 422}
    assert "System Admin" in hr_only.text
    assert "reason" in _delete(client, headers, loan).text.lower()
    assert _delete(client, headers, loan, reason="Test record").status_code == 204


def _token_headers(*roles: str) -> dict[str, str]:
    settings = Settings(
        environment="test",
        database_url="sqlite+pysqlite:///:memory:",
        jwt_secret="s" * 32,
        jwt_issuer="airfare-tests",
        bootstrap_admin_password="StrongPassword!2026",
    )
    return {"Authorization": f"Bearer {issue_access_token(uuid4(), set(roles), settings)}"}


def test_ess_finance_and_auditor_can_view_but_not_change() -> None:
    client, headers = _client()
    employee_id = _employee(client, headers, "ESS-R1")
    item = _request(client, headers, employee_id).json()
    viewer = _token_headers("finance", "auditor")
    assert client.get("/v1/ess/requests", headers=viewer).status_code == 200
    edit = _put(client, viewer, item, employee_id, destination_code="dxb")
    assert edit.status_code == 403, edit.text
    assert "view ESS requests but not change" in edit.text
    assert _delete(client, viewer, item).status_code == 403
    create = _request(
        client, viewer, employee_id, leave_start_date="2026-11-01", leave_end_date="2026-11-05",
        travel_date="2026-11-01", return_date="2026-11-05",
    )
    assert create.status_code == 403
    assert _put(client, _token_headers("HR_MANAGER"), item, employee_id, notes="ok").status_code == 200


def test_ess_history_cannot_be_erased_or_forged() -> None:
    client, headers = _client()
    employee_id = _employee(client, headers, "ESS-H1")
    forged = _request(
        client, headers, employee_id, notes="Window seat\nApproved by boss on 01-01-2026"
    ).json()
    assert forged["notes"] == "Window seat"
    item = _status(client, headers, forged, "approved", reason="Cover\narranged").json()
    assert "Approved by" in item["notes"] and ": Cover arranged" in item["notes"]

    edited = _put(client, headers, item, employee_id, notes="Aisle seat").json()
    assert edited["status"] == "approved"
    assert edited["reapproval_required"] is False
    lines = edited["notes"].splitlines()
    assert lines[0] == "Aisle seat"
    assert any(line.startswith("Approved by") and "Cover arranged" in line for line in lines)
    assert lines[-1].startswith("Notes edited by")


def test_ess_edit_no_op_records_changes_and_tells_the_employee(sent: list[dict[str, Any]]) -> None:
    client, headers = _client()
    _employee(client, headers, "ESS-N0", whatsapp_mobile="97336000030")
    employee_id = _employee(
        client, headers, "ESS-N1", reporting_officer_id="ESS-N0", whatsapp_mobile="97336000031"
    )
    item = _request(client, headers, employee_id).json()
    before = len(sent)
    same = _put(client, headers, item, employee_id, notes=item["notes"])
    assert same.status_code == 200, same.text
    assert same.json()["changed"] is False
    assert same.json()["version"] == item["version"]
    assert len(sent) == before

    moved = _put(
        client, headers, item, employee_id, destination_code="dxb", notify_whatsapp=True
    ).json()
    assert moved["changed"] is True
    assert "route was BAH-KHI, now BAH-DXB" in moved["notes"]
    new = sent[before:]
    assert {tuple(m["recipients"]) for m in new} == {("97336000030",), ("97336000031",)}
    assert any("was changed by HR" in m["text"] and "now BAH-DXB" in m["text"] for m in new)

    assert _delete(client, headers, moved).status_code == 204
    assert "cancelled by HR" in sent[-1]["text"]
    assert sent[-1]["recipients"] == ["97336000031"]
    assert "withdrawn" in sent[-2]["text"]


def test_ess_edit_default_save_does_not_notify(sent: list[dict[str, Any]]) -> None:
    """CR: default edit Save must not re-send WhatsApp — only explicit opt-in does."""
    client, headers = _client()
    _employee(client, headers, "ESS-Q0", whatsapp_mobile="97336000050")
    employee_id = _employee(client, headers, "ESS-Q1", reporting_officer_id="ESS-Q0")
    item = _request(client, headers, employee_id).json()
    before = len(sent)
    edited = _put(client, headers, item, employee_id, destination_code="dxb")
    assert edited.status_code == 200, edited.text
    assert edited.json()["changed"] is True
    assert "whatsapp" not in edited.json()
    assert len(sent) == before  # no blast on a plain Save


def test_ess_approver_comes_from_settings_when_configured(sent: list[dict[str, Any]]) -> None:
    """CR: reporting-to manager WhatsApp picks up from Settings, not the officer master."""
    client, headers = _client()
    _employee(client, headers, "ESS-S0", whatsapp_mobile="97336000040")  # officer master
    employee_id = _employee(client, headers, "ESS-S1", reporting_officer_id="ESS-S0")
    saved = client.put(
        "/v1/preferences",
        headers=headers,
        json={
            "scope_type": "global",
            "scope_id": "",
            "preference_key": "whatsapp_manager_recipients",
            "value": "97336000099",
            "is_locked": False,
        },
    )
    assert saved.status_code == 200, saved.text
    item = _request(client, headers, employee_id).json()
    assert item["whatsapp"]["audience"] == "approver"
    # Settings manager list wins over the reporting officer's employee-master number.
    assert sent[-1]["recipients"] == ["97336000099"]


def test_ess_concurrent_writer_loses_instead_of_overwriting() -> None:
    from datetime import date

    from sqlalchemy import create_engine, update
    from sqlalchemy.orm import Session

    from airfare_management.domain.models import DomainError
    from airfare_management.infrastructure.database import AuditRow
    from airfare_management.infrastructure.schema import EssRequestRow

    engine = create_engine("sqlite+pysqlite:///:memory:")
    AuditRow.__table__.create(engine)
    EssRequestRow.__table__.create(engine)
    with Session(engine) as session:
        item = EssRequestRow(
            employee_id=uuid4(), request_type="ticket", travel_date=date(2026, 7, 1),
            origin_code="BAH", destination_code="KHI", version=1,
        )
        session.add(item)
        session.commit()
        # Another writer (an edit, or the ticket being issued) commits first.
        session.execute(update(EssRequestRow.__table__).values(version=2, status="allocated"))
        with pytest.raises(DomainError) as lost:
            main_module._ess_claim_version(session, item, 1)
        assert lost.value.code == "stale_version"
        main_module._ess_claim_version(session, item, 2)
        assert item.version == 3
        assert session.scalar(EssRequestRow.__table__.select().with_only_columns(
            EssRequestRow.__table__.c.version
        )) == 3

