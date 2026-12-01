"""Smart Department + Emp. Department sync from the Focus Soft master workbook."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import Workbook

from tests.helpers import create_employee, ensure_company


def _dept_workbook(rows: list[tuple[str, str, str, str]]) -> bytes:
    """ATLAS-style Employee Information sheet: (code, name, department, emp_department)."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws["F1"] = "ATLAS ALUMINUM W.L.L. "
    headers = [
        "Code",
        "Name",
        "Date of Joining[General]",
        "Department[General]",
        "Emp Department[General]",
        "Company[General]",
    ]
    for col, header in enumerate(headers, start=1):
        ws.cell(6, col, header)
    for offset, (code, name, dept, emp_dept) in enumerate(rows, start=7):
        ws.cell(offset, 1, code)
        ws.cell(offset, 2, name)
        ws.cell(offset, 3, datetime(2020, 1, 15))
        ws.cell(offset, 4, dept)
        ws.cell(offset, 5, emp_dept)
        ws.cell(offset, 6, "ATLAS ALUMINUM")
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def _sync(client: TestClient, headers: dict[str, str], workbook: bytes, *, apply: bool) -> dict:
    response = client.post(
        f"/v1/employees/department-sync?apply={'true' if apply else 'false'}",
        headers=headers,
        files={
            "file": (
                "master.xlsx",
                workbook,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_department_sync_dry_run_then_apply_and_idempotent(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    company_id = ensure_company(client, admin_headers)
    known = create_employee(
        client,
        admin_headers,
        company_id=company_id,
        code="D001",
        full_name="Sync Known",
        department="Old Dept",
    )
    create_employee(
        client, admin_headers, company_id=company_id, code="D002", full_name="Not In Excel"
    )
    workbook = _dept_workbook(
        [
            ("D001", "Sync Known", "Production Department", "Atlas Transfer 2"),
            ("D999", "Ghost Person", "Finance Department", "Atlas Transfer 1"),
        ]
    )

    dry = _sync(client, headers=admin_headers, workbook=workbook, apply=False)
    assert dry["dry_run"] is True
    assert dry["summary"]["excel_rows"] == 2
    assert dry["summary"]["employees_matched"] == 1
    assert dry["summary"]["employees_updated"] == 1
    assert dry["summary"]["skipped_unknown_codes"] == 1
    assert dry["skipped_unknown"] == [{"code": "D999", "name": "Ghost Person"}]
    assert {row["code"] for row in dry["not_in_excel_employees"]} >= {"D002"}
    # Dry-run changes nothing.
    before = client.get(f"/v1/employees/{known['id']}", headers=admin_headers).json()
    assert before["department"] == "Old Dept"
    assert before["emp_department"] == ""

    applied = _sync(client, headers=admin_headers, workbook=workbook, apply=True)
    assert applied["applied"] is True
    assert applied["summary"]["employees_updated"] == 1
    assert applied["summary"]["lookups_created"] >= 2  # dept + emp dept values
    assert any(
        item["lookup_type"] == "emp_departments" and item["action"] == "INSERT"
        for item in applied["lookups"]
    )

    after = client.get(f"/v1/employees/{known['id']}", headers=admin_headers).json()
    assert after["department"] == "Production Department"
    assert after["emp_department"] == "Atlas Transfer 2"

    # Lookups Master exposes both lists.
    emp_departments = client.get("/v1/lookups/emp_departments", headers=admin_headers).json()
    assert {item["name"] for item in emp_departments} >= {"Atlas Transfer 2"}
    departments = client.get("/v1/lookups/departments", headers=admin_headers).json()
    assert {item["name"] for item in departments} >= {"Production Department"}

    # Not-in-excel employee untouched.
    other = client.get("/v1/employees?search=D002", headers=admin_headers).json()
    assert other and other[0]["department"] == ""

    # Re-run: everything already aligned → no updates, no new lookups.
    again = _sync(client, headers=admin_headers, workbook=workbook, apply=True)
    assert again["summary"]["employees_updated"] == 0
    assert again["summary"]["employees_unchanged"] == 1
    assert again["summary"]["lookups_created"] == 0
    assert again["summary"]["lookups_updated"] == 0


def test_department_sync_deactivates_orphan_lookups(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    company_id = ensure_company(client, admin_headers)
    create_employee(client, admin_headers, company_id=company_id, code="D100", full_name="Anchor")
    # Seed an orphan department lookup that the workbook will not mention.
    created = client.post(
        "/v1/lookups/departments",
        headers=admin_headers,
        json={"code": "LEGACY", "name": "Legacy Dept", "active": True},
    )
    assert created.status_code == 201, created.text

    workbook = _dept_workbook(
        [("D100", "Anchor", "Production Department", "Atlas Transfer 1")]
    )
    applied = _sync(client, headers=admin_headers, workbook=workbook, apply=True)
    assert applied["summary"]["lookups_deactivated"] >= 1
    assert any(
        item["lookup_type"] == "departments"
        and item["code"] == "LEGACY"
        and item["action"] == "DEACTIVATE"
        for item in applied["lookups"]
    )
    departments = client.get("/v1/lookups/departments", headers=admin_headers).json()
    legacy = next(item for item in departments if item["code"] == "LEGACY")
    assert legacy["active"] is False

    # Deactivated orphans stay deactivated on re-run (no flapping, no duplicates).
    again = _sync(client, headers=admin_headers, workbook=workbook, apply=True)
    assert again["summary"]["lookups_deactivated"] == 0


def test_department_sync_matches_codes_ignoring_leading_zeros(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    company_id = ensure_company(client, admin_headers)
    known = create_employee(
        client, admin_headers, company_id=company_id, code="0042", full_name="Zero Pad"
    )
    workbook = _dept_workbook([("42", "Zero Pad", "IT Department", "Nepton Transfer 1")])
    applied = _sync(client, headers=admin_headers, workbook=workbook, apply=True)
    assert applied["summary"]["employees_matched"] == 1
    assert applied["summary"]["skipped_unknown_codes"] == 0
    after = client.get(f"/v1/employees/{known['id']}", headers=admin_headers).json()
    assert after["department"] == "IT Department"
    assert after["emp_department"] == "Nepton Transfer 1"


def _dept_workbook_with_designation(rows: list[tuple[str, str, str, str, str]]) -> bytes:
    """Same master workbook plus a Designation column the sync must ignore."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws["F1"] = "ATLAS ALUMINUM W.L.L. "
    headers = [
        "Code",
        "Name",
        "Date of Joining[General]",
        "Department[General]",
        "Emp Department[General]",
        "Designation[General]",
    ]
    for col, header in enumerate(headers, start=1):
        ws.cell(6, col, header)
    for offset, (code, name, dept, emp_dept, designation) in enumerate(rows, start=7):
        ws.cell(offset, 1, code)
        ws.cell(offset, 2, name)
        ws.cell(offset, 3, datetime(2020, 1, 15))
        ws.cell(offset, 4, dept)
        ws.cell(offset, 5, emp_dept)
        ws.cell(offset, 6, designation)
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def test_department_sync_never_touches_other_lookup_types(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Scope guard: only departments + emp_departments are planned/applied."""
    company_id = ensure_company(client, admin_headers)
    create_employee(client, admin_headers, company_id=company_id, code="D200", full_name="Scoped")
    workbook = _dept_workbook_with_designation(
        [("D200", "Scoped", "Scoped Dept", "Scoped Transfer", "Syncscope Designation")]
    )

    applied = _sync(client, headers=admin_headers, workbook=workbook, apply=True)
    assert applied["applied"] is True
    assert {item["lookup_type"] for item in applied["lookups"]} <= {
        "departments",
        "emp_departments",
    }
    designations = client.get("/v1/lookups/designations", headers=admin_headers).json()
    assert "Syncscope Designation" not in {item["name"] for item in designations}
    # The two scoped types still landed.
    assert {item["name"] for item in client.get("/v1/lookups/departments", headers=admin_headers).json()} >= {"Scoped Dept"}
    assert {
        item["name"]
        for item in client.get("/v1/lookups/emp_departments", headers=admin_headers).json()
    } >= {"Scoped Transfer"}
