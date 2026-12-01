"""Attachments that the on-screen viewer previews: verified type, nosniff, safe removal."""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from airfare_management.config import Settings
from tests.helpers import create_employee, create_ticket

pytestmark = pytest.mark.integration

PDF = b"%PDF-1.4 ticket copy"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _upload(
    client: TestClient, headers: dict[str, str], entity_type: str, entity_id: str, file: tuple
) -> Response:
    return client.post(
        f"/v1/attachments?entity_type={entity_type}&entity_id={entity_id}",
        headers=headers,
        files={"file": file},
    )


def _ticket_id(client: TestClient, headers: dict[str, str]) -> str:
    employee = create_employee(client, headers)
    ticket = create_ticket(client, headers, str(employee["id"]))
    return str(ticket["id"])


def test_attachment_list_and_meta_respect_employee_ticket_scope(
    client: TestClient, admin_headers: dict[str, str], settings: Settings
) -> None:
    """ESS-linked employees cannot enumerate another traveller's ticket attachments."""
    owner = create_employee(client, admin_headers, code="ATTOWN")
    stranger = create_employee(client, admin_headers, code="ATTOTHER")
    ticket = create_ticket(client, admin_headers, str(owner["id"]))
    created = _upload(
        client,
        admin_headers,
        "ticket_receipt",
        str(ticket["id"]),
        ("receipt.pdf", PDF, "application/pdf"),
    )
    assert created.status_code == 201, created.text
    attachment_id = created.json()["id"]

    user = client.post(
        "/v1/users",
        headers=admin_headers,
        json={
            "username": "att.scope.user",
            "password": "EmployeePass!2026",
            "display_name": "Attachment Scope",
            "roles": ["EMPLOYEE"],
            "employee_id": stranger["id"],
        },
    )
    assert user.status_code == 201, user.text
    login = client.post(
        "/v1/auth/login",
        json={"username": "att.scope.user", "password": "EmployeePass!2026"},
    )
    assert login.status_code == 200, login.text
    emp_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    denied_list = client.get(
        f"/v1/attachments?entity_id={ticket['id']}", headers=emp_headers
    )
    assert denied_list.status_code == 403
    assert denied_list.json()["code"] == "forbidden"

    denied_meta = client.get(f"/v1/attachments/{attachment_id}", headers=emp_headers)
    assert denied_meta.status_code == 403
    assert denied_meta.json()["code"] == "forbidden"


def test_declared_type_must_match_file_signature(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """An HTML file sent as application/pdf is refused; a real PNG is stored."""
    ticket_id = _ticket_id(client, admin_headers)
    disguised = _upload(
        client,
        admin_headers,
        "ticket_receipt",
        ticket_id,
        ("ticket.pdf", b"<html><script>alert(1)</script></html>", "application/pdf"),
    )
    assert disguised.status_code == 422
    assert disguised.json()["code"] == "invalid_content_type"
    image = _upload(
        client, admin_headers, "leave_settlement", ticket_id, ("leave.png", PNG, "image/png")
    )
    assert image.status_code == 201, image.text


def test_content_is_served_with_nosniff(client: TestClient, admin_headers: dict[str, str]) -> None:
    """The viewer fetches bytes that the browser must not re-sniff into another type."""
    created = _upload(
        client,
        admin_headers,
        "ticket_receipt",
        _ticket_id(client, admin_headers),
        ("t.pdf", PDF, "application/pdf"),
    ).json()
    content = client.get(f"/v1/attachments/{created['id']}/content", headers=admin_headers)
    assert content.status_code == 200
    assert content.headers["x-content-type-options"] == "nosniff"
    assert content.headers["content-type"].startswith("application/pdf")
    assert content.content == PDF


def test_upload_requires_an_existing_ticket(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """IDOR guard: uploads against a random entity id are refused, not orphaned."""
    response = _upload(
        client,
        admin_headers,
        "ticket_receipt",
        str(uuid4()),
        ("t.pdf", PDF, "application/pdf"),
    )
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_content_download_checks_the_linked_ticket(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """IDOR guard: bytes for an attachment whose ticket does not exist stay hidden."""
    from airfare_management.infrastructure.schema import AttachmentRow

    ghost_entity = str(uuid4())
    factory = client.app.state.session_factory
    with factory() as session:
        row = AttachmentRow(
            entity_type="ticket_receipt",
            entity_id=ghost_entity,
            original_name="ghost.pdf",
            content_type="application/pdf",
            size_bytes=len(PDF),
            sha256="b" * 64,
            storage_key=f"test-ghost-{ghost_entity}",
            content=PDF,
            scan_status="pending",
        )
        session.add(row)
        session.commit()
        attachment_id = row.id

    content = client.get(f"/v1/attachments/{attachment_id}/content", headers=admin_headers)
    assert content.status_code == 404
    assert content.json()["code"] == "not_found"


def test_uploaded_document_can_be_removed_but_generated_slip_cannot(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Wrong uploads can be removed from a ticket; the generated A4 slip is protected."""
    ticket_id = _ticket_id(client, admin_headers)
    receipt = _upload(
        client, admin_headers, "ticket_receipt", ticket_id, ("t.pdf", PDF, "application/pdf")
    ).json()
    # System A4 slips cannot be forged via POST — insert like the issue path does.
    forged = _upload(
        client, admin_headers, "ticket", ticket_id, ("a4.pdf", PDF, "application/pdf")
    )
    assert forged.status_code == 422
    assert forged.json()["code"] == "invalid_entity_type"

    from airfare_management.infrastructure.schema import AttachmentRow

    factory = client.app.state.session_factory
    with factory() as session:
        slip_row = AttachmentRow(
            entity_type="ticket",
            entity_id=ticket_id,
            original_name="a4.pdf",
            content_type="application/pdf",
            size_bytes=len(PDF),
            sha256="a" * 64,
            storage_key=f"test-slip-{ticket_id}",
            content=PDF,
            scan_status="pending",
        )
        session.add(slip_row)
        session.commit()
        slip_id = slip_row.id

    removed = client.delete(f"/v1/attachments/{receipt['id']}", headers=admin_headers)
    assert removed.status_code == 204
    listed = client.get(f"/v1/attachments?entity_id={ticket_id}", headers=admin_headers).json()
    assert [row["id"] for row in listed] == [slip_id]
    assert (
        client.delete(f"/v1/attachments/{receipt['id']}", headers=admin_headers).status_code == 404
    )

    protected = client.delete(f"/v1/attachments/{slip_id}", headers=admin_headers)
    assert protected.status_code == 422
    assert protected.json()["code"] == "attachment_protected"
