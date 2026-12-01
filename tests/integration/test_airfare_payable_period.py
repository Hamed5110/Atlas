"""Airfare Allocation report is an as-of snapshot matching Calculate entitlement."""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from tests.helpers import advance_ticket, create_employee, create_ticket, ensure_company
from tests.integration.test_airfare_payable import _ensure_global_rate

pytestmark = pytest.mark.integration


def _row(body: dict, code: str) -> dict[str, object]:
    for row in body["rows"]:
        if row[0] == code:
            return dict(zip(body["columns"], row, strict=True))
    raise AssertionError(f"{code} missing from {body['report']}")


def _dec(value: object) -> Decimal:
    return Decimal(str(value))


def test_allocation_snapshot_columns_and_no_lapsed_plug(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    ensure_company(client, admin_headers)
    _ensure_global_rate(client, admin_headers)
    emp = create_employee(
        client, admin_headers, code="PAYPRD", full_name="Period Statement", department="Finance",
        join_date="2024-01-15",
    )
    inside = create_ticket(
        client, admin_headers, str(emp["id"]), travel_date="2026-03-10",
        ticket_cost="100", entitlement="40", company_paid="40",
    )
    advance_ticket(client, admin_headers, inside, "submitted", "approved")

    query = "date_from=2026-02-01&date_to=2026-06-30&departments=Finance"
    full = client.get(f"/v1/reports/detail/airfare-payable?{query}", headers=admin_headers)
    assert full.status_code == 200, full.text
    body = full.json()
    for col in (
        "As Of",
        "Opening Days",
        "Opening Amount",
        "Accrued Days",
        "Accrued Amount",
        "Already Paid Days",
        "Already Paid Amount",
        "Balance Days",
        "Closing Balance",
        "Entitlement",
    ):
        assert col in body["columns"], col
    assert "Lapsed / Adjusted" not in body["columns"]
    row = _row(body, "PAYPRD")
    assert row["As Of"] == "2026-06-30"
    assert _dec(row["Already Paid Amount"]) >= Decimal("40.00")
    assert _dec(row["Closing Balance"]) >= 0
    assert _dec(row["Entitlement"]) >= 0

    summary = client.get(f"/v1/reports/detail/airfare-payable-summary?{query}", headers=admin_headers)
    assert summary.status_code == 200, summary.text
    srow = _row(summary.json(), "PAYPRD")
    assert _dec(srow["Closing Balance"]) == _dec(row["Closing Balance"])
    assert _dec(srow["Opening Amount"]) == _dec(row["Opening Amount"])
    assert _dec(srow["Entitlement"]) == _dec(row["Entitlement"])
    assert _dec(srow["Opening Days"]) == _dec(row["Opening Days"])
    assert _dec(srow["Balance Days"]) == _dec(row["Balance Days"])


def test_allocation_preview_matches_report_closing_and_entitlement(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Report columns must equal Allocation Calculate entitlement at the same as-of."""
    ensure_company(client, admin_headers)
    _ensure_global_rate(client, admin_headers)
    emp = create_employee(
        client,
        admin_headers,
        code="PAYPAR",
        full_name="Parity Check",
        department="Parity",
        join_date="2024-03-01",
    )
    as_of = "2026-06-30"
    preview = client.post(
        "/v1/allocations/preview",
        headers=admin_headers,
        json={"employee_id": str(emp["id"]), "as_of_date": as_of},
    )
    assert preview.status_code == 200, preview.text
    p = preview.json()
    preview_ent = _dec(p["final_entitlement_amount"])
    preview_closing = _dec(p["calculated_entitlement_amount"])
    if preview_closing < preview_ent:
        preview_closing = preview_ent

    report = client.get(
        f"/v1/reports/detail/airfare-payable-summary?date_from=2026-01-01&date_to={as_of}&departments=Parity",
        headers=admin_headers,
    )
    assert report.status_code == 200, report.text
    row = _row(report.json(), "PAYPAR")
    assert _dec(row["Closing Balance"]) == preview_closing
    assert _dec(row["Entitlement"]) == preview_ent
    assert _dec(row["Opening Days"]) == _dec(p["opening_balance_days"])
    assert _dec(row["Opening Amount"]) == _dec(p["opening_balance_amount"])
    assert _dec(row["Accrued Days"]) == _dec(p["accrued_days"])
    assert _dec(row["Accrued Amount"]) == _dec(p["current_year_amount"])
    assert _dec(row["Already Paid Days"]) == _dec(p["already_paid_days"])
    assert _dec(row["Already Paid Amount"]) == _dec(p["already_paid_amount"])
    assert _dec(row["Balance Days"]) == _dec(p["total_entitlement_days"])

    detail = client.get(
        f"/v1/reports/detail/airfare-payable?date_from=2026-01-01&date_to={as_of}&departments=Parity",
        headers=admin_headers,
    )
    drow = _row(detail.json(), "PAYPAR")
    assert _dec(drow["Closing Balance"]) == preview_closing
    assert _dec(drow["Entitlement"]) == preview_ent
    assert _dec(drow["Opening Days"]) == _dec(p["opening_balance_days"])
    assert _dec(drow["Opening Amount"]) == _dec(p["opening_balance_amount"])


def test_payable_period_validation_defaults_and_legacy_cut_off(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    ensure_company(client, admin_headers)
    _ensure_global_rate(client, admin_headers)
    create_employee(client, admin_headers, code="PAYLEG", department="Legal", join_date="2023-05-01")

    bad = client.get(
        "/v1/reports/detail/airfare-payable?date_from=2026-06-01&date_to=2026-05-01",
        headers=admin_headers,
    )
    assert bad.status_code in (400, 422), bad.text
    assert "invalid_period" in bad.text

    ytd = client.get(
        "/v1/reports/detail/airfare-payable?date_to=2026-04-15&departments=Legal",
        headers=admin_headers,
    )
    row = _row(ytd.json(), "PAYLEG")
    assert row["As Of"] == "2026-04-15"

    legacy = client.get(
        "/v1/reports/detail/airfare-payable?year=2024&as_of_date=2026-10-21&departments=Legal",
        headers=admin_headers,
    )
    row = _row(legacy.json(), "PAYLEG")
    assert row["As Of"] == "2024-12-31"

    meta = client.get("/v1/reports/filters/airfare-payable", headers=admin_headers)
    assert meta.status_code == 200
    assert meta.json()["filters"] == [
        "date_from",
        "date_to",
        "departments",
        "emp_departments",
        "sub_sections",
        "bahraini",
    ]
