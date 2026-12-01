"""Employee add / edit / update scenarios driven by the exact payloads the Employees screen sends."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from tests.helpers import ensure_company

pytestmark = pytest.mark.integration

FULL_FORM: dict[str, Any] = {
    "full_name": "  Scenario Employee  ",
    "arabic_name": "موظف السيناريو",
    "join_date": "2024-03-01",
    "department": "Finance",
    "branch": "HQ",
    "pay_group": "Staff",
    "repair_center": "RC1",
    "designation": "Accountant",
    "nationality": "Indian",
    "origin_country": "India",
    "passport_no": "P7654321",
    "passport_expiry": "2030-01-31",
    "cpr_no": "880112345",
    "visa_no": "V-123",
    "visa_expiry": "2027-06-30",
    "date_of_birth": "1988-01-12",
    "gender": "Male",
    "sub_section": "AP",
    "grade": "G4",
    "reporting_officer_id": "Finance Manager",
    "whatsapp_mobile": "97333334444",
    "contract_type": "Limited",
    "employment_status": "active",
    "monthly_salary": "650.5",
    "probation_end_date": "2024-06-01",
    "airline_sector": "COK",
    "travel_class": "Economy",
    "last_airticket_date": "2025-12-15",
    "email": "scenario@example.com",
    "custom_airfare_rate": "",
    "max_entitlement_cap_rate": "",
    "active": True,
}

_DATES = {
    "passport_expiry",
    "visa_expiry",
    "date_of_birth",
    "probation_end_date",
    "last_airticket_date",
}
_NUMBERS = {"monthly_salary", "custom_airfare_rate", "max_entitlement_cap_rate"}


def ui_payload(form: dict[str, Any]) -> dict[str, Any]:
    """Mirror ``save()`` in app/(app)/employees/page.tsx."""
    body: dict[str, Any] = {}
    for key, value in form.items():
        if key == "active":
            body[key] = value
        elif key == "join_date":
            body[key] = value
        elif key in _DATES:
            body[key] = value.strip() or None
        elif key in _NUMBERS:
            body[key] = float(value) if value.strip() else None
        elif key in {"email", "reporting_officer_id"}:
            body[key] = value.strip() or None
        elif key == "employment_status":
            body[key] = value.strip() or "active"
        else:
            body[key] = value.strip()
    return body


def _create(client: TestClient, headers: dict[str, str], **overrides: Any) -> Any:
    form = {**FULL_FORM, **overrides.pop("form", {})}
    payload = {
        **ui_payload(form),
        "code": overrides.pop("code", f"SC{uuid4().hex[:6].upper()}"),
        "company_id": ensure_company(client, headers),
    }
    return client.post("/v1/employees", headers=headers, json=payload)


def _update(
    client: TestClient, headers: dict[str, str], employee: dict[str, Any], form: dict[str, Any]
) -> Any:
    return client.put(
        f"/v1/employees/{employee['id']}",
        headers={**headers, "If-Match": str(employee["version"])},
        json=ui_payload(form),
    )


def _as_form(employee: dict[str, Any]) -> dict[str, Any]:
    """Mirror ``toForm()``: API values back into the edit form."""
    form = {}
    for key in FULL_FORM:
        value = employee.get(key)
        form[key] = value if key == "active" else ("" if value is None else str(value))
    return form


def test_add_with_every_field_saves_all_of_them(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Every form field is persisted; text is trimmed."""
    created = _create(client, admin_headers)
    assert created.status_code == 201, created.text
    body = client.get(f"/v1/employees/{created.json()['id']}", headers=admin_headers).json()
    assert body["full_name"] == "Scenario Employee"
    assert body["arabic_name"] == "موظف السيناريو"
    for key in ("department", "designation", "passport_no", "whatsapp_mobile", "airline_sector"):
        assert body[key] == FULL_FORM[key], key
    for key in _DATES:
        assert str(body[key])[:10] == FULL_FORM[key], key
    assert float(body["monthly_salary"]) == 650.5
    assert body["email"] == "scenario@example.com"
    assert body["active"] is True


def test_add_with_only_required_fields(client: TestClient, admin_headers: dict[str, str]) -> None:
    """Blank optional fields arrive as '' / null and are accepted."""
    blank = {key: "" for key in FULL_FORM if key not in {"active"}}
    blank.update({"full_name": "Minimal Hire", "join_date": "2025-01-01", "active": True})
    created = _create(client, admin_headers, form=blank)
    assert created.status_code == 201, created.text
    assert created.json()["employment_status"] == "active"


def test_edit_round_trip_without_changes_keeps_every_value(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Opening the edit dialog and pressing Save must not alter anything."""
    created = _create(client, admin_headers).json()
    before = client.get(f"/v1/employees/{created['id']}", headers=admin_headers).json()
    saved = _update(client, admin_headers, before, _as_form(before))
    assert saved.status_code == 200, saved.text
    after = saved.json()
    for key in FULL_FORM:
        if key in _NUMBERS and before[key] is not None:
            assert float(after[key]) == float(before[key]), key
        else:
            assert after[key] == before[key], key
    assert after["version"] == before["version"] + 1


def test_edit_can_clear_optional_dates_numbers_and_email(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Clearing a field in the dialog really clears it."""
    created = _create(client, admin_headers).json()
    form = _as_form(created)
    form.update(
        {"passport_expiry": "", "monthly_salary": "", "email": "", "designation": "", "visa_no": ""}
    )
    saved = _update(client, admin_headers, created, form)
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["passport_expiry"] is None
    assert body["monthly_salary"] is None
    assert body["email"] is None
    assert body["designation"] == ""
    assert body["visa_no"] == ""


def test_bulk_activate_does_not_wipe_other_fields(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Bulk (de)activate sends only full_name, join_date and active."""
    created = _create(client, admin_headers).json()
    for active in (False, True):
        current = client.get(f"/v1/employees/{created['id']}", headers=admin_headers).json()
        response = client.put(
            f"/v1/employees/{created['id']}",
            headers={**admin_headers, "If-Match": str(current["version"])},
            json={"full_name": current["full_name"], "join_date": current["join_date"], "active": active},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["active"] is active
        for key in ("department", "designation", "passport_no", "email", "airline_sector", "grade"):
            assert body[key] == current[key], f"bulk active={active} wiped {key}"
        assert body["monthly_salary"] == current["monthly_salary"]


def test_deactivated_employee_is_kept_but_flagged(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Deactivation is reversible and the record stays listed."""
    created = _create(client, admin_headers).json()
    form = {**_as_form(created), "active": False, "employment_status": "resigned"}
    saved = _update(client, admin_headers, created, form)
    assert saved.status_code == 200, saved.text
    assert saved.json()["active"] is False
    listed = client.get(f"/v1/employees?search={created['code']}", headers=admin_headers).json()
    assert [e["active"] for e in listed] == [False]


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"full_name": "A"}, "full_name"),
        ({"email": "not-an-email"}, "email"),
        ({"monthly_salary": "-5"}, "monthly_salary"),
        ({"join_date": ""}, "join_date"),
        ({"whatsapp_mobile": "9" * 40}, "whatsapp_mobile"),
    ],
)
def test_invalid_input_names_the_field(
    client: TestClient, admin_headers: dict[str, str], override: dict[str, str], field: str
) -> None:
    """The API rejects bad input with a message pointing at the field."""
    response = _create(client, admin_headers, form=override)
    assert response.status_code == 422, response.text
    locations = [".".join(map(str, err["loc"])) for err in response.json()["detail"]]
    assert any(field in loc for loc in locations), locations


@pytest.mark.parametrize("code", ["has space", "bad/slash", ""])
def test_invalid_employee_code_is_rejected(
    client: TestClient, admin_headers: dict[str, str], code: str
) -> None:
    """Codes are letters, digits, '-' and '_' only."""
    assert _create(client, admin_headers, code=code).status_code == 422


def test_duplicate_code_is_a_clear_conflict(client: TestClient, admin_headers: dict[str, str]) -> None:
    """A second employee with the same code is refused, not a server error."""
    code = f"DUP{uuid4().hex[:5].upper()}"
    assert _create(client, admin_headers, code=code).status_code == 201
    for variant in (code, code.lower()):
        again = _create(client, admin_headers, code=variant)
        assert again.status_code == 409, again.text
        assert again.json()["code"] == "duplicate_employee_code"
        assert "Scenario Employee" in again.json()["detail"]


def test_code_held_by_a_removed_employee_is_explained_when_the_index_blocks_reuse(
    client: TestClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Older MSSQL installs keep removed codes locked; the user gets a clear reason."""
    from airfare_management.api.routers import employees as employees_router

    code = f"RT{uuid4().hex[:5].upper()}"
    first = _create(client, admin_headers, code=code).json()
    client.delete(
        f"/v1/employees/{first['id']}",
        headers={**admin_headers, "If-Match": str(first["version"])},
    )
    monkeypatch.setattr(employees_router, "deleted_codes_reusable", lambda _session: False)
    blocked = _create(client, admin_headers, code=code)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "employee_code_retired"


def test_code_of_a_deleted_employee_can_be_reused(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Re-hiring under the old code works after the old record was removed."""
    code = f"RH{uuid4().hex[:5].upper()}"
    first = _create(client, admin_headers, code=code).json()
    deleted = client.delete(
        f"/v1/employees/{first['id']}",
        headers={**admin_headers, "If-Match": str(first["version"])},
    )
    assert deleted.status_code == 204
    rehired = _create(client, admin_headers, code=code)
    assert rehired.status_code == 201, rehired.text


def test_stale_edit_is_refused_with_409(client: TestClient, admin_headers: dict[str, str]) -> None:
    """Two people editing the same employee: the second save is refused."""
    created = _create(client, admin_headers).json()
    first = _update(client, admin_headers, created, {**_as_form(created), "department": "Ops"})
    assert first.status_code == 200
    second = _update(client, admin_headers, created, {**_as_form(created), "department": "IT"})
    assert second.status_code == 409
    current = client.get(f"/v1/employees/{created['id']}", headers=admin_headers).json()
    assert current["department"] == "Ops"


def test_edit_without_if_match_is_refused(client: TestClient, admin_headers: dict[str, str]) -> None:
    """Updates must carry the version the user saw."""
    created = _create(client, admin_headers).json()
    response = client.put(
        f"/v1/employees/{created['id']}", headers=admin_headers, json=ui_payload(_as_form(created))
    )
    assert response.status_code in (409, 422, 428), response.text


def test_employee_code_cannot_be_changed_by_edit(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """The code is the import/upsert key, so the edit endpoint does not accept it."""
    created = _create(client, admin_headers).json()
    response = client.put(
        f"/v1/employees/{created['id']}",
        headers={**admin_headers, "If-Match": str(created["version"])},
        json={**ui_payload(_as_form(created)), "code": "CHANGED"},
    )
    assert response.status_code == 422


def test_deleting_twice_or_unknown_is_404(client: TestClient, admin_headers: dict[str, str]) -> None:
    """Removing an already removed employee is a clean 404."""
    created = _create(client, admin_headers).json()
    headers = {**admin_headers, "If-Match": str(created["version"])}
    assert client.delete(f"/v1/employees/{created['id']}", headers=headers).status_code == 204
    assert client.delete(f"/v1/employees/{created['id']}", headers=headers).status_code in (404, 410)
