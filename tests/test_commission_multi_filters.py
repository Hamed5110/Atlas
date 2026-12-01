"""Commission report multi-select filters: OR within a dimension, AND across.

Covers the BI-standard filter semantics on all three commission reports
(details / summary / bi), backward compatibility of single-value params,
KPI-band scoping, export inheritance, and input guardrails.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from tests.helpers import create_employee

pytestmark = pytest.mark.integration

COMMISSION_REPORTS = ("commission-details", "commission-summary", "commission-bi")


def _money(value: object) -> Decimal:
    return Decimal(str(value))


def _line(employee_id: str, amount: str, remarks: str = "") -> dict[str, object]:
    return {"employee_id": employee_id, "amount": amount, "remarks": remarks}


def _create_voucher(
    client: TestClient,
    headers: dict[str, str],
    lines: list[dict[str, object]],
    *,
    period_month: str = "2026-08",
    voucher_date: str = "2026-08-15",
    status: str = "approved",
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
            "currency": currency,
            "lines": lines,
            "allow_duplicate": allow_duplicate,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def multi_seed(client: TestClient, admin_headers: dict[str, str]) -> dict[str, object]:
    """Three employees across two departments/pay groups and three statuses."""
    emp_a = create_employee(
        client, admin_headers, full_name="Aisha Saleem",
        department="Sales", pay_group="Monthly",
    )
    emp_b = create_employee(
        client, admin_headers, full_name="Bilal Kareem",
        department="Ops", pay_group="Weekly",
    )
    emp_c = create_employee(
        client, admin_headers, full_name="Celine Dsouza",
        department="Sales", pay_group="Weekly",
    )
    _create_voucher(
        client, admin_headers, [_line(str(emp_a["id"]), "100.000")],
        period_month="2026-06", status="draft",
    )
    _create_voucher(
        client, admin_headers, [_line(str(emp_b["id"]), "200.000")],
        period_month="2026-06", status="approved",
    )
    _create_voucher(
        client, admin_headers, [_line(str(emp_c["id"]), "300.000")],
        period_month="2026-07", status="paid",
    )
    return {"a": emp_a, "b": emp_b, "c": emp_c}


@pytest.mark.parametrize("report", COMMISSION_REPORTS)
def test_multi_status_or_within_dimension(
    client: TestClient, admin_headers: dict[str, str], multi_seed: dict[str, object], report: str
) -> None:
    """statuses=draft,paid → draft + paid rows, approved excluded (OR within)."""
    response = client.get(
        f"/v1/reports/detail/{report}?statuses=draft,paid",
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["kpi"] is not None
    # 2 of 3 lines match (draft 100 + paid 300 = 400).
    assert _money(body["kpi"]["total_amount"]) == Decimal("400.000")
    assert body["kpi"]["entries"] == 2
    assert body["kpi"]["employees"] == 2
    assert body["filters"]["statuses"] == ["draft", "paid"]


@pytest.mark.parametrize("report", COMMISSION_REPORTS)
def test_multi_department_and_status_and_across_dimensions(
    client: TestClient, admin_headers: dict[str, str], multi_seed: dict[str, object], report: str
) -> None:
    """departments=Sales,Ops AND statuses=paid → only Celine (Sales+paid)."""
    response = client.get(
        f"/v1/reports/detail/{report}?departments=Sales,Ops&statuses=paid",
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert _money(body["kpi"]["total_amount"]) == Decimal("300.000")
    assert body["kpi"]["entries"] == 1
    assert body["filters"]["departments"] == ["Sales", "Ops"]


def test_multi_employee_ids_or(
    client: TestClient, admin_headers: dict[str, str], multi_seed: dict[str, object]
) -> None:
    """employee_ids=a,b → exactly those two employees' lines (OR within)."""
    emp_a = multi_seed["a"]
    emp_b = multi_seed["b"]
    response = client.get(
        "/v1/reports/detail/commission-details"
        f"?employee_ids={emp_a['id']},{emp_b['id']}",
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    codes = {row[0] for row in body["rows"]}
    assert codes == {emp_a["code"], emp_b["code"]}
    assert _money(body["kpi"]["total_amount"]) == Decimal("300.000")


def test_multi_pay_groups_on_bi(
    client: TestClient, admin_headers: dict[str, str], multi_seed: dict[str, object]
) -> None:
    """pay_groups=Weekly → Bilal + Celine only; grouped by employee."""
    response = client.get(
        "/v1/reports/detail/commission-bi?group_by=employee&pay_groups=Weekly",
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    codes = {row[0] for row in body["rows"]}
    assert codes == {multi_seed["b"]["code"], multi_seed["c"]["code"]}
    assert _money(body["kpi"]["total_amount"]) == Decimal("500.000")


def test_multi_currencies_or_no_match(
    client: TestClient, admin_headers: dict[str, str], multi_seed: dict[str, object]
) -> None:
    """currencies=BHD,USD keeps BHD lines (OR); currencies=USD alone matches none."""
    both = client.get(
        "/v1/reports/detail/commission-details?currencies=BHD,USD",
        headers=admin_headers,
    ).json()
    assert both["kpi"]["entries"] == 3
    none = client.get(
        "/v1/reports/detail/commission-details?currencies=USD",
        headers=admin_headers,
    ).json()
    assert none["kpi"]["entries"] == 0
    assert _money(none["kpi"]["total_amount"]) == Decimal("0")


def test_single_value_params_still_work(
    client: TestClient, admin_headers: dict[str, str], multi_seed: dict[str, object]
) -> None:
    """Backward compat: status=, department=, employee_id= behave as before."""
    by_status = client.get(
        "/v1/reports/detail/commission-details?status=paid", headers=admin_headers
    ).json()
    assert by_status["kpi"]["entries"] == 1
    assert _money(by_status["kpi"]["total_amount"]) == Decimal("300.000")

    by_dept = client.get(
        "/v1/reports/detail/commission-bi?group_by=employee&department=Sales",
        headers=admin_headers,
    ).json()
    assert by_dept["count"] == 2  # Aisha + Celine

    emp_a = multi_seed["a"]
    by_emp = client.get(
        f"/v1/reports/detail/commission-bi?group_by=month&employee_id={emp_a['id']}",
        headers=admin_headers,
    ).json()
    assert by_emp["count"] == 1
    assert _money(by_emp["rows"][0][4]) == Decimal("100.000")


def test_single_and_multi_merge_as_or(
    client: TestClient, admin_headers: dict[str, str], multi_seed: dict[str, object]
) -> None:
    """status=draft plus statuses=paid merges into one OR set (draft OR paid)."""
    body = client.get(
        "/v1/reports/detail/commission-details?status=draft&statuses=paid",
        headers=admin_headers,
    ).json()
    assert body["kpi"]["entries"] == 2
    assert _money(body["kpi"]["total_amount"]) == Decimal("400.000")


def test_multi_filters_compose_with_month_range(
    client: TestClient, admin_headers: dict[str, str], multi_seed: dict[str, object]
) -> None:
    """month_from/to AND departments multi: June + Sales → only Aisha's draft."""
    body = client.get(
        "/v1/reports/detail/commission-details"
        "?month_from=2026-06&month_to=2026-06&departments=Sales,Ops",
        headers=admin_headers,
    ).json()
    assert body["kpi"]["entries"] == 2  # Aisha draft + Bilal approved (both June)
    body_sales = client.get(
        "/v1/reports/detail/commission-details"
        "?month_from=2026-06&month_to=2026-06&departments=Sales",
        headers=admin_headers,
    ).json()
    assert body_sales["kpi"]["entries"] == 1
    assert _money(body_sales["kpi"]["total_amount"]) == Decimal("100.000")


def test_invalid_employee_ids_rejected_422(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    response = client.get(
        "/v1/reports/detail/commission-details?employee_ids=not-a-uuid",
        headers=admin_headers,
    )
    assert response.status_code == 422
    assert response.json()["code"] == "bad_request"


@pytest.mark.parametrize("report", COMMISSION_REPORTS)
def test_exports_inherit_multi_filters(
    client: TestClient, admin_headers: dict[str, str], multi_seed: dict[str, object], report: str
) -> None:
    """Excel + PDF exports run the same multi-filter WHERE as the grid."""
    xlsx = client.get(
        f"/v1/reports/export/{report}.xlsx?statuses=draft,paid&departments=Sales,Ops",
        headers=admin_headers,
    )
    assert xlsx.status_code == 200, xlsx.text
    assert xlsx.content[:2] == b"PK"
    pdf = client.get(
        f"/v1/reports/export/{report}.pdf?statuses=draft,paid&departments=Sales,Ops",
        headers=admin_headers,
    )
    assert pdf.status_code == 200, pdf.text
    assert pdf.content.startswith(b"%PDF")


def test_pdf_subtitle_echo_lists_multi_values(
    client: TestClient, admin_headers: dict[str, str], multi_seed: dict[str, object]
) -> None:
    """PDF subtitle band echoes multi values (Status: draft, paid · Dept: Sales, Ops)."""
    from airfare_management.api.routers.reports import _filter_echo

    echo = _filter_echo(
        {
            "month": None,
            "month_from": "2026-06",
            "month_to": "2026-07",
            "group_by": None,
            "status": None,
            "statuses": ["draft", "paid"],
            "department": None,
            "departments": ["Sales", "Ops"],
            "designation": None,
            "pay_group": None,
            "pay_groups": [],
            "voucher_no": None,
            "currency": None,
            "currencies": [],
            "amount_min": None,
            "amount_max": None,
            "employee_id": None,
            "employee_ids": [],
        }
    )
    assert "Status: draft, paid" in echo
    assert "Dept: Sales, Ops" in echo
    assert "From: 2026-06" in echo


def test_kpi_matches_grid_rows_with_multi_filters(
    client: TestClient, admin_headers: dict[str, str], multi_seed: dict[str, object]
) -> None:
    """KPI band and grid share one WHERE: details row sum equals KPI total."""
    body = client.get(
        "/v1/reports/detail/commission-details?statuses=draft,approved&departments=Sales,Ops",
        headers=admin_headers,
    ).json()
    amount_idx = body["columns"].index("Amount")
    grid_total = sum(_money(row[amount_idx]) for row in body["rows"])
    assert grid_total == _money(body["kpi"]["total_amount"]) == Decimal("300.000")


def test_data_tile_respects_multi_filters(
    client: TestClient, admin_headers: dict[str, str], multi_seed: dict[str, object]
) -> None:
    """The /reports/data aggregate tile applies the same multi-select filters."""
    body = client.get(
        "/v1/reports/data/commission-bi?statuses=paid&pay_groups=Weekly",
        headers=admin_headers,
    ).json()
    assert _money(body["value"]) == Decimal("300.000")
    assert body["filters"]["statuses"] == ["paid"]
    assert body["filters"]["pay_groups"] == ["Weekly"]
