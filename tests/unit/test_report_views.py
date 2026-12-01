"""Focus-style report views: Standard / Grouped / Summary layouts, exports and saved layouts."""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from airfare_management.application.report_views import apply_report_view, summable_columns

COLUMNS = ["Employee", "Department", "Year", "Average fare", "Amount", "Trips"]
ROWS = [
    ("Ali", "Ops", 2026, Decimal("200.000"), Decimal("400.500"), 2),
    ("Sara", "Finance", 2026, Decimal("150.000"), Decimal("0"), 0),
    ("Omar", "Ops", 2026, Decimal("250.000"), Decimal("250.000"), 1),
]


def test_only_amount_and_quantity_columns_are_summed() -> None:
    assert summable_columns(COLUMNS, ROWS) == [4, 5]


def test_standard_layout_appends_a_grand_total_and_can_hide_zero_rows() -> None:
    cols, rows, kinds = apply_report_view(COLUMNS, ROWS)
    assert cols == COLUMNS and kinds[-1] == "total"
    assert rows[-1][0] == "Total" and rows[-1][4] == Decimal("650.500") and rows[-1][5] == 3
    assert rows[-1][2] == "" and rows[-1][3] == ""
    _, rows, _ = apply_report_view(COLUMNS, ROWS, hide_zero=True)
    assert [r[0] for r in rows] == ["Ali", "Omar", "Total"]


def test_grouped_layout_has_group_headers_and_sub_totals() -> None:
    _, rows, kinds = apply_report_view(COLUMNS, ROWS, layout="grouped", group_col=1)
    assert kinds == ["group", "data", "subtotal", "group", "data", "data", "subtotal", "total"]
    assert rows[0][0] == "Department: Finance (1)"
    assert rows[6][0] == "Sub-total - Ops" and rows[6][4] == Decimal("650.500")
    assert rows[-1][4] == Decimal("650.500")


def test_summary_layout_is_one_row_per_group() -> None:
    cols, rows, kinds = apply_report_view(COLUMNS, ROWS, layout="summary", group_col=1)
    assert cols == ["Department", "Records", "Amount", "Trips"]
    assert rows == [
        ("Finance", 1, Decimal("0"), 0),
        ("Ops", 2, Decimal("650.500"), 3),
        ("Total", 3, Decimal("650.500"), 3),
    ]
    assert kinds[-1] == "total"


def test_share_layout_gives_each_group_its_percent_of_the_total() -> None:
    cols, rows, kinds = apply_report_view(COLUMNS, ROWS, layout="share", group_col=1)
    assert cols == ["Department", "Records", "Amount", "Amount %", "Trips", "Trips %"]
    assert rows[0] == ("Finance", 1, Decimal("0"), Decimal("0.0"), 0, Decimal("0.0"))
    assert rows[1][0] == "Ops" and rows[1][2] == Decimal("650.500") and rows[1][3] == Decimal("100.0")
    assert rows[-1][0] == "Total" and rows[-1][3] == Decimal("100.0") and rows[-1][5] == Decimal("100.0")
    assert kinds[-1] == "total"


def test_ranked_layout_orders_by_the_first_amount_and_adds_a_share() -> None:
    cols, rows, kinds = apply_report_view(COLUMNS, ROWS, layout="ranked", group_col=None)
    assert cols[0] == "Rank" and cols[-1] == "Share %"
    assert [r[1] for r in rows[:-1]] == ["Ali", "Omar", "Sara"]
    assert rows[0][0] == 1 and rows[0][-1] == Decimal("61.6")
    assert rows[1][-1] == Decimal("38.4") and rows[2][-1] == Decimal("0.0")
    assert rows[-1][0] == "Total" and rows[-1][5] == Decimal("650.500") and rows[-1][-1] == Decimal("100.0")
    assert kinds[-1] == "total"


def test_exports_follow_the_selected_view(client: TestClient, admin_headers: dict[str, str]) -> None:
    base = "/v1/reports/export/employee-master"
    pdf = client.get(f"{base}.pdf?view_layout=grouped&view_group=2", headers=admin_headers)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    xlsx = client.get(f"{base}.xlsx?view_layout=summary&view_group=2&hide_zero=true", headers=admin_headers)
    assert xlsx.status_code == 200
    sheet = load_workbook(BytesIO(xlsx.content)).active
    assert sheet.cell(row=1, column=2).value == "Records"
    assert client.get(f"{base}.pdf?view_layout=pivot", headers=admin_headers).status_code == 422


def test_users_can_save_a_report_layout_only_in_the_allowed_format(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    ok = client.put(
        "/v1/preferences/me",
        json={"preference_key": "report.view.top-routes", "value": "share:1:0"},
        headers=admin_headers,
    )
    assert ok.status_code == 200, ok.text
    effective = client.get("/v1/preferences/effective", headers=admin_headers).json()
    assert effective["report.view.top-routes"] == "share:1:0"
    ranked = client.put(
        "/v1/preferences/me",
        json={"preference_key": "report.view.loan-outstanding", "value": "ranked:0:1"},
        headers=admin_headers,
    )
    assert ranked.status_code == 200, ranked.text
    for key, value in [
        ("report.view.top-routes", "<script>"),
        ("report.view.Top Routes", "standard:0:0"),
        ("ui.theme", "grouped:1:1"),
        ("auth.roles", "x"),
    ]:
        bad = client.put("/v1/preferences/me", json={"preference_key": key, "value": value}, headers=admin_headers)
        assert bad.status_code == 422, (key, value, bad.status_code)


def test_users_can_remember_a_report_date_range_only_in_the_allowed_format(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    for value in ["this_month", "fiscal_year:2025", "custom:2026-01-01:2026-03-31", "custom::2026-03-31"]:
        ok = client.put(
            "/v1/preferences/me",
            json={"preference_key": "report.range.ticket-register", "value": value},
            headers=admin_headers,
        )
        assert ok.status_code == 200, (value, ok.text)
    effective = client.get("/v1/preferences/effective", headers=admin_headers).json()
    assert effective["report.range.ticket-register"] == "custom::2026-03-31"
    for value in ["next_decade", "custom:2026-1-1:2026-03-31", "fiscal_year:26", "<script>"]:
        bad = client.put(
            "/v1/preferences/me",
            json={"preference_key": "report.range.ticket-register", "value": value},
            headers=admin_headers,
        )
        assert bad.status_code == 422, (value, bad.status_code)
