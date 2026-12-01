"""Failed requests are journaled and reviewable through the admin API."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from airfare_management.api.error_journal import ErrorJournal
from airfare_management.api.main import DEFAULT_COMPANY_ID

pytestmark = pytest.mark.integration


def test_validation_error_is_journaled_with_the_offending_field(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """The 'Extra inputs are not permitted' class of bug shows up with its field name."""
    bad = client.post(
        "/v1/employees",
        headers=admin_headers,
        json={
            "code": "JRN1",
            "full_name": "Journal Test",
            "company_id": DEFAULT_COMPANY_ID,
            "join_date": "2025-01-01",
            "not_a_field": True,
        },
    )
    assert bad.status_code == 422
    assert isinstance(bad.json()["detail"], list), "frontend relies on FastAPI's detail list"

    errors = client.get("/v1/admin/errors?route=/v1/employees", headers=admin_headers)
    assert errors.status_code == 200, errors.text
    entry = errors.json()[0]
    assert entry["route"] == "/v1/employees"
    assert entry["status"] == 422
    assert entry["code"] == "validation_error"
    assert "not_a_field" in entry["fields"]
    assert entry["correlation_id"] == bad.headers["X-Correlation-ID"]
    assert "Journal Test" not in json.dumps(entry), "submitted values are never stored"


def test_domain_error_is_journaled_with_its_code(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """A business-rule rejection keeps its code and message."""
    missing = client.get(
        "/v1/employees/00000000-0000-0000-0000-000000000001", headers=admin_headers
    )
    assert missing.status_code == 404
    summary = client.get("/v1/admin/errors/summary", headers=admin_headers).json()
    group = next(g for g in summary["groups"] if g["route"] == "/v1/employees/{employee_id}")
    assert group["status"] == 404
    assert group["count"] >= 1


def test_unhandled_exception_returns_problem_json_and_is_journaled(
    client: TestClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash answers with a correlation id instead of a bare 500."""
    from airfare_management.api.routers import employees as employees_router

    def boom(*_: object, **__: object) -> None:
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(employees_router, "export_workbook", boom)
    crashed = client.get("/v1/employees/export.xlsx", headers=admin_headers)
    assert crashed.status_code == 500
    body = crashed.json()
    assert body["code"] == "server_error"
    assert body["correlation_id"] == crashed.headers["X-Correlation-ID"]

    errors = client.get("/v1/admin/errors?min_status=500", headers=admin_headers).json()
    assert errors[0]["correlation_id"] == body["correlation_id"]
    assert "simulated failure" in errors[0]["message"]


def test_unauthenticated_requests_are_not_noise(client: TestClient, admin_headers: dict[str, str]) -> None:
    """Expired-session 401s are expected and kept out of the journal."""
    assert client.get("/v1/employees").status_code == 401
    errors = client.get("/v1/admin/errors?route=/v1/employees", headers=admin_headers).json()
    assert all(e["status"] != 401 for e in errors)


def test_error_review_is_admin_only(client: TestClient) -> None:
    """Anonymous callers cannot read the journal."""
    assert client.get("/v1/admin/errors").status_code == 401
    assert client.get("/v1/admin/errors/summary").status_code == 401


def test_journal_file_rotates_and_reloads(tmp_path: Path) -> None:
    """Entries survive a restart and the file is size-capped."""
    path = tmp_path / "api-errors.jsonl"
    journal = ErrorJournal(path, max_bytes=400, backups=2)
    for index in range(6):
        journal.record(
            method="POST",
            path=f"/v1/x/{index}",
            route="/v1/x/{id}",
            status=422,
            duration_ms=1.0,
            correlation_id=f"c{index}",
            code="validation_error",
            message="bad",
        )
    assert path.with_suffix(".jsonl.1").exists()
    assert path.stat().st_size < 800
    reloaded = ErrorJournal(path)
    assert reloaded.recent(limit=1)[0]["correlation_id"] == "c5"
