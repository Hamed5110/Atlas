"""Commission Excel import: template, parse, preview validation, grouped commit."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from airfare_management.config import Settings
from airfare_management.infrastructure.documents import (
    build_import_template,
    parse_commission_workbook,
)
from airfare_management.infrastructure.security import issue_access_token
from tests.helpers import create_employee

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _workbook(rows: list[tuple[object, ...]], headers: tuple[str, ...] | None = None) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    default_headers = (
        "employee_code", "amount", "remarks", "period_month", "voucher_date", "voucher_group",
    )
    sheet.append(list(headers or default_headers))
    for row in rows:
        sheet.append(list(row))
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _preview(
    client: TestClient, headers: dict[str, str], payload: bytes, month: str = "2026-09"
) -> dict:
    response = client.post(
        f"/v1/commissions/import/preview?default_month={month}",
        headers=headers,
        files={"file": ("commissions.xlsx", payload, XLSX_MIME)},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _commit(
    client: TestClient,
    headers: dict[str, str],
    rows: list[dict],
    *,
    allow_duplicate: bool = False,
    period_month: str = "2026-09",
) -> dict:
    body = {
        "rows": [
            {
                "row": row["row"],
                "employee_code": row["employee_code"],
                "amount": row["amount"],
                "remarks": row.get("remarks") or "",
                "period_month": row.get("period_month"),
                "voucher_date": row.get("voucher_date"),
                "voucher_group": row.get("voucher_group"),
                "selected": row.get("selected", True),
            }
            for row in rows
        ],
        "period_month": period_month,
        "status": "approved",
        "note": "Excel import",
        "allow_duplicate": allow_duplicate,
    }
    response = client.post("/v1/commissions/import/commit", headers=headers, json=body)
    assert response.status_code in (200, 201), response.text
    return response.json()


# --- Parser unit tests -------------------------------------------------------


def test_parse_commission_workbook_aliases_and_types() -> None:
    """Header aliases map to canonical fields; raw values keep their types."""
    payload = _workbook(
        [("EMP001", "1,250.5", "Sales", "09/2026", "21-09-2026", "A")],
        headers=("Emp Code", "Commission", "Note", "Month", "Date", "Batch"),
    )
    records = parse_commission_workbook(payload)
    assert len(records) == 1
    record = records[0]
    assert record["employee_code"] == "EMP001"
    assert record["amount"] == "1,250.5"
    assert record["remarks"] == "Sales"
    assert record["period_month"] == "09/2026"
    assert record["voucher_group"] == "A"
    assert record["_row"] == 2


def test_parse_commission_workbook_missing_required_column() -> None:
    """A workbook without the amount column is rejected with a clear error."""
    payload = _workbook([("EMP001",)], headers=("employee_code",))
    with pytest.raises(ValueError, match="Missing required columns: amount"):
        parse_commission_workbook(payload)


def test_parse_commission_workbook_empty() -> None:
    """An empty workbook raises a parse error."""
    workbook = Workbook()
    buffer = BytesIO()
    workbook.save(buffer)
    with pytest.raises(ValueError, match="empty"):
        parse_commission_workbook(buffer.getvalue())


def test_commission_template_builds_with_required_headers() -> None:
    """The downloadable template carries the required headers and samples."""
    content = build_import_template("commissions")
    workbook = load_workbook(BytesIO(content))
    sheet = workbook["Commissions"]
    headers = [cell.value for cell in sheet[1]]
    assert headers[:2] == ["employee_code", "amount"]
    assert "voucher_group" in headers
    assert sheet.max_row >= 3  # header + sample rows


# --- API flow -----------------------------------------------------------------


def test_import_preview_and_commit_groups_into_vouchers(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Rows sharing group+month become one voucher; totals and counts match."""
    emp_a = create_employee(client, admin_headers, full_name="Import A")
    emp_b = create_employee(client, admin_headers, full_name="Import B")
    payload = _workbook(
        [
            (emp_a["code"], 100.5, "g1", "2026-09", "2026-09-10", "A"),
            (emp_b["code"], "200.250", "g1 too", "2026-09", None, "A"),
            (emp_a["code"], 50, "other month", "2026-10", None, "A"),
        ]
    )
    preview = _preview(client, admin_headers, payload)
    assert preview["summary"] == {"total": 3, "ready": 3, "errors": 0, "warnings": 0, "vouchers": 2}
    rows = preview["rows"]
    assert all(row["severity"] == "READY" for row in rows)
    assert rows[0]["employee_name"] == "Import A"
    assert rows[0]["amount"] == "100.500"

    result = _commit(client, admin_headers, rows)
    assert result["committed"] is True
    assert result["imported"] == 3
    assert result["vouchers"] == 2
    assert len(result["voucher_nos"]) == 2

    vouchers = client.get(
        "/v1/commissions/vouchers?limit=50", headers=admin_headers
    ).json()
    by_month = {v["period_month"]: v for v in vouchers if v["voucher_no"] in result["voucher_nos"]}
    assert by_month["2026-09"]["line_count"] == 2
    assert Decimal(str(by_month["2026-09"]["total"])) == Decimal("300.750")
    assert by_month["2026-10"]["line_count"] == 1


def test_import_preview_flags_errors(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Unknown codes, bad amounts, in-file duplicates, bad months all flag ERROR."""
    emp = create_employee(client, admin_headers, full_name="Import Err")
    payload = _workbook(
        [
            ("NO_SUCH_CODE", 10, "", "2026-09", None, "A"),
            (emp["code"], -5, "negative", "2026-09", None, "A"),
            (emp["code"], 10, "dup1", "2026-09", None, "B"),
            (emp["code"], 20, "dup2 same group+month", "2026-09", None, "B"),
            (emp["code"], 10, "bad month", "not-a-month", None, "C"),
        ]
    )
    preview = _preview(client, admin_headers, payload)
    assert preview["summary"]["errors"] == 4
    messages = [row["message"] for row in preview["rows"]]
    assert "not found" in messages[0]
    assert "greater than zero" in messages[1]
    assert messages[2] == ""
    assert "twice in one voucher group" in messages[3]
    assert "YYYY-MM" in messages[4]


def test_import_commit_rejects_error_rows(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Commit re-validates server-side and refuses rows that fail validation."""
    payload = _workbook([("NO_SUCH_CODE", 10, "", "2026-09", None, "A")])
    preview = _preview(client, admin_headers, payload)
    response = client.post(
        "/v1/commissions/import/commit",
        headers=admin_headers,
        json={
            "rows": [
                {
                    "row": preview["rows"][0]["row"],
                    "employee_code": "NO_SUCH_CODE",
                    "amount": "10",
                    "selected": True,
                }
            ],
            "period_month": "2026-09",
        },
    )
    assert response.status_code in (400, 422), response.text


def test_import_commit_same_month_duplicate_warns_then_confirms(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Same-month existing lines block commit until allow_duplicate confirms."""
    emp = create_employee(client, admin_headers, full_name="Dup Month")
    first = _workbook([(emp["code"], 10, "first", "2026-11", None, "A")])
    first_rows = _preview(client, admin_headers, first, month="2026-11")["rows"]
    created = _commit(client, admin_headers, first_rows, period_month="2026-11")
    assert created["committed"] is True

    second = _workbook([(emp["code"], 15, "second", "2026-11", None, "B")])
    second_rows = _preview(client, admin_headers, second, month="2026-11")["rows"]
    assert second_rows[0]["duplicate_warning"] is True
    blocked = _commit(client, admin_headers, second_rows, period_month="2026-11")
    assert blocked["committed"] is False
    assert blocked["duplicate_warning"] is True
    confirmed = _commit(
        client, admin_headers, second_rows, allow_duplicate=True, period_month="2026-11"
    )
    assert confirmed["committed"] is True
    assert confirmed["imported"] == 1


def test_import_commits_rows_exactly_as_the_ui_sends_them(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """The import panel posts preview rows back unchanged (severity, message, name...)."""
    emp = create_employee(client, admin_headers, full_name="UI Shaped")
    payload = _workbook([(emp["code"], 25, "ui", "2026-10", None, "A")])
    rows = _preview(client, admin_headers, payload, month="2026-10")["rows"]
    response = client.post(
        "/v1/commissions/import/commit",
        headers=admin_headers,
        json={"rows": rows, "period_month": "2026-10", "status": "approved"},
    )
    assert response.status_code in (200, 201), response.text
    assert response.json()["imported"] == 1


def test_import_requires_write_role(
    client: TestClient, settings: Settings
) -> None:
    """Auditors (read-only role) cannot preview or commit imports."""
    token = issue_access_token(uuid4(), {"auditor"}, settings)
    auditor_headers = {"Authorization": f"Bearer {token}"}
    payload = _workbook([("EMP001", 10, "", "2026-09", None, "A")])
    preview = client.post(
        "/v1/commissions/import/preview",
        headers=auditor_headers,
        files={"file": ("commissions.xlsx", payload, XLSX_MIME)},
    )
    assert preview.status_code in (401, 403)
    commit = client.post(
        "/v1/commissions/import/commit",
        headers=auditor_headers,
        json={"rows": [{"row": 2, "employee_code": "EMP001", "amount": "10"}]},
    )
    assert commit.status_code in (401, 403)


def test_import_preview_bad_file_returns_clean_error(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """A non-workbook upload returns a 4xx DomainError, never a 500."""
    response = client.post(
        "/v1/commissions/import/preview",
        headers=admin_headers,
        files={"file": ("commissions.xlsx", b"not a workbook", XLSX_MIME)},
    )
    assert response.status_code in (400, 422), response.text


def test_import_excel_date_cells(client: TestClient, admin_headers: dict[str, str]) -> None:
    """Excel-native datetime cells parse into month/date fields."""
    emp = create_employee(client, admin_headers, full_name="Excel Dates")
    payload = _workbook(
        [(emp["code"], 42, "dates", datetime(2026, 12, 1), datetime(2026, 12, 5), "A")]
    )
    rows = _preview(client, admin_headers, payload, month="2026-12")["rows"]
    assert rows[0]["severity"] == "READY"
    assert rows[0]["period_month"] == "2026-12"
    assert rows[0]["voucher_date"] == "2026-12-05"
