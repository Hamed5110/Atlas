"""GET /v1/allocations/{ticket_id}/documents.pdf merges a ticket's documents into one PDF."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from airfare_management.api.main import DEFAULT_COMPANY_ID, create_app
from airfare_management.config import Settings
from airfare_management.infrastructure.security import issue_access_token

pytestmark = pytest.mark.integration


def _client(tmp_path: Path, roles: set[str]) -> tuple[TestClient, dict[str, str]]:
    settings = Settings(
        environment="test",
        database_url="sqlite+pysqlite:///:memory:",
        jwt_secret="a" * 32,
        jwt_issuer="airfare-tests",
        bootstrap_admin_password="StrongPassword!2026",
        attachment_root=str(tmp_path / "attachments"),
    )
    token = issue_access_token(uuid4(), roles, settings)
    return TestClient(create_app(settings)), {"Authorization": f"Bearer {token}"}


def _pdf(text: str) -> bytes:
    out = BytesIO()
    page = canvas.Canvas(out, pagesize=A4)
    page.drawString(72, 720, text)
    page.showPage()
    page.save()
    return out.getvalue()


def _png() -> bytes:
    out = BytesIO()
    Image.new("RGB", (300, 400), (20, 90, 160)).save(out, "PNG")
    return out.getvalue()


def _issue_ticket(client: TestClient, headers: dict[str, str]) -> str:
    employee = client.post(
        "/v1/employees",
        headers=headers,
        json={
            "code": "MERGE-01",
            "full_name": "Merge Docs",
            "company_id": DEFAULT_COMPANY_ID,
            "join_date": "2024-01-01",
            "custom_airfare_rate": "150",
            "max_entitlement_cap_rate": "150",
        },
    )
    assert employee.status_code == 201, employee.text
    issued = client.post(
        "/v1/allocations/issue",
        headers=headers,
        json={
            "employee_id": employee.json()["id"],
            "as_of_date": "2026-03-01",
            "requested_ticket_amount": "200",
            "origin_code": "BOM",
            "destination_code": "BLR",
            "excess_option": "SELF_PAID",
        },
    )
    assert issued.status_code == 201, issued.text
    return issued.json()["ticket_id"]


def _upload(
    client: TestClient, headers: dict[str, str], kind: str, ticket_id: str, file: tuple
) -> None:
    resp = client.post(
        f"/v1/attachments?entity_type={kind}&entity_id={ticket_id}",
        headers=headers,
        files={"file": file},
    )
    assert resp.status_code == 201, resp.text


def test_merged_pdf_has_slip_then_ticket_then_leave_documents(tmp_path: Path) -> None:
    """Upload order does not matter, removed uploads are left out, the slip comes first."""
    client, headers = _client(tmp_path, {"admin", "hr", "manager", "finance"})
    ticket_id = _issue_ticket(client, headers)
    _upload(client, headers, "leave_settlement", ticket_id, ("leave.png", _png(), "image/png"))
    eticket = ("eticket.pdf", _pdf("E-TICKET"), "application/pdf")
    _upload(client, headers, "ticket_receipt", ticket_id, eticket)
    # Re-upload supersedes the same-type original (soft-delete), and removing the
    # replacement does not resurrect it — so the e-ticket is attached once more.
    replaced = client.post(
        f"/v1/attachments?entity_type=ticket_receipt&entity_id={ticket_id}",
        headers=headers,
        files={"file": ("wrong.pdf", _pdf("WRONG UPLOAD"), "application/pdf")},
    )
    assert replaced.status_code == 201, replaced.text
    assert replaced.json()["superseded"] == 1
    removed_id = replaced.json()["id"]
    assert client.delete(f"/v1/attachments/{removed_id}", headers=headers).status_code == 204
    _upload(client, headers, "ticket_receipt", ticket_id, eticket)

    resp = client.get(f"/v1/allocations/{ticket_id}/documents.pdf", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("application/pdf")
    assert resp.headers["x-documents-merged"] == "3"
    assert resp.headers["x-documents-skipped"] == "0"
    assert 'filename="airfare-documents-MERGE-01.pdf"' in resp.headers["content-disposition"]

    reader = PdfReader(BytesIO(resp.content))
    titles = [item.title for item in reader.outline]
    assert titles == [
        "Allocation slip - airfare-allocation-MERGE-01.pdf",
        "Ticket document - eticket.pdf",
        "Leave settlement - leave.png",
    ]
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "E-TICKET" in text
    assert "WRONG UPLOAD" not in text
    assert "MERGE-01" in text


def test_unknown_ticket_is_404_and_auditor_cannot_merge(tmp_path: Path) -> None:
    """Same roles as printing the slip."""
    client, headers = _client(tmp_path, {"admin"})
    missing = client.get(f"/v1/allocations/{uuid4()}/documents.pdf", headers=headers)
    assert missing.status_code == 404
    auditor_client, auditor = _client(tmp_path, {"auditor"})
    denied = auditor_client.get(f"/v1/allocations/{uuid4()}/documents.pdf", headers=auditor)
    assert denied.status_code == 403
