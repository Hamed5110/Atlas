"""Installer helper: config writing, redaction, logging, error mapping and repair planning."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from airfare_management.setup import cli
from airfare_management.setup.config_writer import build_env, database_url, read_env, write_config
from airfare_management.setup.events import EventLog, SetupError, last_run_failures, redact
from airfare_management.setup.provision import (
    backup_statement,
    classify_sql_error,
    provision,
    split_batches,
)
from airfare_management.setup.repair import CATALOG, Finding, verify_manifest, write_plan

SQL_ANSWERS = {
    "host": "db.local",
    "port": 14330,
    "auth": "sql",
    "user": "atlas_app",
    "password": "p@ss:w/rd;}{",
    "database": "HCM_Airfare_Management",
}


def _answers(tmp_path: Path, **extra: object) -> dict:
    answers = {"data_dir": str(tmp_path / "data"), "api_port": 3389, "sql": dict(SQL_ANSWERS)}
    answers.update(extra)
    return answers


def test_database_url_round_trips_special_password() -> None:
    url = make_url(database_url(SQL_ANSWERS))
    assert url.password == SQL_ANSWERS["password"]
    assert (url.host, url.port, url.database) == ("db.local", 14330, "HCM_Airfare_Management")
    assert url.query["driver"] == "ODBC Driver 18 for SQL Server"


def test_database_url_windows_auth_has_no_credentials() -> None:
    url = make_url(database_url({**SQL_ANSWERS, "auth": "windows"}))
    assert url.username is None and url.password is None
    assert url.query["Trusted_Connection"] == "yes"


def test_database_url_requires_password_for_sql_auth() -> None:
    with pytest.raises(SetupError) as err:
        database_url({**SQL_ANSWERS, "password": ""})
    assert err.value.code == "E302"


def test_build_env_preserves_secrets_on_upgrade(tmp_path: Path) -> None:
    first = build_env(_answers(tmp_path), {})
    second = build_env(_answers(tmp_path, api_port=4400), first)
    for key in (
        "AIRFARE_JWT_SECRET",
        "AIRFARE_EVOLUTION_API_KEY",
        "AIRFARE_EVOLUTION_WEBHOOK_SECRET",
        "AIRFARE_MCP_API_KEY",
    ):
        assert len(first[key]) >= 32
        assert second[key] == first[key]
    assert first["AIRFARE_MCP_ENABLED"] == "true"
    assert first["AIRFARE_MCP_PUBLIC_BASE_URL"] == "http://127.0.0.1:3389"
    assert second["AIRFARE_PORT"] == "4400"
    assert second["AIRFARE_ENVIRONMENT"] == "production"
    assert second["AIRFARE_ATTACHMENT_ROOT"].startswith(str(tmp_path / "data"))
    # Program Files is read-only for the service; the error journal must land in the data folder.
    assert second["AIRFARE_ERROR_JOURNAL_PATH"] == str(tmp_path / "data" / "logs" / "api-errors.jsonl")


def test_build_env_fills_mcp_key_when_missing_on_upgrade(tmp_path: Path) -> None:
    """S06 E304: older .env had production + mcp default on, no AIRFARE_MCP_API_KEY."""
    existing = {
        "AIRFARE_JWT_SECRET": "x" * 48,
        "AIRFARE_EVOLUTION_API_KEY": "y" * 48,
        "AIRFARE_EVOLUTION_WEBHOOK_SECRET": "z" * 48,
        "AIRFARE_DATABASE_URL": "mssql+pyodbc://sa:p@127.0.0.1/HCM?driver=ODBC+Driver+18+for+SQL+Server",
    }
    out = build_env(_answers(tmp_path), existing)
    assert (out.get("AIRFARE_MCP_API_KEY") or "").strip()
    assert out["AIRFARE_MCP_ENABLED"] == "true"


def test_build_env_components(tmp_path: Path) -> None:
    values = build_env(
        _answers(tmp_path, components={"whatsapp": True, "ai": True}, whatsapp={"port": 8090}),
        {},
    )
    assert values["AIRFARE_EVOLUTION_ENABLED"] == "true"
    assert values["AIRFARE_EVOLUTION_BASE_URL"] == "http://127.0.0.1:8090"
    assert values["AIRFARE_AI_OLLAMA_ENABLED"] == "true"
    off = build_env(_answers(tmp_path, components={}), {})
    assert off["AIRFARE_EVOLUTION_ENABLED"] == "false"
    assert off["AIRFARE_AI_OLLAMA_ENABLED"] == "false"


def test_built_env_passes_production_settings_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from airfare_management.config import Settings

    values = build_env(_answers(tmp_path, admin={"username": "admin", "password": "Str0ng-Admin-Pass!"}), {})
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(tmp_path)
    settings = Settings()
    assert settings.environment == "production"
    assert settings.port == 3389


def test_write_config_keeps_backup_and_unknown_keys(tmp_path: Path) -> None:
    env_path = tmp_path / "config" / ".env"
    env_path.parent.mkdir(parents=True)
    env_path.write_text("AIRFARE_CUSTOM_FLAG=keep-me\n", encoding="utf-8")
    answers_path = tmp_path / "answers.json"
    answers_path.write_text(json.dumps(_answers(tmp_path)), encoding="utf-8")
    write_config(answers_path, env_path)
    values = read_env(env_path)
    assert values["AIRFARE_CUSTOM_FLAG"] == "keep-me"
    assert (tmp_path / "config" / ".env.bak").is_file()


def test_redact_masks_every_secret_form() -> None:
    raw = (
        "mssql+pyodbc://sa:Secret123@host/db PWD={abc};UID=sa password=hunter2 "
        "api_key: k-123 postgresql://u:pw@127.0.0.1/x"
    )
    masked = redact(raw)
    for secret in ("Secret123", "abc", "hunter2", "k-123", ":pw@"):
        assert secret not in masked
    assert "sa:***@" in masked


def test_event_log_writes_both_files_with_traceback(tmp_path: Path) -> None:
    log = EventLog(tmp_path, run_id="r1", step="S06")
    try:
        raise SetupError("E304", "migration failed password=topsecret")
    except SetupError as exc:
        log.error(str(exc), code=exc.code, exit_code=exc.exit_code, exc=exc)
    text = (tmp_path / "install_repair.log").read_text(encoding="utf-8")
    assert "| ERROR | run=r1 | S06 | E304 |" in text
    assert "topsecret" not in text
    assert "Traceback" in text
    record = json.loads((tmp_path / "install_repair.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert record["code"] == "E304" and record["exit_code"] == 304
    assert "topsecret" not in record["traceback"]


def test_last_run_failures_skips_completed_and_current_runs(tmp_path: Path) -> None:
    failed = EventLog(tmp_path, run_id="old")
    failed.error("download failed", code="E101")
    done = EventLog(tmp_path, run_id="good")
    done.error("first attempt failed", code="E101")
    done.info("RUN COMPLETE install")
    current = EventLog(tmp_path, run_id="now")
    current.info("repair started")
    run_id, failures = last_run_failures(tmp_path, exclude_run="now")
    assert run_id == "good" and failures == []
    EventLog(tmp_path, run_id="bad").error("service failed", code="E402")
    run_id, failures = last_run_failures(tmp_path, exclude_run="now")
    assert run_id == "bad" and [f["code"] for f in failures] == ["E402"]


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ("[28000] Login failed for user 'sa'. (18456)", "E302"),
        ("[IM002] Data source name not found and no default driver specified", "E104"),
        ("CREATE DATABASE permission denied in database 'master'. (262)", "E303"),
        ("[08001] TCP Provider: No connection could be made", "E301"),
    ],
)
def test_classify_sql_error(message: str, code: str) -> None:
    assert classify_sql_error(Exception(message)).code == code


def test_split_batches_on_go_lines() -> None:
    script = "SELECT 1;\r\nGO\r\nCREATE VIEW v AS SELECT 2;\nGO\n\n"
    assert split_batches(script) == ["SELECT 1;", "CREATE VIEW v AS SELECT 2;"]


def test_verify_manifest_detects_changed_and_missing_files(tmp_path: Path) -> None:
    good = tmp_path / "a.txt"
    good.write_text("hello", encoding="ascii")
    changed = tmp_path / "b.txt"
    changed.write_text("tampered", encoding="ascii")
    import hashlib

    manifest = {
        "files": [
            {"path": "a.txt", "size": 5, "sha256": hashlib.sha256(b"hello").hexdigest()},
            {"path": "b.txt", "size": 8, "sha256": hashlib.sha256(b"original").hexdigest()},
            {"path": "c.txt", "size": 1, "sha256": ""},
        ]
    }
    (tmp_path / "install-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert verify_manifest(tmp_path) == ["b.txt", "c.txt"]


def test_repair_plan_orders_actions_and_puts_questions_last(tmp_path: Path) -> None:
    findings = [
        Finding("api", False, "E403", "down", CATALOG["E403"][0]),
        Finding("database", False, "E302", "login", CATALOG["E302"][0]),
        Finding("files", False, "E203", "changed", CATALOG["E203"][0]),
        Finding("config", True, detail="ok"),
        Finding("api-again", False, "E402", "down", CATALOG["E402"][0]),
    ]
    plan = write_plan(findings, tmp_path)
    assert [p["action"] for p in plan] == ["reinstall-files", "restart-service", "ask-database"]
    assert plan[1]["codes"] == ["E403", "E402"]
    lines = (tmp_path / "repair-plan.txt").read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("reinstall-files|E203|")


def test_cli_returns_error_code_and_logs(tmp_path: Path) -> None:
    missing = tmp_path / "nope.env"
    code = cli.main(["--log-dir", str(tmp_path / "logs"), "--run-id", "t", "provision", "--env", str(missing)])
    assert code == 205
    assert "E205" in (tmp_path / "logs" / "install_repair.log").read_text(encoding="utf-8")


def test_every_catalog_code_is_well_formed() -> None:
    for code, (action, description) in CATALOG.items():
        assert code[0] == "E" and code[1:].isdigit() and 100 <= int(code[1:]) <= 599
        assert action and description


def test_backup_statement_is_copy_only_and_quotes_names() -> None:
    """Pre-upgrade backups never break the log chain and survive odd names."""
    sql = backup_statement("HCM]Airfare", r"D:\Backups\it's.bak", compress=True)
    assert sql.startswith("BACKUP DATABASE [HCM]]Airfare] TO DISK = N'D:\\Backups\\it''s.bak'")
    assert "COPY_ONLY" in sql and "CHECKSUM" in sql and sql.endswith("COMPRESSION")
    assert "COMPRESSION" not in backup_statement("x", "p.bak", compress=False)


@pytest.mark.parametrize("name", ["master", "MSDB", "tempdb", "model"])
def test_provision_refuses_system_databases(name: str, tmp_path: Path) -> None:
    """Setup must never install ATLAS tables into master/msdb/model/tempdb."""
    url = f"mssql+pyodbc://u:p@127.0.0.1:1433/{name}?driver=ODBC+Driver+18+for+SQL+Server"
    with pytest.raises(SetupError) as err:
        provision(url, tmp_path, "SIMPLE", lambda _m: None)
    assert err.value.code == "E305"


def test_cli_exposes_backup_command() -> None:
    """The installer calls `backup --label` before upgrading."""
    argv = ["--log-dir", "x", "backup", "--env", "e", "--label", "pre-3.0.1"]
    args = cli.build_parser().parse_args(argv)
    assert args.command == "backup" and args.label == "pre-3.0.1"


def test_merge_answers_keeps_file_secrets_when_wizard_is_blank() -> None:
    from airfare_management.setup.config_writer import merge_answers

    base = {"sql": {"password": "file-secret", "host": "db1"}, "admin": {"password": "a"}, "api_port": 3389}
    wizard = {"sql": {"password": "", "host": "db2"}, "admin": {"password": None}, "components": {"ai": False}}
    merged = merge_answers(base, wizard)
    assert merged["sql"] == {"password": "file-secret", "host": "db2"}
    assert merged["admin"]["password"] == "a" and merged["components"] == {"ai": False}


def test_write_config_merges_base_answers(tmp_path: Path) -> None:
    base = tmp_path / "silent.json"
    base.write_text(json.dumps({"sql": {"auth": "sql", "user": "atlas", "password": "p@ss"}}), encoding="utf-8")
    wizard = tmp_path / "wizard.json"
    wizard.write_text(json.dumps({"data_dir": str(tmp_path), "sql": {"host": "db", "database": "HCM"}}), encoding="utf-8")
    values = write_config(wizard, tmp_path / ".env", base_answers_path=base)
    url = make_url(values["AIRFARE_DATABASE_URL"])
    assert (url.username, url.password, url.host, url.database) == ("atlas", "p@ss", "db", "HCM")


def test_grant_login_statements_are_idempotent_and_quoted() -> None:
    from airfare_management.setup.provision import grant_login_statements

    sql = grant_login_statements(r"NT SERVICE\AtlasHcmApi", "HCM]DB")
    assert sql[0].startswith(r"IF SUSER_ID(N'NT SERVICE\AtlasHcmApi') IS NULL CREATE LOGIN [NT SERVICE\AtlasHcmApi]")
    assert sql[1] == "USE [HCM]]DB]"
    assert all(s.startswith(("IF ", "USE ")) for s in sql)
    assert "db_owner" in sql[3]


def test_cli_exposes_installer_commands() -> None:
    parser = cli.build_parser()
    args = parser.parse_args(["--log-dir", "x", "grant-login", "--env", "e", "--login", r"NT SERVICE\AtlasHcmApi"])
    assert args.command == "grant-login"
    args = parser.parse_args(["--log-dir", "x", "write-config", "--answers", "a", "--env", "e", "--base-answers", "b"])
    assert args.base_answers == "b"
    assert parser.parse_args(["--log-dir", "x", "serve", "--env", "e"]).command == "serve"


def test_service_environment_pins_env_file_and_drops_ambient(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The Windows service runs only on the installer's .env, never on leaked AIRFARE_* variables."""
    env = tmp_path / ".env"
    env.write_text("AIRFARE_DATABASE_URL=mssql+pyodbc://h/db\nAIRFARE_PORT=3390\n", encoding="utf-8")
    saved = dict(os.environ)
    try:
        monkeypatch.setenv("AIRFARE_JWT_SECRET", "leaked")
        monkeypatch.setenv("AIRFARE_PORT", "1")
        values = cli.service_environment(env)
        assert values["AIRFARE_PORT"] == "3390" and os.environ["AIRFARE_PORT"] == "3390"
        assert "AIRFARE_JWT_SECRET" not in os.environ
        with pytest.raises(SetupError) as err:
            cli.service_environment(tmp_path / "missing.env")
        assert err.value.code == "E205"
    finally:
        os.environ.clear()
        os.environ.update(saved)
