"""Focus Soft Company column must resolve so employee updates apply."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
from uuid import uuid4

from openpyxl import Workbook
from fastapi.testclient import TestClient

from airfare_management.api.main import _company_label_key
from airfare_management.company_ids import DEFAULT_COMPANY_ID
from airfare_management.infrastructure.documents import parse_employee_workbook
from tests.helpers import create_employee, ensure_company


def test_company_label_key_strips_legal_suffix() -> None:
    assert _company_label_key("ATLAS ALUMINUM") == _company_label_key("Atlas Aluminum W.L.L.")


def _atlas_style_workbook(*, company_name: str, code: str = "E100") -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws["F1"] = "ATLAS ALUMINUM W.L.L. "
    headers = [
        "Code",
        "Name",
        "Date of Joining[General]",
        "Nationality[Personal Information]",
        "Department[General]",
        "Designation [General]",
        "Emp Department[General]",
        "Company[General]",
        "Pay Group[General]",
        "Sub Section[General]",
    ]
    for col, header in enumerate(headers, start=1):
        ws.cell(6, col, header)
    ws.cell(7, 1, code)
    ws.cell(7, 2, "Import Test Person")
    ws.cell(7, 3, datetime(2020, 1, 15))
    ws.cell(7, 4, "INDIAN")
    ws.cell(7, 5, "Production Department")
    ws.cell(7, 6, "Assembler")
    ws.cell(7, 7, "Atlas Transfer 2")
    ws.cell(7, 8, company_name)
    ws.cell(7, 9, "New Worker Paygroup")
    ws.cell(7, 10, "ATLAS-FACTORY")
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def test_parse_keeps_department_and_emp_department_separate() -> None:
    rows = parse_employee_workbook(_atlas_style_workbook(company_name="ATLAS ALUMINUM"))
    assert len(rows) == 1
    assert rows[0]["department"] == "Production Department"
    # Focus Soft "Emp Department" is now a first-class field, not Branch.
    assert rows[0]["emp_department"] == "Atlas Transfer 2"
    assert "branch" not in rows[0]
    assert rows[0]["company_id"] == "ATLAS ALUMINUM"


def test_import_resolves_company_name_and_updates(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    company_id = ensure_company(client, admin_headers)
    # Rename default/sole company to Atlas Aluminum so Focus Soft label resolves.
    with client.app.state.session_factory() as session:
        from airfare_management.infrastructure.schema import CompanyRow

        company = session.get(CompanyRow, company_id)
        assert company is not None
        company.name = "Atlas Aluminum"
        session.commit()

    code = f"FN{uuid4().hex[:4].upper()}"
    existing = create_employee(
        client, admin_headers, company_id=company_id, code=code, full_name="Before Import"
    )
    workbook = _atlas_style_workbook(company_name="ATLAS ALUMINUM", code=code)
    preview = client.post(
        "/v1/employees/import/preview",
        headers=admin_headers,
        files={
            "file": (
                "atlas.xlsx",
                workbook,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["rows"][0]["severity"] == "READY"
    assert body["rows"][0]["action"] == "UPDATE"
    assert body["rows"][0]["company_id"] in {company_id, DEFAULT_COMPANY_ID}
    assert any(item["action"] == "INSERT" for item in body["lookups"])

    commit = client.post(
        "/v1/employees/import/commit",
        headers=admin_headers,
        json={"rows": [{**body["rows"][0], "selected": True, "company_id": "ATLAS ALUMINUM"}]},
    )
    assert commit.status_code == 200, commit.text
    assert commit.json()["updated"] == 1
    assert commit.json()["lookups_created"] >= 1
    # Emp Department upserts its own lookup list alongside Department.
    assert any(
        item["lookup_type"] == "emp_departments" and item["action"] == "INSERT"
        for item in commit.json()["lookups"]
    )

    refreshed = client.get(f"/v1/employees/{existing['id']}", headers=admin_headers)
    assert refreshed.status_code == 200
    assert refreshed.json()["full_name"] == "Import Test Person"
    # Lookup-backed display names are stored, not slug codes.
    assert refreshed.json()["department"] == "Production Department"
    assert refreshed.json()["emp_department"] == "Atlas Transfer 2"
