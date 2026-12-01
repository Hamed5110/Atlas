"""Export -> re-import round trips, template uploads and exports without other coverage."""

from __future__ import annotations

from datetime import date
from io import BytesIO
from typing import get_args

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from airfare_management.api.main import DEFAULT_COMPANY_ID, TemplateName
from tests.helpers import create_employee

pytestmark = pytest.mark.integration

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_PREVIEW_PATHS = {
    "employees": "/v1/employees/import/preview",
    "opening-balances": "/v1/opening-balances/import/preview",
    "commissions": "/v1/commissions/import/preview",
}


def _preview(client: TestClient, headers: dict[str, str], path: str, data: bytes) -> dict:
    response = client.post(path, headers=headers, files={"file": ("upload.xlsx", data, _XLSX)})
    assert response.status_code == 200, response.text
    return response.json()


def _sheet_rows(data: bytes) -> list[tuple]:
    sheet = load_workbook(BytesIO(data), read_only=True).active
    assert sheet is not None
    return list(sheet.iter_rows(values_only=True))


def test_employee_export_reimports_as_clean_updates(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    employee = create_employee(
        client,
        admin_headers,
        department="FIN",
        branch="HQ",
        email="round.trip@example.com",
        designation="Accountant",
    )
    exported = client.get("/v1/employees/export.xlsx", headers=admin_headers)
    assert exported.status_code == 200
    assert exported.headers["content-type"] == _XLSX

    body = _preview(client, admin_headers, "/v1/employees/import/preview", exported.content)
    mine = [row for row in body["rows"] if row.get("code") == employee["code"]]
    assert len(mine) == 1, body["rows"]
    assert mine[0]["severity"] == "READY", mine[0]
    assert mine[0]["action"] == "UPDATE"
    errors = [row for row in body["rows"] if row["severity"] == "ERROR"]
    assert not errors, errors

    commit = client.post(
        "/v1/employees/import/commit", headers=admin_headers, json={"rows": mine}
    )
    assert commit.status_code == 200, commit.text
    assert commit.json()["updated"] == 1

    after = client.get(f"/v1/employees/{employee['id']}", headers=admin_headers).json()
    for field in ("full_name", "department", "branch", "email", "designation", "join_date"):
        assert after[field] == employee[field], field


def test_opening_balance_export_reimports_and_commits_unchanged(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    employee = create_employee(client, admin_headers)
    created = client.post(
        "/v1/opening-balances",
        headers=admin_headers,
        json={
            "employee_id": employee["id"],
            "balance_year": 2026,
            "opening_days": "12.5",
            "paid_days": "2",
            "opening_amount": "31.25",
            "maximum_payout": "150",
        },
    )
    assert created.status_code == 201, created.text

    exported = client.get(
        "/v1/opening-balances/export.xlsx?balance_year=2026", headers=admin_headers
    )
    assert exported.status_code == 200
    header, *data = _sheet_rows(exported.content)
    assert header[:2] == ("employee_code", "balance_year")
    assert any(row[0] == employee["code"] for row in data)

    body = _preview(
        client, admin_headers, "/v1/opening-balances/import/preview", exported.content
    )
    mine = [row for row in body["rows"] if row.get("employee_code") == employee["code"]]
    assert len(mine) == 1, body["rows"]
    assert mine[0]["severity"] == "READY", mine[0]

    commit = client.post(
        "/v1/opening-balances/import/commit", headers=admin_headers, json={"rows": mine}
    )
    assert commit.status_code == 200, commit.text

    listed = client.get("/v1/opening-balances?limit=500", headers=admin_headers).json()
    rows = [item for item in listed if item["employee_id"] == employee["id"]]
    assert len(rows) == 1, "re-import must update, not duplicate"
    assert float(rows[0]["opening_days"]) == 12.5
    assert float(rows[0]["paid_days"]) == 2


@pytest.mark.parametrize("name", get_args(TemplateName))
def test_every_template_downloads_as_a_workbook(
    client: TestClient, admin_headers: dict[str, str], name: str
) -> None:
    response = client.get(f"/v1/templates/{name}.xlsx", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.content[:2] == b"PK"
    header = _sheet_rows(response.content)[0]
    assert any(cell for cell in header), f"{name} template has an empty header row"


@pytest.mark.parametrize("name", sorted(_PREVIEW_PATHS))
def test_uploading_the_blank_template_previews_without_server_error(
    client: TestClient, admin_headers: dict[str, str], name: str
) -> None:
    template = client.get(f"/v1/templates/{name}.xlsx", headers=admin_headers)
    assert template.status_code == 200
    response = client.post(
        _PREVIEW_PATHS[name],
        headers=admin_headers,
        files={"file": (f"{name}.xlsx", template.content, _XLSX)},
    )
    assert response.status_code in (200, 422), response.text
    if response.status_code == 422:
        assert response.json().get("code"), response.text


def test_template_requires_login(client: TestClient) -> None:
    assert client.get("/v1/templates/employees.xlsx").status_code == 401


@pytest.mark.parametrize("fmt,magic", [("xlsx", b"PK"), ("pdf", b"%PDF")])
def test_time_tracking_report_exports(
    client: TestClient, admin_headers: dict[str, str], fmt: str, magic: bytes
) -> None:
    today = date.today().isoformat()
    response = client.get(
        f"/v1/time-tracking/report.{fmt}",
        headers=admin_headers,
        params={"company_id": DEFAULT_COMPANY_ID, "date_from": today, "date_to": today},
    )
    assert response.status_code == 200, response.text
    assert response.content.startswith(magic)


def test_crystal_export_without_configuration_is_a_clean_error(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    response = client.post(
        "/v1/crystal/export.pdf", headers=admin_headers, json={"report_id": "1"}
    )
    assert response.status_code < 500, response.text
    assert response.json()["code"] in {"crystal_not_configured", "validation_error"}


def test_payroll_export_rejects_a_blank_run_id(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """The export itself needs the MSSQL entitlement ledger; only validation runs here."""
    blank = client.post(
        "/v1/entitlement/export-payroll",
        headers=admin_headers,
        json={"fiscal_year": 2026, "payroll_run_id": ""},
    )
    assert blank.status_code == 422
