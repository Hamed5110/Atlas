"""WhatsApp gateway component: PostgreSQL role/database, Evolution .env and Prisma migrations."""

from __future__ import annotations

import os
import re
import secrets
import subprocess
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

from airfare_management.setup.config_writer import read_env, write_env
from airfare_management.setup.events import SetupError

DB_NAME = "atlas_whatsapp"
DB_ROLE = "atlas_whatsapp"
_URI_PASSWORD = re.compile(r"postgresql://[^:]+:([^@]+)@")


def _psql(pg_bin: Path, port: int, superpassword: str, sql: str, *, database: str = "postgres") -> str:
    psql = pg_bin / "psql.exe"
    if not psql.is_file():
        raise SetupError("E411", f"psql.exe not found in {pg_bin}")
    env = dict(os.environ, PGPASSWORD=superpassword, PGCONNECT_TIMEOUT="10")
    result = subprocess.run(  # noqa: S603 - fixed executable, SQL passed on stdin-free -c
        [str(psql), "-h", "127.0.0.1", "-p", str(port), "-U", "postgres", "-d", database,
         "-v", "ON_ERROR_STOP=1", "-tAc", sql],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        code = "E412" if "password authentication failed" in detail else "E411"
        raise SetupError(code, f"PostgreSQL: {detail}")
    return result.stdout.strip()


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def ensure_database(pg_bin: Path, port: int, superpassword: str, role_password: str, report: Callable[[str], None]) -> None:
    exists = _psql(pg_bin, port, superpassword, f"SELECT 1 FROM pg_roles WHERE rolname = {_literal(DB_ROLE)}")
    if exists == "1":
        _psql(pg_bin, port, superpassword, f'ALTER ROLE "{DB_ROLE}" WITH LOGIN PASSWORD {_literal(role_password)}')
    else:
        _psql(pg_bin, port, superpassword, f'CREATE ROLE "{DB_ROLE}" WITH LOGIN PASSWORD {_literal(role_password)}')
        report(f"Created PostgreSQL role {DB_ROLE}")
    if _psql(pg_bin, port, superpassword, f"SELECT 1 FROM pg_database WHERE datname = {_literal(DB_NAME)}") != "1":
        _psql(pg_bin, port, superpassword, f'CREATE DATABASE "{DB_NAME}" OWNER "{DB_ROLE}" ENCODING \'UTF8\'')
        report(f"Created PostgreSQL database {DB_NAME}")


def build_env(existing: dict[str, str], *, port: int, pg_port: int, role_password: str, api_key: str) -> dict[str, str]:
    values = dict(existing)
    values.update(
        {
            "SERVER_NAME": "atlas-hcm-whatsapp",
            "SERVER_TYPE": "http",
            "SERVER_PORT": str(port),
            "SERVER_URL": f"http://127.0.0.1:{port}",
            "LOG_LEVEL": "ERROR,WARN,INFO",
            "LOG_COLOR": "false",
            "LOG_BAILEYS": "error",
            "DEL_INSTANCE": "false",
            "DATABASE_ENABLED": "true",
            "DATABASE_PROVIDER": "postgresql",
            "DATABASE_CONNECTION_URI": (
                f"postgresql://{DB_ROLE}:{quote(role_password, safe='')}@127.0.0.1:{pg_port}/{DB_NAME}?schema=public"
            ),
            "DATABASE_CONNECTION_CLIENT_NAME": "atlas_hcm",
            "DATABASE_SAVE_DATA_INSTANCE": "true",
            "DATABASE_SAVE_DATA_NEW_MESSAGE": "true",
            "DATABASE_SAVE_MESSAGE_UPDATE": "true",
            "DATABASE_SAVE_DATA_CONTACTS": "true",
            "DATABASE_SAVE_DATA_CHATS": "true",
            "CACHE_REDIS_ENABLED": "false",
            "CACHE_LOCAL_ENABLED": "true",
            "AUTHENTICATION_API_KEY": api_key,
            "AUTHENTICATION_EXPOSE_IN_FETCH_INSTANCES": "true",
            "WEBHOOK_GLOBAL_ENABLED": "false",
            "CONFIG_SESSION_PHONE_CLIENT": "ATLAS HCM",
            "CONFIG_SESSION_PHONE_NAME": "Chrome",
            "LANGUAGE": "en",
        }
    )
    return values


def run_prisma(node: Path, evo_dir: Path, env_values: dict[str, str], log_path: Path) -> None:
    cli = evo_dir / "node_modules" / "prisma" / "build" / "index.js"
    schema = evo_dir / "prisma" / "postgresql-schema.prisma"
    if not cli.is_file() or not schema.is_file():
        raise SetupError("E203", f"Prisma CLI or schema missing under {evo_dir}")
    env = dict(os.environ, **env_values)
    with log_path.open("a", encoding="utf-8") as log:
        result = subprocess.run(  # noqa: S603 - bundled node + prisma
            [str(node), str(cli), "migrate", "deploy", "--schema", str(schema)],
            cwd=evo_dir,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=600,
            check=False,
        )
    if result.returncode != 0:
        raise SetupError("E413", f"WhatsApp database migration failed (exit {result.returncode})", sublog=str(log_path))


def provision(
    *,
    evo_dir: Path,
    node: Path,
    pg_bin: Path,
    pg_port: int,
    superpassword: str,
    port: int,
    api_key: str,
    log_dir: Path,
    report: Callable[[str], None],
) -> None:
    env_path = evo_dir / ".env"
    existing = read_env(env_path)
    match = _URI_PASSWORD.search(existing.get("DATABASE_CONNECTION_URI", ""))
    role_password = match.group(1) if match else secrets.token_urlsafe(24)
    role_password = role_password.replace("%", "")  # never reuse a URL-encoded value
    ensure_database(pg_bin, pg_port, superpassword, role_password, report)
    values = build_env(existing, port=port, pg_port=pg_port, role_password=role_password, api_key=api_key)
    write_env(env_path, values)
    report(f"Wrote WhatsApp gateway settings ({env_path})")
    run_prisma(node, evo_dir, values, log_dir / "whatsapp-prisma.log")
    report("WhatsApp database migrations applied")
