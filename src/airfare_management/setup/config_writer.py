"""Write the service .env from the installer's answers file, preserving secrets across upgrades."""

from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any

from sqlalchemy.engine import URL

from airfare_management.setup.events import SetupError

ODBC_DRIVER = "ODBC Driver 18 for SQL Server"
# Keys the installer owns. Anything else already in the file is kept untouched.
PRESERVED_SECRETS = (
    "AIRFARE_JWT_SECRET",
    "AIRFARE_EVOLUTION_API_KEY",
    "AIRFARE_EVOLUTION_WEBHOOK_SECRET",
    # Required when AIRFARE_MCP_ENABLED=true in production (S06 alembic loads Settings).
    "AIRFARE_MCP_API_KEY",
)


def read_env(path: Path) -> dict[str, str]:
    """Ordered KEY=VALUE pairs from a dotenv file (comments and blanks dropped)."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def _acl_env_for_service(path: Path) -> None:
    """DATA SAFE: let the virtual service account read .env (fixes WinError 5 on serve)."""
    import subprocess

    # NT SERVICE\AtlasHcmApi is the WinSW virtual account used by the API service.
    # Virtual account exists once the WinSW service is registered (S07). Grant is
    # idempotent; fails soft if the service is not installed yet (clean S05).
    # Research: icacls "NT SERVICE\<svc>:(M)" — MS Learn / windows_exporter docs.
    for principal, rights in (
        (r"NT SERVICE\AtlasHcmApi", "(M)"),
        (r"BUILTIN\Administrators", "(M)"),
        (r"SYSTEM", "(F)"),
    ):
        subprocess.run(
            ["icacls", str(path), "/grant", f"{principal}:{rights}", "/C"],
            check=False,
            capture_output=True,
            text=True,
        )
    subprocess.run(
        [
            "icacls",
            str(path.parent),
            "/grant",
            r"NT SERVICE\AtlasHcmApi:(OI)(CI)(RX)",
            "/C",
        ],
        check=False,
        capture_output=True,
        text=True,
    )


def write_env(path: Path, values: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "# Managed by ATLAS HCM Setup. Re-run Setup (Repair) to change ports or database.\n"
    body += "".join(f"{key}={value}\n" for key, value in values.items())
    tmp = path.with_suffix(".tmp")
    tmp.write_text(body, encoding="utf-8")
    tmp.replace(path)
    try:
        _acl_env_for_service(path)
    except OSError:
        pass


def database_url(sql: dict[str, Any]) -> str:
    """SQLAlchemy URL in the user:password@host:port/db form that backup.py also parses."""
    host = str(sql.get("host") or "127.0.0.1").strip()
    port = int(sql.get("port") or 1433)
    database = str(sql.get("database") or "HCM_Airfare_Management").strip()
    query = {
        "driver": ODBC_DRIVER,
        "Encrypt": "yes" if sql.get("encrypt", True) else "no",
        "TrustServerCertificate": "yes" if sql.get("trust_server_certificate", True) else "no",
    }
    if sql.get("auth") == "windows":
        query["Trusted_Connection"] = "yes"
        url = URL.create("mssql+pyodbc", host=host, port=port, database=database, query=query)
    else:
        user = str(sql.get("user") or "").strip()
        password = str(sql.get("password") or "")
        if not user or not password:
            raise SetupError("E302", "SQL login and password are required for SQL authentication")
        url = URL.create(
            "mssql+pyodbc",
            username=user,
            password=password,
            host=host,
            port=port,
            database=database,
            query=query,
        )
    return url.render_as_string(hide_password=False)


def build_env(answers: dict[str, Any], existing: dict[str, str]) -> dict[str, str]:
    """Merge installer answers into the existing settings."""
    values = dict(existing)
    data_dir = Path(answers["data_dir"])
    api_port = int(answers.get("api_port") or 3389)
    sql = answers.get("sql") or {}
    components = answers.get("components") or {}

    if sql:
        values["AIRFARE_DATABASE_URL"] = database_url(sql)
        values["AIRFARE_DB_SERVER"] = str(sql.get("host") or "127.0.0.1")
        if sql.get("auth") != "windows":
            values["AIRFARE_DB_USER"] = str(sql.get("user") or "")
            values["AIRFARE_DB_PASSWORD"] = str(sql.get("password") or "")
        else:
            values["AIRFARE_DB_USER"] = ""
            values["AIRFARE_DB_PASSWORD"] = ""
    elif "AIRFARE_DATABASE_URL" not in values:
        raise SetupError("E302", "No database settings supplied and none found in the existing config")

    values["AIRFARE_ENVIRONMENT"] = "production"
    try:
        from airfare_management import APP_VERSION as _app_ver
    except Exception:  # pragma: no cover - setup bootstrap
        _app_ver = str(answers.get("app_version") or "3.0.23")
    values["AIRFARE_APP_VERSION"] = str(answers.get("app_version") or _app_ver)
    values["AIRFARE_HOST"] = str(answers.get("bind_address") or "0.0.0.0")
    values["AIRFARE_PORT"] = str(api_port)
    values["AIRFARE_API_BASE_URL"] = f"http://127.0.0.1:{api_port}"
    # Idle login 20 min (Auth0/FusionAuth/Skycloak pattern) — SPA also gates refresh.
    values["AIRFARE_ACCESS_TOKEN_MINUTES"] = str(
        answers.get("access_token_minutes")
        or values.get("AIRFARE_ACCESS_TOKEN_MINUTES")
        or "20"
    )
    values["AIRFARE_SESSION_IDLE_MINUTES"] = str(
        answers.get("session_idle_minutes")
        or values.get("AIRFARE_SESSION_IDLE_MINUTES")
        or "20"
    )
    values["AIRFARE_WHATSAPP_PORTAL_BASE_URL"] = values.get(
        "AIRFARE_WHATSAPP_PORTAL_BASE_URL", f"http://127.0.0.1:{api_port}"
    )
    values["AIRFARE_ATTACHMENT_ROOT"] = str(data_dir / "attachments")
    values["AIRFARE_DOCUMENT_ROOT"] = str(data_dir / "documents")
    values["AIRFARE_BACKUP_ROOT"] = str(data_dir / "backups")
    values["AIRFARE_ERROR_JOURNAL_PATH"] = str(data_dir / "logs" / "api-errors.jsonl")
    values["AIRFARE_AI_HELP_DOC_PATHS"] = "docs"

    for key in PRESERVED_SECRETS:
        if not values.get(key):
            values[key] = secrets.token_urlsafe(48)

    # Remote MCP defaults — always pair enabled + key so S06 Settings() cannot fail E304.
    if not values.get("AIRFARE_MCP_ENABLED"):
        values["AIRFARE_MCP_ENABLED"] = "true"
    if not (values.get("AIRFARE_MCP_API_KEY") or "").strip():
        values["AIRFARE_MCP_API_KEY"] = secrets.token_urlsafe(32)
    if not (values.get("AIRFARE_MCP_PUBLIC_BASE_URL") or "").strip():
        values["AIRFARE_MCP_PUBLIC_BASE_URL"] = f"http://127.0.0.1:{api_port}"

    admin = answers.get("admin") or {}
    if admin.get("username"):
        values["AIRFARE_BOOTSTRAP_ADMIN_USERNAME"] = str(admin["username"])
    if admin.get("password"):
        values["AIRFARE_BOOTSTRAP_ADMIN_PASSWORD"] = str(admin["password"])
    if not values.get("AIRFARE_BOOTSTRAP_ADMIN_PASSWORD"):
        values["AIRFARE_BOOTSTRAP_ADMIN_PASSWORD"] = secrets.token_urlsafe(24)

    whatsapp = answers.get("whatsapp") or {}
    if components.get("whatsapp"):
        values["AIRFARE_EVOLUTION_ENABLED"] = "true"
        # Preserve existing Evolution URL on upgrade/repair (3.0.12 / 3.0.22).
        # Inno always sends whatsapp.port (default 8080); that must NOT reset a live
        # SERVER_PORT like 8485. Only rewrite when nothing is stored yet, or the
        # operator actually changed the wizard port (port_changed / force_port).
        existing_url = (values.get("AIRFARE_EVOLUTION_BASE_URL") or "").strip()
        explicit_port = whatsapp.get("port")
        port_changed = bool(whatsapp.get("port_changed") or whatsapp.get("force_port"))
        if not existing_url:
            port = int(explicit_port) if explicit_port not in (None, "") else 8080
            values["AIRFARE_EVOLUTION_BASE_URL"] = f"http://127.0.0.1:{port}"
        elif port_changed and explicit_port not in (None, ""):
            values["AIRFARE_EVOLUTION_BASE_URL"] = f"http://127.0.0.1:{int(explicit_port)}"
        # else: keep existing_url (e.g. http://127.0.0.1:8485)
        # Default installer path is native Evolution (Node + host PostgreSQL). Docker is opt-in only.
        if not values.get("AIRFARE_WHATSAPP_RUNTIME"):
            values["AIRFARE_WHATSAPP_RUNTIME"] = "native"
    elif "AIRFARE_EVOLUTION_ENABLED" not in values:
        values["AIRFARE_EVOLUTION_ENABLED"] = "false"

    ai = answers.get("ai") or {}
    if components.get("ai"):
        values["AIRFARE_AI_OLLAMA_ENABLED"] = "true"
        values["AIRFARE_AI_SEMANTIC_ENABLED"] = "true"
        values["AIRFARE_AI_OLLAMA_BASE_URL"] = str(ai.get("base_url") or "http://127.0.0.1:11434")
        values["AIRFARE_AI_OLLAMA_MODEL"] = str(ai.get("chat_model") or "qwen2.5:3b-instruct")
        values["AIRFARE_AI_EMBED_MODEL"] = str(ai.get("embed_model") or "nomic-embed-text")
    elif "AIRFARE_AI_OLLAMA_ENABLED" not in values:
        values["AIRFARE_AI_OLLAMA_ENABLED"] = "false"
        values["AIRFARE_AI_SEMANTIC_ENABLED"] = "false"
    return values


def merge_answers(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Wizard answers win, except empty values, which never erase a value from the answers file."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_answers(merged[key], value)
        elif value not in ("", None):
            merged[key] = value
    return merged


def _read_answers(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SetupError("E205", f"Cannot read installer answers {path.name}: {exc}") from exc


def write_config(answers_path: Path, env_path: Path, base_answers_path: Path | None = None) -> dict[str, str]:
    """Create or update the .env; keeps the previous file as .env.bak."""
    answers = _read_answers(answers_path)
    if base_answers_path is not None:
        answers = merge_answers(_read_answers(base_answers_path), answers)
    existing = read_env(env_path)
    values = build_env(answers, existing)
    if env_path.is_file():
        backup = env_path.with_name(env_path.name + ".bak")
        backup.write_bytes(env_path.read_bytes())
    write_env(env_path, values)
    return values


def retire_bootstrap_password(env_path: Path) -> None:
    """After the admin exists the bootstrap password is never read again; replace it."""
    values = read_env(env_path)
    if values:
        values["AIRFARE_BOOTSTRAP_ADMIN_PASSWORD"] = secrets.token_urlsafe(24)
        write_env(env_path, values)
