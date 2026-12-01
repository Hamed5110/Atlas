"""Custom roles: copy built-in roles, remove modules, enforce on the server."""

from __future__ import annotations

from fastapi.testclient import TestClient

PASSWORD = "VeryStrongPass!2026"


def _create_role(client: TestClient, headers: dict[str, str], **body: object) -> dict:
    payload = {"name": "Payroll Clerk", "base_roles": ["HR_MANAGER"], "denied_modules": ["loans"]}
    payload.update(body)
    response = client.post("/v1/roles", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _login_as(client: TestClient, headers: dict[str, str], username: str, roles: list[str]) -> dict[str, str]:
    created = client.post(
        "/v1/users",
        json={"username": username, "password": PASSWORD, "display_name": username, "roles": roles},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    login = client.post("/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_roles_list_has_builtins_modules_and_live_matrix(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    body = client.get("/v1/roles", headers=admin_headers).json()
    codes = [r["code"] for r in body["builtin"]]
    assert codes == ["SYSTEM_ADMIN", "HR_MANAGER", "FINANCE_MANAGER", "EMPLOYEE"]
    modules = {m["id"]: m for m in body["modules"]}
    assert modules["loans"]["endpoints"] > 0 and modules["reports"]["endpoints"] > 0
    admin = body["builtin"][0]["access"]
    assert admin["users"] == modules["users"]["endpoints"]
    employee = body["builtin"][3]["access"]
    assert employee["users"] == 0
    templates = {t["id"] for t in body.get("templates", [])}
    assert {"hr_desk", "finance_desk", "auditor_read", "ticket_issuer"} <= templates


def test_custom_role_screen_acl_read_only_blocks_write(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    created = client.post(
        "/v1/roles",
        json={
            "name": "Emp Reader",
            "base_roles": ["HR_MANAGER"],
            "screen_acl": {"/employees": ["read"], "/ess": ["read"]},
            "report_acl": {},
        },
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["screen_acl"]["/employees"] == ["read"]
    assert "loans" in body["denied_modules"] or "finance" in body["denied_modules"]

    reader = _login_as(client, admin_headers, "emreader", ["EMP_READER"])
    assert client.get("/v1/employees", headers=reader).status_code == 200
    blocked = client.post(
        "/v1/employees",
        json={
            "code": "X1",
            "full_name": "Nope",
            "company_id": "0001",
            "join_date": "2020-01-01",
        },
        headers=reader,
    )
    assert blocked.status_code == 403


def test_user_list_exposes_security_and_unlock(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    created = client.post(
        "/v1/users",
        json={
            "username": "lockme",
            "password": PASSWORD,
            "display_name": "Lock Me",
            "roles": ["EMPLOYEE"],
            "must_change_password": True,
        },
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    user_id = created.json()["id"]
    assert created.json()["must_change_password"] is True
    listed = client.get("/v1/users", headers=admin_headers).json()
    row = next(u for u in listed if u["id"] == user_id)
    assert "last_login_at" in row and "locked_until" in row and "company_id" in row
    unlocked = client.post(f"/v1/users/{user_id}/unlock", headers=admin_headers)
    assert unlocked.status_code == 200
    revoked = client.post(f"/v1/users/{user_id}/revoke-sessions", headers=admin_headers)
    assert revoked.status_code == 200
    assert "sessions_revoked" in revoked.json()


def test_custom_role_removes_module_on_the_server(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    role = _create_role(client, admin_headers)
    assert role["code"] == "PAYROLL_CLERK"
    assert role["access"]["loans"] == 0 and role["access"]["employees"] > 0

    clerk = _login_as(client, admin_headers, "clerk1", ["PAYROLL_CLERK"])
    assert client.get("/v1/employees", headers=clerk).status_code == 200
    blocked = client.get("/v1/loans", headers=clerk)
    assert blocked.status_code == 403
    me = client.get("/v1/auth/me", headers=clerk).json()
    assert "HR_MANAGER" in me["roles"] and me["deny"] == ["loans"]
    assert "/loans" in me["hidden_screens"]


def test_custom_deny_applies_even_with_builtin(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Custom denied_modules win even when a built-in is also assigned (restrictive trim)."""
    _create_role(client, admin_headers)
    both = _login_as(client, admin_headers, "clerk2", ["PAYROLL_CLERK", "HR_MANAGER"])
    assert client.get("/v1/employees", headers=both).status_code == 200
    assert client.get("/v1/loans", headers=both).status_code == 403
    me = client.get("/v1/auth/me", headers=both).json()
    assert "loans" in me["deny"]


def test_role_validation_and_delete_protection(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    bad_code = client.post(
        "/v1/roles", json={"name": "X", "code": "HR_MANAGER", "base_roles": ["EMPLOYEE"]}, headers=admin_headers
    )
    assert bad_code.status_code == 422
    bad_module = client.post(
        "/v1/roles", json={"name": "Odd", "base_roles": ["EMPLOYEE"], "denied_modules": ["nope"]},
        headers=admin_headers,
    )
    assert bad_module.status_code == 422
    unknown_user_role = client.post(
        "/v1/users",
        json={"username": "u9", "password": PASSWORD, "display_name": "U", "roles": ["GHOST_ROLE"]},
        headers=admin_headers,
    )
    assert unknown_user_role.status_code == 422

    _create_role(client, admin_headers)
    assert client.post(
        "/v1/roles", json={"name": "Payroll Clerk", "base_roles": ["HR_MANAGER"]}, headers=admin_headers
    ).status_code == 409
    _login_as(client, admin_headers, "clerk3", ["PAYROLL_CLERK"])
    assert client.delete("/v1/roles/PAYROLL_CLERK", headers=admin_headers).status_code == 409
    updated = client.put("/v1/roles/PAYROLL_CLERK", json={"active": False}, headers=admin_headers)
    assert updated.status_code == 200 and updated.json()["users"] == 1


def test_inactive_custom_role_grants_nothing(client: TestClient, admin_headers: dict[str, str]) -> None:
    _create_role(client, admin_headers)
    clerk = _login_as(client, admin_headers, "clerk4", ["PAYROLL_CLERK"])
    client.put("/v1/roles/PAYROLL_CLERK", json={"active": False}, headers=admin_headers)
    relogin = client.post("/v1/auth/login", json={"username": "clerk4", "password": PASSWORD}).json()
    stale = {"Authorization": f"Bearer {relogin['access_token']}"}
    assert client.get("/v1/employees", headers=stale).status_code == 403
    assert clerk


def test_roles_need_admin(client: TestClient, admin_headers: dict[str, str]) -> None:
    assert client.get("/v1/roles").status_code == 401
    _create_role(client, admin_headers)
    clerk = _login_as(client, admin_headers, "clerk5", ["PAYROLL_CLERK"])
    assert client.get("/v1/roles", headers=clerk).status_code == 403
