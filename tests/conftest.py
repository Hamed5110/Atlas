"""Shared pytest fixtures for unit and integration tests."""

from __future__ import annotations

from collections.abc import Generator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from airfare_management.api.main import DEFAULT_COMPANY_ID, create_app
from airfare_management.config import Settings
from airfare_management.infrastructure.security import issue_access_token


@pytest.fixture(autouse=True)
def _offline_web_research(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never reach the internet; a test that needs research results patches them itself."""
    from airfare_management.ai_agent import web_research

    monkeypatch.setattr(
        web_research,
        "research_online",
        lambda query, **_: {"ok": False, "query": query, "summary": "", "citations": []},
    )


@pytest.fixture(autouse=True)
def _allow_ephemeral_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every pytest DB is an ephemeral :memory: SQLite — the one-DB policy's sanctioned exception.

    Several integration modules build their own ``Settings``/``create_session_factory``
    without the ``settings`` fixture, so the waiver must apply suite-wide, not per-fixture.
    """
    monkeypatch.setenv("AIRFARE_ALLOW_SQLITE_MEMORY", "1")


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Ephemeral in-memory fixtures only — not a second persistent database."""
    monkeypatch.setenv("AIRFARE_ALLOW_SQLITE_MEMORY", "1")
    monkeypatch.setenv("AIRFARE_DATABASE_URL", "sqlite+pysqlite:///:memory:")
    monkeypatch.setenv("AIRFARE_ENVIRONMENT", "test")
    return Settings(
        environment="test",
        database_url="sqlite+pysqlite:///:memory:",
        jwt_secret="t" * 32,
        bootstrap_admin_password="StrongPassword!2026",
        attachment_root="./var/test-pyramid-attachments",
    )


@pytest.fixture
def client(settings: Settings) -> Generator[TestClient, None, None]:
    """FastAPI test client backed by SQLite in memory."""
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def auth_headers(client: TestClient) -> dict[str, str]:
    """Bearer token from the bootstrap admin login flow."""
    response = client.post(
        "/v1/auth/login",
        json={"username": "admin", "password": "StrongPassword!2026"},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def admin_headers(settings: Settings) -> dict[str, str]:
    """Pre-issued admin token without exercising login."""
    token = issue_access_token(uuid4(), {"admin", "hr", "manager", "finance"}, settings)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def finance_headers(settings: Settings) -> dict[str, str]:
    """Canonical FINANCE_MANAGER token — production role code, not lowercase alias."""
    token = issue_access_token(uuid4(), {"FINANCE_MANAGER"}, settings)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def employee_headers(settings: Settings) -> dict[str, str]:
    """Employee-only token — must be denied on staff desks."""
    token = issue_access_token(uuid4(), {"EMPLOYEE"}, settings)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client_and_headers(
    client: TestClient, admin_headers: dict[str, str]
) -> tuple[TestClient, dict[str, str]]:
    """Pair client with admin authorization headers."""
    return client, admin_headers
