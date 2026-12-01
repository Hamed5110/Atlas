# ruff: noqa: D103
"""Employee history shows who changed which field."""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from airfare_management.config import Settings
from airfare_management.infrastructure.security import issue_access_token
from tests.integration.test_employee_scenarios import FULL_FORM, _create, _update

pytestmark = pytest.mark.integration


def test_history_shows_the_renamed_fields(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    created = _create(client, admin_headers)
    assert created.status_code == 201, created.text
    employee = created.json()
    form = {**FULL_FORM, "full_name": "Renamed Person", "department": "Workshop"}
    updated = _update(client, admin_headers, employee, form)
    assert updated.status_code == 200, updated.text

    history = client.get(f"/v1/employees/{employee['id']}/history", headers=admin_headers)
    assert history.status_code == 200, history.text
    change = next(event for event in history.json()["events"] if event["action"] == "update")
    assert change["changes"]["full_name"]["old"].strip() == "Scenario Employee"
    assert change["changes"]["full_name"]["new"] == "Renamed Person"
    assert change["changes"]["department"]["new"] == "Workshop"
    assert "version" not in change["changes"]


def test_resave_records_only_the_field_that_moved(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    """The screen sends the whole form. History must keep the fields that actually moved."""
    created = _create(client, auth_headers)
    assert created.status_code == 201, created.text
    employee = created.json()
    same = _update(client, auth_headers, employee, FULL_FORM)
    assert same.status_code == 200, same.text
    quiet = client.get(f"/v1/employees/{employee['id']}/history", headers=auth_headers)
    assert quiet.status_code == 200, quiet.text
    updates = [event["action"] for event in quiet.json()["events"] if event["action"] == "update"]
    assert updates == []

    renamed = _update(
        client, auth_headers, same.json(), {**FULL_FORM, "department": "Workshop"}
    )
    assert renamed.status_code == 200, renamed.text
    history = client.get(f"/v1/employees/{employee['id']}/history", headers=auth_headers)
    change = next(event for event in history.json()["events"] if event["action"] == "update")
    assert set(change["changes"]) == {"department"}
    assert change["changes"]["department"] == {"old": "Finance", "new": "Workshop"}
    assert change["actor"] == "admin"
    created_event = next(event for event in history.json()["events"] if event["action"] == "insert")
    assert created_event["actor"] == "admin"
    assert created_event["changes"]["full_name"]["new"].strip() == "Scenario Employee"


def test_history_missing_employee_is_404(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    missing = client.get(f"/v1/employees/{uuid4()}/history", headers=admin_headers)
    assert missing.status_code == 404


def test_staff_cannot_read_employee_history(
    client: TestClient, admin_headers: dict[str, str], settings: Settings
) -> None:
    created = _create(client, admin_headers)
    assert created.status_code == 201, created.text
    token = issue_access_token(uuid4(), {"employee"}, settings)
    history = client.get(
        f"/v1/employees/{created.json()['id']}/history",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert history.status_code == 403
