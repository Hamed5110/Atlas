"""Backup catalog and logical restore tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from airfare_management.api.main import DEFAULT_COMPANY_ID, create_app
from airfare_management.config import Settings


def _client(tmp_path: Path) -> tuple[TestClient, dict[str, str]]:
    settings = Settings(
        environment="test",
        database_url="sqlite+pysqlite:///:memory:",
        jwt_secret="z" * 32,
        bootstrap_admin_password="StrongPassword!2026",
        attachment_root=str(tmp_path / "attachments"),
        backup_root=str(tmp_path / "backups"),
        backup_retention_days=30,
    )
    client = TestClient(create_app(settings))
    login = client.post(
        "/v1/auth/login",
        json={"username": "admin", "password": "StrongPassword!2026"},
    )
    assert login.status_code == 200
    return client, {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_logical_backup_restore_round_trip(tmp_path: Path) -> None:
    client, headers = _client(tmp_path)
    created = client.post(
        "/v1/employees",
        headers=headers,
        json={
            "code": "BK-01",
            "full_name": "Backup Emp",
            "company_id": DEFAULT_COMPANY_ID,
            "join_date": "2025-01-01",
        },
    )
    assert created.status_code == 201, created.text
    backup = client.post(
        "/v1/admin/backups",
        headers=headers,
        json={"kind": "logical"},
    )
    assert backup.status_code == 201, backup.text
    body = backup.json()
    assert body["kind"] == "logical"
    assert body["file_name"].endswith(".json")
    assert len(body["sha256"]) == 64
    catalog = client.get("/v1/admin/backups", headers=headers)
    assert catalog.status_code == 200
    assert catalog.json()["count"] >= 1
    erased = client.post(
        "/v1/admin/erase-data",
        headers=headers,
        json={"confirm": "ERASE_ALL_DATA"},
    )
    assert erased.status_code == 200
    assert client.get("/v1/employees", headers=headers).json() == []
    restored = client.post(
        "/v1/admin/backups/restore",
        headers=headers,
        json={"file_name": body["file_name"], "confirm": "RESTORE_CONFIRM"},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["status"] == "restored"
    employees = client.get("/v1/employees", headers=headers).json()
    assert any(item["code"] == "BK-01" for item in employees)


def test_mssql_backup_rejected_on_sqlite(tmp_path: Path) -> None:
    client, headers = _client(tmp_path)
    response = client.post(
        "/v1/admin/backups",
        headers=headers,
        json={"kind": "mssql"},
    )
    assert response.status_code == 422


def test_resolve_login_from_database_url() -> None:
    from airfare_management.infrastructure.backup import (
        _rewrite_database_in_url,
        parse_mssql_url,
        resolve_mssql_login,
    )

    url = (
        "mssql+pyodbc://sa:Secret%40Pass@sqlhost/HCM_Airfare_Management"
        "?driver=ODBC+Driver+18+for+SQL+Server"
    )
    parsed = parse_mssql_url(url)
    assert parsed["user"] == "sa"
    assert parsed["password"] == "Secret@Pass"
    assert parsed["server"] == "sqlhost"
    assert parsed["database"] == "HCM_Airfare_Management"
    user, password, host, database = resolve_mssql_login(
        url, db_user=None, db_password=None, server="127.0.0.1"
    )
    assert user == "sa"
    assert password == "Secret@Pass"
    assert host == "sqlhost"
    assert database == "HCM_Airfare_Management"
    master = _rewrite_database_in_url(url, "master")
    assert "/master?" in master or master.endswith("/master")
    assert "HCM_Airfare_Management" not in master.split("?")[0]


def test_normalize_backup_root_and_import(tmp_path: Path) -> None:
    from airfare_management.infrastructure.backup import (
        import_uploaded_backup,
        normalize_backup_root,
    )

    root = normalize_backup_root(str(tmp_path / "custom-backups"))
    assert root.is_dir()
    created = import_uploaded_backup(root, "demo.json", b'{"format":"hcm-airfare-logical-v1","tables":{}}')
    assert created.kind == "logical"
    assert (root / created.file_name).is_file()
    bad = None
    try:
        import_uploaded_backup(root, "nope.txt", b"x")
    except Exception as error:  # noqa: BLE001
        bad = error
    assert bad is not None
    assert getattr(bad, "code", "") == "invalid_backup"


def test_sqlcmd_uses_env_password_not_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import MagicMock

    from airfare_management.infrastructure.backup import _run_sqlcmd

    captured: dict[str, object] = {}

    def fake_run(cmd: list[str], env: dict[str, str], **_kwargs: object) -> MagicMock:
        captured["cmd"] = cmd
        captured["env"] = env
        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        result.stderr = ""
        return result

    monkeypatch.setattr("airfare_management.infrastructure.backup.subprocess.run", fake_run)
    _run_sqlcmd(host="localhost", user="sa", password="Secret!Pass", query="SELECT 1")
    cmd = captured["cmd"]
    assert isinstance(cmd, list)
    assert "-P" not in cmd
    env = captured["env"]
    assert isinstance(env, dict)
    assert env.get("SQLCMDPASSWORD") == "Secret!Pass"


def test_restore_loads_companies_before_employees() -> None:
    import inspect

    from airfare_management.infrastructure.backup import restore_logical_backup

    source = inspect.getsource(restore_logical_backup)
    assert source.index("CompanyRow") < source.index("EmployeeRow")


def test_backup_keeps_ess_details_and_deleted_history(tmp_path: Path) -> None:
    client, headers = _client(tmp_path)
    employee = client.post(
        "/v1/employees",
        headers=headers,
        json={"code": "BK-ESS", "full_name": "Backup Leave", "company_id": DEFAULT_COMPANY_ID,
              "join_date": "2024-01-01"},
    ).json()
    base = {"employee_id": employee["id"], "request_type": "ticket", "origin_code": "BAH",
            "destination_code": "KHI", "trip_type": "ROUND_TRIP", "notify_whatsapp": False}
    kept = client.post("/v1/ess/requests", headers=headers, json={
        **base, "travel_date": "2026-07-01", "return_date": "2026-07-20",
        "leave_start_date": "2026-07-01", "leave_end_date": "2026-07-20", "notes": "Family trip",
    }).json()
    gone = client.post("/v1/ess/requests", headers=headers, json={
        **base, "travel_date": "2026-09-01", "return_date": "2026-09-05",
        "leave_start_date": "2026-09-01", "leave_end_date": "2026-09-05",
    }).json()
    deleted = client.delete(
        f"/v1/ess/requests/{gone['id']}?notify_whatsapp=false",
        headers={**headers, "If-Match": str(gone["version"])},
    )
    assert deleted.status_code == 204, deleted.text

    backup = client.post("/v1/admin/backups", headers=headers, json={"kind": "logical"}).json()
    payload = (tmp_path / "backups" / backup["file_name"]).read_text(encoding="utf-8")
    assert '"deleted_at"' in payload and "Deleted by" in payload
    client.post("/v1/admin/erase-data", headers=headers, json={"confirm": "ERASE_ALL_DATA"})
    restored = client.post(
        "/v1/admin/backups/restore",
        headers=headers,
        json={"file_name": backup["file_name"], "confirm": "RESTORE_CONFIRM"},
    )
    assert restored.status_code == 200, restored.text

    rows = client.get("/v1/ess/requests", headers=headers).json()
    assert [r["id"] for r in rows] == [kept["id"]]
    row = rows[0]
    assert (row["leave_start_date"], row["leave_end_date"]) == ("2026-07-01", "2026-07-20")
    assert row["return_date"] == "2026-07-20" and row["trip_type"] == "ROUND_TRIP"
    assert row["leave_days"] == 20
    assert row["created_at"][:10] == kept["created_at"][:10]

