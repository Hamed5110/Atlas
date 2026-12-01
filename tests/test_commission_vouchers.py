"""Commission vouchers: header + multi-line entry, BI grouping, print, guards."""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from airfare_management.config import Settings
from airfare_management.infrastructure.security import issue_access_token
from tests.helpers import create_employee


def _money(value: object) -> Decimal:
    return Decimal(str(value))


def _create_voucher(
    client: TestClient,
    headers: dict[str, str],
    lines: list[dict[str, object]],
    *,
    period_month: str = "2026-08",
    voucher_date: str = "2026-08-15",
    status: str = "approved",
    note: str = "",
    currency: str = "BHD",
    allow_duplicate: bool = False,
) -> dict[str, object]:
    response = client.post(
        "/v1/commissions/vouchers",
        headers=headers,
        json={
            "voucher_date": voucher_date,
            "period_month": period_month,
            "status": status,
            "note": note,
            "currency": currency,
            "lines": lines,
            "allow_duplicate": allow_duplicate,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _line(employee_id: str, amount: str, remarks: str = "") -> dict[str, object]:
    return {"employee_id": employee_id, "amount": amount, "remarks": remarks}


def test_voucher_create_three_lines_total_and_numbering(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """One voucher groups 3 employee lines; total sums; CM- numbering is sequential."""
    emp_a = create_employee(client, admin_headers, full_name="Aisha Saleem", department="Sales")
    emp_b = create_employee(client, admin_headers, full_name="Bilal Kareem", department="Ops")
    emp_c = create_employee(client, admin_headers, full_name="Celine Dsouza", department="Sales")

    voucher = _create_voucher(
        client,
        admin_headers,
        [
            _line(str(emp_a["id"]), "100.000", "August sales"),
            _line(str(emp_b["id"]), "250.500"),
            _line(str(emp_c["id"]), "50.250"),
        ],
    )
    assert voucher["created"] is True
    assert voucher["duplicate_warning"] is False
    assert voucher["voucher_no"] == "CM-000001"
    assert voucher["voucher_number"] == 1
    assert voucher["company_id"] == "0001"
    assert voucher["period_month"] == "2026-08"
    assert voucher["voucher_date"] == "2026-08-15"
    assert voucher["line_count"] == 3
    assert _money(voucher["total"]) == Decimal("400.750")
    lines = voucher["lines"]
    codes = [line["employee_code"] for line in lines]
    assert codes == [emp_a["code"], emp_b["code"], emp_c["code"]]
    assert lines[0]["department"] == "Sales"
    assert lines[1]["department"] == "Ops"
    assert lines[0]["remarks"] == "August sales"
    assert all(line["voucher_id"] == voucher["id"] for line in lines)

    second = _create_voucher(
        client, admin_headers, [_line(str(emp_a["id"]), "10.000")], period_month="2026-09"
    )
    assert second["voucher_no"] == "CM-000002"

    # Voucher lines also appear in the legacy line register (compatibility).
    legacy = client.get("/v1/commissions?limit=500", headers=admin_headers).json()
    assert len(legacy) == 4


def test_voucher_create_validation_errors(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Bad month, empty lines, non-positive line amounts, bad currency â†’ 422."""
    employee = create_employee(client, admin_headers)
    line = _line(str(employee["id"]), "100")
    base: dict[str, object] = {
        "period_month": "2026-08",
        "lines": [line],
    }
    for patch in (
        {"period_month": "2026-13"},
        {"period_month": "2026-8"},
        {"lines": []},
        {"lines": [_line(str(employee["id"]), "0")]},
        {"lines": [_line(str(employee["id"]), "-5")]},
        {"lines": [_line(str(employee["id"]), "10", "x" * 501)]},
        {"currency": "BH"},
        {"status": "archived"},
        {"unknown_field": 1},
    ):
        response = client.post(
            "/v1/commissions/vouchers", headers=admin_headers, json={**base, **patch}
        )
        assert response.status_code == 422, (patch, response.text)
    missing = client.post(
        "/v1/commissions/vouchers", headers=admin_headers, json={"period_month": "2026-08"}
    )
    assert missing.status_code == 422
    ghost = client.post(
        "/v1/commissions/vouchers",
        headers=admin_headers,
        json={"period_month": "2026-08", "lines": [_line(str(uuid4()), "10")]},
    )
    assert ghost.status_code == 404  # unknown employee â†’ DomainError not_found


def test_voucher_duplicate_warning(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Same employee+month in an existing voucher warns, then allows with confirm."""
    employee = create_employee(client, admin_headers)
    first = _create_voucher(
        client, admin_headers, [_line(str(employee["id"]), "100.000")]
    )
    assert first["created"] is True

    blocked = client.post(
        "/v1/commissions/vouchers",
        headers=admin_headers,
        json={
            "period_month": "2026-08",
            "lines": [_line(str(employee["id"]), "75.000")],
        },
    )
    assert blocked.status_code == 200, blocked.text
    body = blocked.json()
    assert body["created"] is False
    assert body["duplicate_warning"] is True
    assert body["duplicates"][0]["kind"] == "same_month"

    confirmed = client.post(
        "/v1/commissions/vouchers",
        headers=admin_headers,
        json={
            "period_month": "2026-08",
            "lines": [_line(str(employee["id"]), "75.000")],
            "allow_duplicate": True,
        },
    )
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["duplicate_warning"] is True


def test_voucher_rejects_duplicate_employee_within_lines(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Same employee twice inside ONE voucher is a hard 422 (create and update)."""
    employee = create_employee(client, admin_headers)
    repeated = client.post(
        "/v1/commissions/vouchers",
        headers=admin_headers,
        json={
            "period_month": "2026-10",
            "lines": [
                _line(str(employee["id"]), "10.000"),
                _line(str(employee["id"]), "20.000"),
            ],
        },
    )
    assert repeated.status_code == 422, repeated.text
    assert repeated.json()["code"] == "duplicate_employee_in_voucher"
    # allow_duplicate must NOT bypass the in-voucher hard block.
    repeated_override = client.post(
        "/v1/commissions/vouchers",
        headers=admin_headers,
        json={
            "period_month": "2026-10",
            "allow_duplicate": True,
            "lines": [
                _line(str(employee["id"]), "10.000"),
                _line(str(employee["id"]), "20.000"),
            ],
        },
    )
    assert repeated_override.status_code == 422

    other = create_employee(client, admin_headers)
    voucher = _create_voucher(
        client,
        admin_headers,
        [_line(str(employee["id"]), "10.000"), _line(str(other["id"]), "30.000")],
        period_month="2026-11",
    )
    patch_duplicate = client.patch(
        f"/v1/commissions/vouchers/{voucher['id']}",
        headers={**admin_headers, "If-Match": str(voucher["version"])},
        json={
            "lines": [
                _line(str(employee["id"]), "10.000"),
                _line(str(employee["id"]), "15.000"),
            ]
        },
    )
    assert patch_duplicate.status_code == 422
    assert patch_duplicate.json()["code"] == "duplicate_employee_in_voucher"


def test_voucher_get_patch_replace_lines_and_delete(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Get detail â†’ patch header â†’ replace lines â†’ stale conflict â†’ delete cascade."""
    emp_a = create_employee(client, admin_headers, department="Sales")
    emp_b = create_employee(client, admin_headers, department="Ops")
    voucher = _create_voucher(
        client,
        admin_headers,
        [_line(str(emp_a["id"]), "100.000"), _line(str(emp_b["id"]), "200.000")],
    )
    voucher_id = str(voucher["id"])

    fetched = client.get(f"/v1/commissions/vouchers/{voucher_id}", headers=admin_headers)
    assert fetched.status_code == 200
    assert _money(fetched.json()["total"]) == Decimal("300.000")

    patched = client.patch(
        f"/v1/commissions/vouchers/{voucher_id}",
        headers={**admin_headers, "If-Match": str(voucher["version"])},
        json={"note": "Adjusted header", "status": "draft"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["note"] == "Adjusted header"
    assert patched.json()["status"] == "draft"
    # Header status propagates to existing lines.
    assert {ln["status"] for ln in patched.json()["lines"]} == {"draft"}

    replaced = client.patch(
        f"/v1/commissions/vouchers/{voucher_id}",
        headers={**admin_headers, "If-Match": str(patched.json()["version"])},
        json={"lines": [_line(str(emp_b["id"]), "500.000", "only line")]},
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["line_count"] == 1
    assert _money(replaced.json()["total"]) == Decimal("500.000")
    assert replaced.json()["lines"][0]["employee_id"] == str(emp_b["id"])

    stale = client.patch(
        f"/v1/commissions/vouchers/{voucher_id}",
        headers={**admin_headers, "If-Match": str(voucher["version"])},
        json={"note": "stale"},
    )
    assert stale.status_code == 409

    deleted = client.delete(
        f"/v1/commissions/vouchers/{voucher_id}",
        headers={**admin_headers, "If-Match": str(replaced.json()["version"])},
    )
    assert deleted.status_code == 204
    assert (
        client.get(f"/v1/commissions/vouchers/{voucher_id}", headers=admin_headers).status_code
        == 404
    )
    # Voucher lines leave the legacy register too.
    legacy = client.get("/v1/commissions?limit=500", headers=admin_headers).json()
    assert legacy == []


def test_voucher_paid_guard(client: TestClient, settings: Settings) -> None:
    """Paid vouchers are locked for non-admin writers; admin override works."""
    admin = {"Authorization": f"Bearer {issue_access_token(uuid4(), {'admin'}, settings)}"}
    hr_only = {"Authorization": f"Bearer {issue_access_token(uuid4(), {'hr'}, settings)}"}
    employee = create_employee(client, admin)
    voucher = _create_voucher(
        client, admin, [_line(str(employee["id"]), "100.000")], status="paid"
    )
    assert voucher["paid_on"], "paid vouchers default paid_on to today"

    blocked = client.patch(
        f"/v1/commissions/vouchers/{voucher['id']}",
        headers={**hr_only, "If-Match": str(voucher["version"])},
        json={"note": "nope"},
    )
    assert blocked.status_code == 422
    assert blocked.json()["code"] == "commission_paid"

    blocked_delete = client.delete(
        f"/v1/commissions/vouchers/{voucher['id']}",
        headers={**hr_only, "If-Match": str(voucher["version"])},
    )
    assert blocked_delete.status_code == 422

    allowed = client.patch(
        f"/v1/commissions/vouchers/{voucher['id']}",
        headers={**admin, "If-Match": str(voucher["version"])},
        json={"note": "admin override"},
    )
    assert allowed.status_code == 200, allowed.text


def test_voucher_list_filters(client: TestClient, admin_headers: dict[str, str]) -> None:
    """Voucher list filters: month, status, employee, amount range, voucher no."""
    emp_a = create_employee(client, admin_headers, full_name="Aisha Saleem", department="Sales")
    emp_b = create_employee(client, admin_headers, full_name="Bilal Kareem", department="Ops")
    _create_voucher(
        client,
        admin_headers,
        [_line(str(emp_a["id"]), "100.000"), _line(str(emp_b["id"]), "200.000")],
        period_month="2026-06",
    )
    _create_voucher(
        client,
        admin_headers,
        [_line(str(emp_a["id"]), "900.000")],
        period_month="2026-07",
        status="draft",
    )

    all_rows = client.get("/v1/commissions/vouchers?limit=100", headers=admin_headers)
    assert all_rows.status_code == 200
    assert len(all_rows.json()) == 2
    assert all_rows.json()[0]["voucher_no"] == "CM-000002"  # newest first

    by_month = client.get(
        "/v1/commissions/vouchers?month=2026-06", headers=admin_headers
    ).json()
    assert len(by_month) == 1 and by_month[0]["period_month"] == "2026-06"

    by_range = client.get(
        "/v1/commissions/vouchers?month_from=2026-07&month_to=2026-12",
        headers=admin_headers,
    ).json()
    assert len(by_range) == 1

    by_status = client.get(
        "/v1/commissions/vouchers?status=draft", headers=admin_headers
    ).json()
    assert len(by_status) == 1 and by_status[0]["status"] == "draft"

    by_employee = client.get(
        f"/v1/commissions/vouchers?employee_id={emp_b['id']}", headers=admin_headers
    ).json()
    assert len(by_employee) == 1 and by_employee[0]["voucher_no"] == "CM-000001"

    by_amount = client.get(
        "/v1/commissions/vouchers?amount_min=500&amount_max=1000", headers=admin_headers
    ).json()
    assert len(by_amount) == 1
    assert _money(by_amount[0]["total"]) == Decimal("900.000")

    by_number = client.get(
        "/v1/commissions/vouchers?voucher_no=CM-000001", headers=admin_headers
    ).json()
    assert len(by_number) == 1 and by_number[0]["voucher_no"] == "CM-000001"

    by_search = client.get(
        "/v1/commissions/vouchers?search=bilal", headers=admin_headers
    ).json()
    assert len(by_search) == 1

    bad_month = client.get("/v1/commissions/vouchers?month=2026-13", headers=admin_headers)
    assert bad_month.status_code == 422


def test_voucher_print_pdf(client: TestClient, admin_headers: dict[str, str]) -> None:
    """Voucher print endpoint renders a PDF slip with line grid and total."""
    employee = create_employee(client, admin_headers, full_name="Print Test", department="Sales")
    voucher = _create_voucher(
        client, admin_headers, [_line(str(employee["id"]), "123.500", " slip")]
    )
    pdf = client.get(
        f"/v1/commissions/vouchers/{voucher['id']}/print.pdf", headers=admin_headers
    )
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content[:4] == b"%PDF"
    assert "CM-000001" in pdf.headers.get("content-disposition", "")


def test_voucher_auth_and_roles(client: TestClient, settings: Settings) -> None:
    """401 without token; auditor reads but cannot write; EMPLOYEE cannot view."""
    assert client.get("/v1/commissions/vouchers").status_code == 401
    assert client.post("/v1/commissions/vouchers", json={}).status_code == 401

    token = issue_access_token(uuid4(), {"admin", "hr", "finance"}, settings)
    admin = {"Authorization": f"Bearer {token}"}
    employee = create_employee(client, admin)
    voucher = _create_voucher(client, admin, [_line(str(employee["id"]), "10.000")])

    auditor = {"Authorization": f"Bearer {issue_access_token(uuid4(), {'auditor'}, settings)}"}
    assert client.get("/v1/commissions/vouchers", headers=auditor).status_code == 200
    assert (
        client.get(f"/v1/commissions/vouchers/{voucher['id']}", headers=auditor).status_code
        == 200
    )
    assert (
        client.get(
            f"/v1/commissions/vouchers/{voucher['id']}/print.pdf", headers=auditor
        ).status_code
        == 200
    )
    write_attempt = client.post(
        "/v1/commissions/vouchers",
        headers=auditor,
        json={"period_month": "2026-09", "lines": [_line(str(employee["id"]), "10")]},
    )
    assert write_attempt.status_code == 403
    assert (
        client.patch(
            f"/v1/commissions/vouchers/{voucher['id']}",
            headers={**auditor, "If-Match": str(voucher["version"])},
            json={"note": "x"},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/v1/commissions/vouchers/{voucher['id']}",
            headers={**auditor, "If-Match": str(voucher["version"])},
        ).status_code
        == 403
    )

    employee_role = {
        "Authorization": f"Bearer {issue_access_token(uuid4(), {'EMPLOYEE'}, settings)}"
    }
    assert client.get("/v1/commissions/vouchers", headers=employee_role).status_code == 403


@pytest.mark.parametrize("group_by", ["employee", "month", "department", "voucher", "pay_group"])
def test_commission_bi_groupby(
    client: TestClient, admin_headers: dict[str, str], group_by: str
) -> None:
    """Commission BI aggregates correctly per grouping dimension."""
    emp_a = create_employee(
        client, admin_headers, full_name="Aisha Saleem", department="Sales",
        designation="Sales Rep",
    )
    emp_b = create_employee(
        client, admin_headers, full_name="Bilal Kareem", department="Ops",
        designation="Technician",
    )
    _create_voucher(
        client,
        admin_headers,
        [_line(str(emp_a["id"]), "100.000"), _line(str(emp_b["id"]), "200.000")],
        period_month="2026-06",
    )
    _create_voucher(
        client,
        admin_headers,
        [_line(str(emp_a["id"]), "150.000")],
        period_month="2026-07",
    )

    detail = client.get(
        f"/v1/reports/detail/commission-bi?group_by={group_by}", headers=admin_headers
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    columns = body["columns"]
    rows = body["rows"]

    if group_by == "employee":
        assert columns == [
            "Code", "Name", "Department", "Emp. Department", "Designation",
            "Entries", "Vouchers", "First month", "Last month", "Total amount",
        ]
        assert body["count"] == 2
        by_code = {row[0]: row for row in rows}
        assert _money(by_code[emp_a["code"]][9]) == Decimal("250.000")
        assert by_code[emp_a["code"]][5] == 2  # lines
        assert by_code[emp_a["code"]][6] == 2  # vouchers
        assert by_code[emp_a["code"]][7] == "2026-06"
        assert by_code[emp_a["code"]][8] == "2026-07"
        assert by_code[emp_a["code"]][4] == "Sales Rep"
        assert _money(by_code[emp_b["code"]][9]) == Decimal("200.000")
    elif group_by == "month":
        assert columns == ["Month", "Entries", "Vouchers", "Employees", "Total amount"]
        by_month = {row[0]: row for row in rows}
        assert _money(by_month["2026-06"][4]) == Decimal("300.000")
        assert by_month["2026-06"][1] == 2
        assert by_month["2026-06"][3] == 2  # employees
        assert _money(by_month["2026-07"][4]) == Decimal("150.000")
    elif group_by == "department":
        assert columns == ["Department", "Entries", "Employees", "Total amount"]
        by_dept = {row[0]: row for row in rows}
        assert _money(by_dept["Sales"][3]) == Decimal("250.000")
        assert by_dept["Sales"][2] == 1
        assert _money(by_dept["Ops"][3]) == Decimal("200.000")
    elif group_by == "pay_group":
        assert columns == ["Pay group", "Entries", "Employees", "Total amount"]
        # Employees created without a pay group fall into the "(none)" bucket.
        assert rows[0][0] == "(none)"
        assert rows[0][1] == 3  # entries
        assert rows[0][2] == 2  # employees
        assert _money(rows[0][3]) == Decimal("450.000")
    else:
        assert columns == ["Voucher", "Voucher date", "Month", "Status", "Employees", "Total amount"]
        by_voucher = {row[0]: row for row in rows}
        assert _money(by_voucher["CM-000001"][5]) == Decimal("300.000")
        assert by_voucher["CM-000001"][4] == 2
        assert by_voucher["CM-000001"][2] == "2026-06"
        assert _money(by_voucher["CM-000002"][5]) == Decimal("150.000")


def test_commission_bi_filters(client: TestClient, admin_headers: dict[str, str]) -> None:
    """BI filters: department, designation, employee, amount range, voucher no, currency."""
    emp_a = create_employee(
        client, admin_headers, department="Sales", designation="Sales Rep"
    )
    emp_b = create_employee(
        client, admin_headers, department="Ops", designation="Technician"
    )
    _create_voucher(
        client,
        admin_headers,
        [_line(str(emp_a["id"]), "100.000"), _line(str(emp_b["id"]), "900.000")],
        period_month="2026-06",
    )

    by_dept = client.get(
        "/v1/reports/detail/commission-bi?group_by=employee&department=Sales",
        headers=admin_headers,
    ).json()
    assert by_dept["count"] == 1
    assert by_dept["rows"][0][2] == "Sales"

    by_desig = client.get(
        "/v1/reports/detail/commission-bi?group_by=employee&designation=Technician",
        headers=admin_headers,
    ).json()
    assert by_desig["count"] == 1
    assert by_desig["rows"][0][0] == emp_b["code"]

    by_employee = client.get(
        f"/v1/reports/detail/commission-bi?group_by=month&employee_id={emp_a['id']}",
        headers=admin_headers,
    ).json()
    assert by_employee["count"] == 1
    assert _money(by_employee["rows"][0][4]) == Decimal("100.000")

    by_amount = client.get(
        "/v1/reports/detail/commission-bi?group_by=employee&amount_min=500",
        headers=admin_headers,
    ).json()
    assert by_amount["count"] == 1
    assert by_amount["rows"][0][0] == emp_b["code"]

    by_voucher = client.get(
        "/v1/reports/detail/commission-bi?group_by=month&voucher_no=CM-000001",
        headers=admin_headers,
    ).json()
    assert by_voucher["count"] == 1

    by_currency = client.get(
        "/v1/reports/detail/commission-bi?group_by=employee&currency=BHD",
        headers=admin_headers,
    ).json()
    assert by_currency["count"] == 2
    none_currency = client.get(
        "/v1/reports/detail/commission-bi?group_by=employee&currency=USD",
        headers=admin_headers,
    ).json()
    assert none_currency["count"] == 0

    by_month_range = client.get(
        "/v1/reports/detail/commission-bi?group_by=employee&month_from=2026-07",
        headers=admin_headers,
    ).json()
    assert by_month_range["count"] == 0

    bad_month = client.get(
        "/v1/reports/detail/commission-bi?month_from=2026-13", headers=admin_headers
    )
    assert bad_month.status_code == 422

    value = client.get("/v1/reports/data/commission-bi", headers=admin_headers)
    assert value.status_code == 200
    assert _money(value.json()["value"]) == Decimal("1000.000")
    value_filtered = client.get(
        "/v1/reports/data/commission-bi?department=Sales", headers=admin_headers
    )
    assert _money(value_filtered.json()["value"]) == Decimal("100.000")


def test_commission_bi_pay_group(client: TestClient, admin_headers: dict[str, str]) -> None:
    """Commission BI groups and filters by employee pay_group."""
    emp_a = create_employee(
        client, admin_headers, department="Sales", pay_group="Management"
    )
    emp_b = create_employee(client, admin_headers, department="Ops", pay_group="Staff")
    emp_c = create_employee(client, admin_headers, department="Ops", pay_group="Staff")
    _create_voucher(
        client,
        admin_headers,
        [
            _line(str(emp_a["id"]), "100.000"),
            _line(str(emp_b["id"]), "200.000"),
            _line(str(emp_c["id"]), "300.000"),
        ],
        period_month="2026-06",
    )

    grouped = client.get(
        "/v1/reports/detail/commission-bi?group_by=pay_group", headers=admin_headers
    )
    assert grouped.status_code == 200, grouped.text
    body = grouped.json()
    assert body["columns"] == ["Pay group", "Entries", "Employees", "Total amount"]
    by_group = {row[0]: row for row in body["rows"]}
    assert _money(by_group["Management"][3]) == Decimal("100.000")
    assert by_group["Management"][1] == 1  # entries
    assert _money(by_group["Staff"][3]) == Decimal("500.000")
    assert by_group["Staff"][1] == 2
    assert by_group["Staff"][2] == 2  # distinct employees

    filtered = client.get(
        "/v1/reports/detail/commission-bi?group_by=employee&pay_group=Staff",
        headers=admin_headers,
    ).json()
    assert filtered["count"] == 2
    assert {row[0] for row in filtered["rows"]} == {emp_b["code"], emp_c["code"]}

    filtered_none = client.get(
        "/v1/reports/detail/commission-bi?group_by=employee&pay_group=Ghost",
        headers=admin_headers,
    ).json()
    assert filtered_none["count"] == 0

    value = client.get(
        "/v1/reports/data/commission-bi?pay_group=Staff", headers=admin_headers
    )
    assert value.status_code == 200
    assert _money(value.json()["value"]) == Decimal("500.000")

    workbook = client.get(
        "/v1/reports/export/commission-bi.xlsx?group_by=pay_group&pay_group=Staff",
        headers=admin_headers,
    )
    assert workbook.status_code == 200
    assert workbook.content[:2] == b"PK"


def test_commission_bi_exports(client: TestClient, admin_headers: dict[str, str]) -> None:
    """Commission BI exports through Excel/PDF with grouping applied."""
    employee = create_employee(client, admin_headers, department="Sales")
    _create_voucher(client, admin_headers, [_line(str(employee["id"]), "125.500")])

    workbook = client.get(
        "/v1/reports/export/commission-bi.xlsx?group_by=department", headers=admin_headers
    )
    assert workbook.status_code == 200
    assert workbook.content[:2] == b"PK"
    book = load_workbook(BytesIO(workbook.content))
    sheet = book.active
    assert sheet is not None
    assert [c.value for c in sheet[1]] == ["Department", "Entries", "Employees", "Total amount"]
    # Grand-total row closes the grouped export.
    last = [c.value for c in sheet[sheet.max_row]]
    assert last[0] == "Total"
    assert _money(last[3]) == Decimal("125.500")

    pdf = client.get(
        "/v1/reports/export/commission-bi.pdf?group_by=voucher", headers=admin_headers
    )
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content[:4] == b"%PDF"

