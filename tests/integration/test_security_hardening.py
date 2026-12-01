"""Security hardening V&V — export role gate, upload size ceiling, exchange error report.

Contract note: ``GET /v1/opening-balances/export.xlsx`` is authenticated + ``scoped_employee_id``
(mirrors ``GET /v1/opening-balances``), not a separate OpenAPI artifact.
"""

from __future__ import annotations

import io
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from airfare_management.api.routers import employees as employees_router
from airfare_management.config import Settings
from airfare_management.infrastructure.security import issue_access_token
from tests.helpers import create_employee

pytestmark = pytest.mark.integration

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _token(settings: Settings, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_access_token(uuid4(), set(roles), settings)}"}


def test_employee_export_workbook_requires_admin_or_hr(
    client: TestClient, settings: Settings, admin_headers: dict[str, str]
) -> None:
    """The full PII workbook matches the import desk: admin/hr only."""
    assert client.get("/v1/employees/export.xlsx", headers=admin_headers).status_code == 200
    for roles in (("EMPLOYEE",), ("auditor",), ("manager",), ("finance",)):
        response = client.get("/v1/employees/export.xlsx", headers=_token(settings, *roles))
        assert response.status_code == 403, roles
        assert response.json()["code"] == "forbidden"


def test_exchange_error_report_is_role_gated(
    client: TestClient, settings: Settings, admin_headers: dict[str, str]
) -> None:
    """errors.xlsx follows the import role gate (it carries import preview data)."""
    rows = [{"severity": "ERROR", "message": "bad", "code": "X"}]
    ok = client.post(
        "/v1/exchange/lookups/errors.xlsx", headers=admin_headers, json={"rows": rows}
    )
    assert ok.status_code == 200
    # Auditor may export lookups but may not import → no error workbook either.
    auditor = _token(settings, "auditor")
    denied = client.post("/v1/exchange/lookups/errors.xlsx", headers=auditor, json={"rows": rows})
    assert denied.status_code == 403
    assert denied.json()["code"] == "forbidden"
    # Unknown dataset → 404, not an anonymous workbook.
    missing = client.post(
        "/v1/exchange/nope/errors.xlsx", headers=admin_headers, json={"rows": rows}
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "not_found"


def test_opening_balance_export_scoped_to_linked_employee(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Employees must not export org-wide opening balances via the workbook endpoint."""
    mine = create_employee(client, admin_headers, code="OBSCOPE1")
    other = create_employee(client, admin_headers, code="OBSCOPE2")
    for emp, days in ((mine, 11), (other, 22)):
        created = client.post(
            "/v1/opening-balances",
            headers=admin_headers,
            json={
                "employee_id": emp["id"],
                "balance_year": 2026,
                "opening_days": days,
                "paid_days": 0,
                "opening_amount": "100",
                "maximum_payout": "200",
            },
        )
        assert created.status_code == 201, created.text

    user = client.post(
        "/v1/users",
        headers=admin_headers,
        json={
            "username": "ob.export.scope",
            "password": "EmployeePass!2026",
            "display_name": "OB Export Scope",
            "roles": ["EMPLOYEE"],
            "employee_id": mine["id"],
        },
    )
    assert user.status_code == 201, user.text
    login = client.post(
        "/v1/auth/login",
        json={"username": "ob.export.scope", "password": "EmployeePass!2026"},
    )
    assert login.status_code == 200, login.text
    emp_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    exported = client.get("/v1/opening-balances/export.xlsx?balance_year=2026", headers=emp_headers)
    assert exported.status_code == 200, exported.text
    wb = load_workbook(io.BytesIO(exported.content))
    rows = list(wb.active.iter_rows(min_row=2, values_only=True))
    codes = {str(row[0]) for row in rows if row and row[0]}
    assert codes == {"OBSCOPE1"}

    staff = client.get("/v1/opening-balances/export.xlsx?balance_year=2026", headers=admin_headers)
    assert staff.status_code == 200
    wb_staff = load_workbook(io.BytesIO(staff.content))
    staff_codes = {
        str(row[0]) for row in wb_staff.active.iter_rows(min_row=2, values_only=True) if row and row[0]
    }
    assert {"OBSCOPE1", "OBSCOPE2"} <= staff_codes


def test_employee_workbook_uploads_enforce_size_ceiling(
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Import, preview and department-sync reject oversize workbooks before parsing."""
    monkeypatch.setattr(employees_router, "MAX_FILE_BYTES", 64)
    payload = b"x" * 1024  # declared + actual size above the patched 64-byte ceiling
    for path in (
        "/v1/employees/import/preview",
        "/v1/employees/import?dry_run=true",
        "/v1/employees/department-sync",
    ):
        response = client.post(
            path,
            headers=admin_headers,
            files={"file": ("big.xlsx", payload, _XLSX)},
        )
        assert response.status_code == 422, path
        assert response.json()["code"] == "file_too_large", path
