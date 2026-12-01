"""Database provisioning: create, classify, migrate, apply SQL objects, seed through the app."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, Engine, make_url
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from airfare_management.setup.events import SetupError

# Applied after migrations, in order. Every script is CREATE OR ALTER / DROP-IF-EXISTS / MERGE.
SQL_SCRIPTS = (
    "atlas_aluminum/01_functions.sql",
    "atlas_aluminum/02_sp_calculate_entitlement.sql",
    "atlas_aluminum/03_views.sql",
    "atlas_aluminum/04_seed_policies.sql",
    "atlas_aluminum/05_modern_entitlement_engine.sql",
    "atlas_aluminum/06_allocation_statement.sql",
    "reporting_views.sql",
    "reporting_procedures.sql",
)
ATLAS_MARKER_TABLES = frozenset({"employees", "users", "companies"})
SYSTEM_DATABASES = frozenset(
    {"master", "model", "msdb", "tempdb", "distribution", "reportserver", "reportservertempdb", "ssisdb"}
)
MIN_SQL_MAJOR = 13  # SQL Server 2016
RECOVERY_MODELS = ("SIMPLE", "FULL", "BULK_LOGGED")

Report = Callable[[str], None]


def quote_name(name: str) -> str:
    return "[" + name.replace("]", "]]") + "]"


def _master_url(url: URL) -> URL:
    return url.set(database="master")


def classify_sql_error(exc: BaseException) -> SetupError:
    """Map driver errors to catalog codes the wizard and repair engine understand."""
    text_ = str(getattr(exc, "orig", exc))
    lowered = text_.lower()
    if "18456" in text_ or "login failed" in lowered:
        return SetupError("E302", f"SQL login failed: {text_}")
    if "data source name not found" in lowered or "can't open lib" in lowered or "im002" in lowered:
        return SetupError("E104", f"ODBC Driver 18 for SQL Server is not installed: {text_}")
    if "262" in text_ and "permission" in lowered or "create database permission denied" in lowered:
        return SetupError("E303", f"Missing SQL permission: {text_}")
    if "08001" in text_ or "timeout" in lowered or "network-related" in lowered or "tcp provider" in lowered:
        return SetupError("E301", f"Cannot reach SQL Server: {text_}")
    return SetupError("E301", f"SQL Server error: {text_}")


def server_facts(url: URL) -> dict[str, Any]:
    """Version, edition, login, roles and whether the target database exists."""
    engine = create_engine(_master_url(url), isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(64)), "
                    "CAST(SERVERPROPERTY('Edition') AS nvarchar(128)), SUSER_SNAME(), "
                    "IS_SRVROLEMEMBER('sysadmin'), IS_SRVROLEMEMBER('dbcreator'), DB_ID(:db)"
                ),
                {"db": url.database},
            ).one()
    except (DBAPIError, SQLAlchemyError) as exc:
        raise classify_sql_error(exc) from exc
    finally:
        engine.dispose()
    version = str(row[0])
    return {
        "version": version,
        "major": int(version.split(".")[0]),
        "edition": row[1],
        "login": row[2],
        "sysadmin": bool(row[3]),
        "dbcreator": bool(row[4]),
        "database_exists": row[5] is not None,
    }


def classify_database(engine: Engine) -> str:
    """'empty', 'atlas' (has migration history), 'atlas-unversioned', or 'foreign'."""
    with engine.connect() as conn:
        tables = set(inspect(conn).get_table_names(schema="dbo"))
    if not tables:
        return "empty"
    if "alembic_version" in tables:
        return "atlas"
    if ATLAS_MARKER_TABLES <= tables:
        return "atlas-unversioned"
    return "foreign"


def ensure_database(url: URL, recovery: str, report: Report) -> bool:
    """Create the database when missing. Returns True when it was created."""
    facts = server_facts(url)
    report(
        f"SQL Server {facts['version']} ({facts['edition']}) as {facts['login']}; "
        f"database {'exists' if facts['database_exists'] else 'missing'}"
    )
    if facts["major"] < MIN_SQL_MAJOR:
        raise SetupError("E306", f"SQL Server {facts['version']} is older than SQL Server 2016")
    if facts["database_exists"]:
        return False
    if not (facts["sysadmin"] or facts["dbcreator"]):
        raise SetupError("E303", f"Login {facts['login']} needs dbcreator or sysadmin to create the database")
    recovery = recovery.upper()
    if recovery not in RECOVERY_MODELS:
        raise SetupError("E500", f"Unknown recovery model {recovery}")
    name = quote_name(str(url.database))
    engine = create_engine(_master_url(url), isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql(f"CREATE DATABASE {name}")
            conn.exec_driver_sql(f"ALTER DATABASE {name} SET RECOVERY {recovery}")
            try:
                conn.exec_driver_sql(
                    f"ALTER DATABASE {name} MODIFY FILE "
                    f"(NAME = N'{str(url.database).replace(chr(39), chr(39) * 2)}', FILEGROWTH = 256MB)"
                )
            except (DBAPIError, SQLAlchemyError):
                report("File growth left at server default (logical file name differs)")
    except (DBAPIError, SQLAlchemyError) as exc:
        raise classify_sql_error(exc) from exc
    finally:
        engine.dispose()
    report(f"Created database {url.database} (recovery {recovery})")
    return True


def run_migrations(app_root: Path, report: Report) -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(app_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(app_root / "migrations"))
    try:
        command.upgrade(cfg, "head")
    except Exception as exc:  # noqa: BLE001 - every migration failure is E304
        raise SetupError("E304", f"Database migration failed: {exc}") from exc
    report("Migrations at head")


def split_batches(script: str) -> list[str]:
    return [b.strip() for b in script.replace("\r\n", "\n").split("\nGO\n") if b.strip()]


def apply_sql_objects(engine: Engine, sql_root: Path, report: Report) -> None:
    for relative in SQL_SCRIPTS:
        path = sql_root / relative
        if not path.is_file():
            raise SetupError("E203", f"SQL script missing from installation: {path}")
        try:
            with engine.begin() as conn:
                for batch in split_batches(path.read_text(encoding="utf-8-sig")):
                    conn.exec_driver_sql(batch)
        except (DBAPIError, SQLAlchemyError) as exc:
            raise SetupError("E304", f"{relative} failed: {exc}") from exc
        report(f"Applied {relative}")


def bootstrap_application(report: Report) -> None:
    """Import the API once: create_app() creates runtime tables, the admin, lookups and preferences."""
    try:
        if "airfare_management.api.main" in sys.modules:
            module = sys.modules["airfare_management.api.main"]
            module.create_app()
        else:
            importlib.import_module("airfare_management.api.main")
    except Exception as exc:  # noqa: BLE001
        raise SetupError("E304", f"Application bootstrap failed: {exc}") from exc
    report("Application tables, administrator and defaults ensured")


def backup_statement(database: str, path: str, *, compress: bool) -> str:
    options = "COPY_ONLY, INIT, CHECKSUM" + (", COMPRESSION" if compress else "")
    return f"BACKUP DATABASE {quote_name(database)} TO DISK = N'{path.replace(chr(39), chr(39) * 2)}' WITH {options}"


def backup_database(database_url: str, label: str, report: Report) -> str | None:
    """COPY_ONLY backup before an upgrade, written where the SQL Server service can always write.

    Returns the backup path, or None when the database does not exist yet (clean install).
    """
    url = make_url(database_url)
    if not url.database:
        raise SetupError("E302", "The database URL has no database name")
    safe_label = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in label)[:60]
    engine = create_engine(_master_url(url), isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            if conn.execute(text("SELECT DB_ID(:db)"), {"db": url.database}).scalar() is None:
                report(f"No backup needed: database {url.database} does not exist yet")
                return None
            folder = conn.execute(text("SELECT CAST(SERVERPROPERTY('InstanceDefaultBackupPath') AS nvarchar(512))")).scalar()
            if not folder:
                raise SetupError("E304", "SQL Server reports no default backup folder; set one in SQL Server settings")
            edition = str(conn.execute(text("SELECT CAST(SERVERPROPERTY('Edition') AS nvarchar(128))")).scalar())
            path = f"{str(folder).rstrip(chr(92))}\\{url.database}-{safe_label}.bak"
            conn.exec_driver_sql(backup_statement(str(url.database), path, compress="Express" not in edition))
    except SetupError:
        raise
    except (DBAPIError, SQLAlchemyError) as exc:
        err = classify_sql_error(exc)
        raise SetupError("E304" if err.code == "E301" else err.code, f"Backup before upgrade failed: {err}") from exc
    finally:
        engine.dispose()
    report(f"Backup written on the SQL Server host: {path}")
    return path


def grant_login_statements(login: str, database: str) -> list[str]:
    """Windows login for the service account, mapped to db_owner in the ATLAS database only."""
    literal = login.replace("'", "''")
    user = quote_name(login)
    return [
        f"IF SUSER_ID(N'{literal}') IS NULL CREATE LOGIN {user} FROM WINDOWS WITH DEFAULT_DATABASE = {quote_name(database)}",
        f"USE {quote_name(database)}",
        f"IF USER_ID(N'{literal}') IS NULL CREATE USER {user} FOR LOGIN {user}",
        f"IF IS_ROLEMEMBER(N'db_owner', N'{literal}') = 0 ALTER ROLE db_owner ADD MEMBER {user}",
    ]


def grant_service_login(database_url: str, login: str, report: Report) -> None:
    url = make_url(database_url)
    if url.query.get("Trusted_Connection") != "yes":
        report("SQL authentication in use: no Windows login needed for the service")
        return
    if not url.database or url.database.lower() in SYSTEM_DATABASES:
        raise SetupError("E305", f"Refusing to grant access to {url.database!r}")
    engine = create_engine(_master_url(url), isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            for statement in grant_login_statements(login, str(url.database)):
                conn.exec_driver_sql(statement)
    except (DBAPIError, SQLAlchemyError) as exc:
        err = classify_sql_error(exc)
        raise SetupError("E303" if err.code == "E301" else err.code, f"Cannot grant {login} access: {err}") from exc
    finally:
        engine.dispose()
    report(f"{login} can sign in to {url.database} (db_owner)")


def provision(database_url: str, app_root: Path, recovery: str, report: Report) -> dict[str, Any]:
    """Idempotent: safe for clean install, upgrade and repair."""
    url = make_url(database_url)
    if not url.database:
        raise SetupError("E302", "The database URL has no database name")
    if url.database.lower() in SYSTEM_DATABASES:
        raise SetupError("E305", f"{url.database} is a SQL Server system database. Choose another name.")
    created = ensure_database(url, recovery, report)
    engine = create_engine(url, pool_pre_ping=True)
    try:
        state = classify_database(engine)
        report(f"Database state: {state}")
        if state == "foreign":
            raise SetupError(
                "E305",
                f"Database {url.database} already contains tables that are not ATLAS tables. "
                "Choose another database name.",
            )
        if state == "atlas-unversioned":
            raise SetupError(
                "E307",
                f"Database {url.database} holds ATLAS tables without migration history; "
                "it needs a manual baseline before Setup can upgrade it.",
            )
        run_migrations(app_root, report)
        apply_sql_objects(engine, app_root / "sql", report)
    finally:
        engine.dispose()
    bootstrap_application(report)
    return {"created": created, "state": state, "database": url.database}
