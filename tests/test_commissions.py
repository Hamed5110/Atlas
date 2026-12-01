"""Employee commission lines: CRUD, filters, roles, duplicates, and reports."""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO
from uuid import uuid4

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from airfare_management.config import Settings
from airfare_management.infrastructure.security import issue_access_token
from tests.helpers import create_employee


def _money(value: object) -> Decimal:
    return Decimal(str(value))


def _create_commission(
    client: TestClient,
    headers: dict[str, str],
    employee_id: str,
    *,
    period_month: str = "2026-08",
    amount: str = "125.500",
    currency: str = "BHD",
    commission_type: str = "manual",
    note: str = "Sales incentive",
    status: str = "approved",
    allow_duplicate: bool = False,
) -> dict[str, object]:
    """Create a one-line voucher, then return the line in the legacy payload shape."""
    response = client.post(
        "/v1/commissions/vouchers",
        headers=headers,
        json={
            "period_month": period_month,
            "status": status,
            "note": note,
            "currency": currency,
            "allow_duplicate": allow_duplicate,
            "lines": [
                {
                    "employee_id": employee_id,
                    "amount": amount,
                    "remarks": note,
                    "commission_type": commission_type,
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    voucher = response.json()
    line_id = voucher["lines"][0]["id"]
    line = client.get(f"/v1/commissions/{line_id}", headers=headers)
    assert line.status_code == 200, line.text
    return {
        **line.json(),
        "created": True,
        "duplicate_warning": voucher["duplicate_warning"],
    }


def test_commission_create_validation_errors(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Bad month format, non-positive amounts, and unknown fields are rejected."""
    employee = create_employee(client, admin_headers)
    base = {
        "employee_id": employee["id"],
        "period_month": "2026-08",
        "amount": "100",
    }
    for patch in (
        {"period_month": "2026-13"},
        {"period_month": "2026-8"},
        {"period_month": "202608"},
        {"amount": "0"},
        {"amount": "-5"},
        {"currency": "BH"},
        {"note": "x" * 501},
        {"status": "archived"},
        {"unknown_field": 1},
    ):
        response = client.post(
            "/v1/commissions", headers=admin_headers, json={**base, **patch}
        )
        assert response.status_code == 422, (patch, response.text)
    missing = client.post(
        "/v1/commissions", headers=admin_headers, json={"period_month": "2026-08", "amount": "10"}
    )
    assert missing.status_code == 422


def test_commission_crud_and_versioning(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Create → get → patch with If-Match → stale conflict → soft delete."""
    employee = create_employee(client, admin_headers)
    created = _create_commission(client, admin_headers, str(employee["id"]))
    assert created["created"] is True
    assert created["duplicate_warning"] is False
    assert created["company_id"] == "0001"
    assert created["status"] == "approved"
    assert created["employee_code"] == employee["code"]
    line_id = str(created["id"])

    fetched = client.get(f"/v1/commissions/{line_id}", headers=admin_headers)
    assert fetched.status_code == 200
    assert fetched.json()["period_month"] == "2026-08"

    patched = client.patch(
        f"/v1/commissions/{line_id}",
        headers={**admin_headers, "If-Match": str(created["version"])},
        json={"amount": "200.000", "note": "Adjusted"},
    )
    assert patched.status_code == 200, patched.text
    assert _money(patched.json()["amount"]) == Decimal("200.000")
    assert patched.json()["version"] == created["version"] + 1

    stale = client.patch(
        f"/v1/commissions/{line_id}",
        headers={**admin_headers, "If-Match": str(created["version"])},
        json={"amount": "300.000"},
    )
    assert stale.status_code == 409

    deleted = client.delete(
        f"/v1/commissions/{line_id}",
        headers={**admin_headers, "If-Match": str(patched.json()["version"])},
    )
    assert deleted.status_code == 204
    assert client.get(f"/v1/commissions/{line_id}", headers=admin_headers).status_code == 404


def test_commission_filters(client: TestClient, admin_headers: dict[str, str]) -> None:
    """List filters narrow by employee, month range, amount, status, type, department."""
    emp_a = create_employee(client, admin_headers, full_name="Aisha Saleem", department="Sales")
    emp_b = create_employee(client, admin_headers, full_name="Bilal Kareem", department="Ops")
    _create_commission(
        client, admin_headers, str(emp_a["id"]), period_month="2026-06", amount="100.000"
    )
    _create_commission(
        client,
        admin_headers,
        str(emp_a["id"]),
        period_month="2026-07",
        amount="250.000",
        commission_type="target",
        status="draft",
    )
    _create_commission(
        client, admin_headers, str(emp_b["id"]), period_month="2026-08", amount="900.000"
    )

    all_rows = client.get("/v1/commissions?limit=500", headers=admin_headers)
    assert all_rows.status_code == 200
    assert len(all_rows.json()) == 3

    by_employee = client.get(
        f"/v1/commissions?employee_id={emp_a['id']}", headers=admin_headers
    ).json()
    assert {row["period_month"] for row in by_employee} == {"2026-06", "2026-07"}

    by_month = client.get(
        "/v1/commissions?month_from=2026-07&month_to=2026-08", headers=admin_headers
    ).json()
    assert {row["period_month"] for row in by_month} == {"2026-07", "2026-08"}

    by_amount = client.get(
        "/v1/commissions?amount_min=200&amount_max=800", headers=admin_headers
    ).json()
    assert [_money(row["amount"]) for row in by_amount] == [Decimal("250.000")]

    by_status = client.get("/v1/commissions?status=draft", headers=admin_headers).json()
    assert len(by_status) == 1 and by_status[0]["status"] == "draft"

    by_type = client.get(
        "/v1/commissions?commission_type=target", headers=admin_headers
    ).json()
    assert len(by_type) == 1 and by_type[0]["commission_type"] == "target"

    by_department = client.get(
        "/v1/commissions?department=Sales", headers=admin_headers
    ).json()
    assert len(by_department) == 2

    by_search = client.get("/v1/commissions?search=bilal", headers=admin_headers).json()
    assert len(by_search) == 1
    assert by_search[0]["employee_name"] == "Bilal Kareem"

    sorted_rows = client.get(
        "/v1/commissions?sort_by=amount&sort_order=asc", headers=admin_headers
    ).json()
    assert [_money(row["amount"]) for row in sorted_rows] == [
        Decimal("100.000"),
        Decimal("250.000"),
        Decimal("900.000"),
    ]

    bad_month = client.get("/v1/commissions?month_from=2026-13", headers=admin_headers)
    assert bad_month.status_code == 422


def test_commission_soft_delete_excluded(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Soft-deleted lines disappear from list and reports."""
    employee = create_employee(client, admin_headers)
    created = _create_commission(client, admin_headers, str(employee["id"]))
    line_id = str(created["id"])
    assert (
        client.delete(
            f"/v1/commissions/{line_id}",
            headers={**admin_headers, "If-Match": str(created["version"])},
        ).status_code
        == 204
    )
    rows = client.get("/v1/commissions?limit=500", headers=admin_headers).json()
    assert all(row["id"] != line_id for row in rows)
    report = client.get("/v1/reports/detail/commission-details", headers=admin_headers)
    assert report.status_code == 200
    assert report.json()["count"] == 0


def test_commission_bulk_delete(client: TestClient, admin_headers: dict[str, str]) -> None:
    """Bulk delete soft-deletes known ids and reports missing ones."""
    employee = create_employee(client, admin_headers)
    first = _create_commission(
        client, admin_headers, str(employee["id"]), period_month="2026-06"
    )
    second = _create_commission(
        client, admin_headers, str(employee["id"]), period_month="2026-07"
    )
    keep = _create_commission(
        client, admin_headers, str(employee["id"]), period_month="2026-08"
    )
    result = client.post(
        "/v1/commissions/bulk-delete",
        headers=admin_headers,
        json={"ids": [first["id"], second["id"], str(uuid4())]},
    )
    assert result.status_code == 200, result.text
    assert result.json()["deleted"] == 2
    assert len(result.json()["missing"]) == 1
    rows = client.get("/v1/commissions?limit=500", headers=admin_headers).json()
    assert [row["id"] for row in rows] == [keep["id"]]
    empty = client.post("/v1/commissions/bulk-delete", headers=admin_headers, json={"ids": []})
    assert empty.status_code == 422


def test_commission_auth_and_roles(client: TestClient, settings: Settings) -> None:
    """401 without a token; auditor reads but cannot write; EMPLOYEE cannot view."""
    assert client.get("/v1/commissions").status_code == 401
    assert client.post("/v1/commissions", json={}).status_code == 401

    admin = {
        "Authorization": f"Bearer {issue_access_token(uuid4(), {'admin', 'hr', 'finance'}, settings)}"
    }
    employee = create_employee(client, admin)
    created = _create_commission(client, admin, str(employee["id"]))

    auditor = {
        "Authorization": f"Bearer {issue_access_token(uuid4(), {'auditor'}, settings)}"
    }
    assert client.get("/v1/commissions", headers=auditor).status_code == 200
    assert client.get(f"/v1/commissions/{created['id']}", headers=auditor).status_code == 200
    assert client.get("/v1/commissions/meta", headers=auditor).status_code == 200
    write_attempt = client.post(
        "/v1/commissions",
        headers=auditor,
        json={
            "employee_id": employee["id"],
            "period_month": "2026-09",
            "amount": "10",
        },
    )
    assert write_attempt.status_code == 403
    assert (
        client.patch(
            f"/v1/commissions/{created['id']}",
            headers={**auditor, "If-Match": str(created["version"])},
            json={"amount": "20"},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/v1/commissions/{created['id']}",
            headers={**auditor, "If-Match": str(created["version"])},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/v1/commissions/bulk-delete", headers=auditor, json={"ids": [created["id"]]}
        ).status_code
        == 403
    )

    employee_role = {
        "Authorization": f"Bearer {issue_access_token(uuid4(), {'EMPLOYEE'}, settings)}"
    }
    assert client.get("/v1/commissions", headers=employee_role).status_code == 403


def test_standalone_line_create_is_deprecated(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Legacy POST /v1/commissions returns 410 pointing at the voucher API."""
    employee = create_employee(client, admin_headers)
    response = client.post(
        "/v1/commissions",
        headers=admin_headers,
        json={
            "employee_id": str(employee["id"]),
            "period_month": "2026-08",
            "amount": "10",
        },
    )
    assert response.status_code == 410, response.text
    body = response.json()
    assert body["code"] == "gone"
    assert "/v1/commissions/vouchers" in body["detail"]


def test_commission_duplicate_warning(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Second voucher for the same employee+month warns first, then confirms."""
    employee = create_employee(client, admin_headers)
    first = _create_commission(client, admin_headers, str(employee["id"]))

    blocked = client.post(
        "/v1/commissions/vouchers",
        headers=admin_headers,
        json={
            "period_month": "2026-08",
            "lines": [{"employee_id": str(employee["id"]), "amount": "75.000"}],
        },
    )
    assert blocked.status_code == 200, blocked.text
    body = blocked.json()
    assert body["created"] is False
    assert body["duplicate_warning"] is True
    assert len(body["duplicates"]) == 1

    rows = client.get("/v1/commissions?limit=500", headers=admin_headers).json()
    assert len(rows) == 1

    confirmed = client.post(
        "/v1/commissions/vouchers",
        headers=admin_headers,
        json={
            "period_month": "2026-08",
            "allow_duplicate": True,
            "lines": [{"employee_id": str(employee["id"]), "amount": "75.000"}],
        },
    )
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["created"] is True
    assert confirmed.json()["duplicate_warning"] is True
    assert first["id"] != confirmed.json()["lines"][0]["id"]
    rows = client.get("/v1/commissions?limit=500", headers=admin_headers).json()
    assert len(rows) == 2


def test_commission_paid_edit_guard(client: TestClient, settings: Settings) -> None:
    """Paid lines are locked for non-admin writers but editable by admin."""
    admin = {
        "Authorization": f"Bearer {issue_access_token(uuid4(), {'admin'}, settings)}"
    }
    hr_only = {"Authorization": f"Bearer {issue_access_token(uuid4(), {'hr'}, settings)}"}
    employee = create_employee(client, admin)
    created = _create_commission(client, admin, str(employee["id"]), status="paid")
    assert created["paid_on"], "paid lines default paid_on to today"

    blocked = client.patch(
        f"/v1/commissions/{created['id']}",
        headers={**hr_only, "If-Match": str(created["version"])},
        json={"amount": "999"},
    )
    assert blocked.status_code == 422
    assert blocked.json()["code"] == "commission_paid"

    allowed = client.patch(
        f"/v1/commissions/{created['id']}",
        headers={**admin, "If-Match": str(created["version"])},
        json={"amount": "999"},
    )
    assert allowed.status_code == 200, allowed.text


def test_commission_reports_rows_and_sums(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Commission detail/summary reports return rows and aggregate totals."""
    emp_a = create_employee(client, admin_headers, department="Sales")
    emp_b = create_employee(client, admin_headers, department="Ops")
    _create_commission(
        client, admin_headers, str(emp_a["id"]), period_month="2026-06", amount="100.000"
    )
    _create_commission(
        client, admin_headers, str(emp_a["id"]), period_month="2026-07", amount="150.000"
    )
    _create_commission(
        client, admin_headers, str(emp_b["id"]), period_month="2026-07", amount="50.000"
    )

    detail = client.get("/v1/reports/detail/commission-details", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["count"] == 3
    assert "Month" in body["columns"]
    assert "Amount" in body["columns"]

    filtered = client.get(
        "/v1/reports/detail/commission-details?month_from=2026-07&month_to=2026-07",
        headers=admin_headers,
    )
    assert filtered.status_code == 200
    assert filtered.json()["count"] == 2

    summary = client.get("/v1/reports/detail/commission-summary", headers=admin_headers)
    assert summary.status_code == 200, summary.text
    srows = summary.json()["rows"]
    assert summary.json()["count"] == 2
    scols = summary.json()["columns"]
    total_idx = scols.index("Total amount")
    entries_idx = scols.index("Entries")
    totals = {row[0]: _money(row[total_idx]) for row in srows}
    assert totals[emp_a["code"]] == Decimal("250.000")
    assert totals[emp_b["code"]] == Decimal("50.000")
    line_counts = {row[0]: row[entries_idx] for row in srows}
    assert line_counts[emp_a["code"]] == 2

    value = client.get("/v1/reports/data/commission-details", headers=admin_headers)
    assert value.status_code == 200
    assert _money(value.json()["value"]) == Decimal("300.000")
    value_filtered = client.get(
        "/v1/reports/data/commission-details?month_from=2026-07&month_to=2026-07",
        headers=admin_headers,
    )
    assert _money(value_filtered.json()["value"]) == Decimal("200.000")

    dept_filtered = client.get(
        "/v1/reports/detail/commission-details?department=Sales", headers=admin_headers
    )
    assert dept_filtered.json()["count"] == 2


def test_commission_report_exports(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Commission reports export through the shared Excel/PDF infrastructure."""
    employee = create_employee(client, admin_headers)
    _create_commission(client, admin_headers, str(employee["id"]))

    workbook = client.get(
        "/v1/reports/export/commission-details.xlsx", headers=admin_headers
    )
    assert workbook.status_code == 200
    assert workbook.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert workbook.content[:2] == b"PK"

    pdf = client.get("/v1/reports/export/commission-details.pdf", headers=admin_headers)
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content[:4] == b"%PDF"

    summary_xlsx = client.get(
        "/v1/reports/export/commission-summary.xlsx", headers=admin_headers
    )
    assert summary_xlsx.status_code == 200
    book = load_workbook(BytesIO(summary_xlsx.content))
    sheet = book.active
    assert sheet is not None
    header = [cell.value for cell in sheet[1]]
    assert "Entries" in header
    assert "Lines" not in header
    # Grand-total row closes the export (bold row, first cell "Total").
    last = [cell.value for cell in sheet[sheet.max_row]]
    assert last[0] == "Total"
    assert last[header.index("Entries")] == 1
    assert _money(last[header.index("Total amount")]) == Decimal("125.500")
    summary_pdf = client.get(
        "/v1/reports/export/commission-summary.pdf", headers=admin_headers
    )
    assert summary_pdf.status_code == 200


def test_commission_reports_month_quick_filter_and_kpi(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """`month` pins the range; commission detail responses carry a KPI band."""
    emp_a = create_employee(client, admin_headers)
    emp_b = create_employee(client, admin_headers, department="Ops")
    _create_commission(
        client, admin_headers, str(emp_a["id"]), period_month="2026-06", amount="100.000"
    )
    _create_commission(
        client, admin_headers, str(emp_a["id"]), period_month="2026-07", amount="150.000"
    )
    _create_commission(
        client, admin_headers, str(emp_b["id"]), period_month="2026-07", amount="50.000"
    )

    detail = client.get(
        "/v1/reports/detail/commission-details?month=2026-07", headers=admin_headers
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["count"] == 2
    assert body["filters"]["month"] == "2026-07"
    assert body["filters"]["month_from"] == "2026-07"
    assert body["filters"]["month_to"] == "2026-07"
    kpi = body["kpi"]
    assert _money(kpi["total_amount"]) == Decimal("200.000")
    assert kpi["entries"] == 2
    assert kpi["employees"] == 2
    assert kpi["vouchers"] == 2  # every line now belongs to a voucher

    bi = client.get(
        "/v1/reports/detail/commission-bi?month=2026-07&group_by=month",
        headers=admin_headers,
    )
    assert bi.status_code == 200, bi.text
    bi_body = bi.json()
    assert [row[0] for row in bi_body["rows"]] == ["2026-07"]
    assert _money(bi_body["kpi"]["total_amount"]) == Decimal("200.000")
    assert bi_body["kpi"]["entries"] == 2

    value = client.get("/v1/reports/data/commission-bi?month=2026-07", headers=admin_headers)
    assert value.status_code == 200
    assert _money(value.json()["value"]) == Decimal("200.000")

    pdf = client.get(
        "/v1/reports/export/commission-details.pdf?month=2026-07", headers=admin_headers
    )
    assert pdf.status_code == 200
    assert pdf.content[:4] == b"%PDF"

    xlsx = client.get(
        "/v1/reports/export/commission-summary.xlsx?month=2026-07", headers=admin_headers
    )
    assert xlsx.status_code == 200
    sheet = load_workbook(BytesIO(xlsx.content)).active
    assert sheet is not None
    # Header + 2 employees + grand-total row.
    assert sheet.max_row == 4

    bad = client.get(
        "/v1/reports/detail/commission-details?month=2026-13", headers=admin_headers
    )
    assert bad.status_code == 422


def test_commission_meta(client: TestClient, admin_headers: dict[str, str]) -> None:
    """Meta endpoint feeds filter dropdowns: months, statuses, departments."""
    employee = create_employee(client, admin_headers, department="Sales")
    _create_commission(
        client, admin_headers, str(employee["id"]), period_month="2026-05"
    )
    _create_commission(
        client,
        admin_headers,
        str(employee["id"]),
        period_month="2026-08",
        commission_type="target",
    )
    meta = client.get("/v1/commissions/meta", headers=admin_headers)
    assert meta.status_code == 200, meta.text
    body = meta.json()
    assert body["months"] == ["2026-08", "2026-05"]
    assert body["statuses"] == ["draft", "approved", "paid"]
    assert "Sales" in body["departments"]
    assert "manual" in body["commission_types"]
    assert "target" in body["commission_types"]
    assert body["currencies"] == ["BHD"]
