"""Operational backup catalog and logical/native restore helpers.

Inspired by open-source DBManager patterns (list + SHA-256 + confirm restore)
and ATLAS Companies backup/restore UX, adapted for HCM Airfare.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from airfare_management.domain.models import DomainError
from airfare_management.infrastructure.database import EmployeeRow
from airfare_management.infrastructure.schema import (
    CompanyRow,
    DocumentRow,
    EntitlementRateRow,
    EssRequestRow,
    LoanInstallmentRow,
    LoanPaymentRow,
    LoanRow,
    LookupRow,
    OpeningBalanceRow,
    PreferenceRow,
    TicketRow,
    UserRow,
)

LOGICAL_FORMAT = "hcm-airfare-logical-v1"
SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
SAFE_DB_IDENT = re.compile(r"^[A-Za-z0-9_]+$")


def _quote_mssql_database(name: str) -> str:
    """Validate and bracket a SQL Server database identifier."""
    if not SAFE_DB_IDENT.fullmatch(name):
        raise DomainError("invalid_database", "Unsafe database name.")
    return f"[{name}]"


def _sqlcmd_candidates() -> list[str]:
    """Prefer go-sqlcmd (ODBC 18) over legacy sqlcmd (hard-requires ODBC 17)."""
    found: list[str] = []
    for name in ("go-sqlcmd", "sqlcmd"):
        path = shutil.which(name)
        if path and path not in found:
            found.append(path)
    return found or ["sqlcmd"]


def _run_sqlcmd(*, host: str, user: str, password: str, query: str) -> subprocess.CompletedProcess[str]:
    """Run sqlcmd without putting the password on the process argv.

    Legacy ``sqlcmd`` from Client SDK ODBC\\170 binds to ODBC Driver 17. Machines that
    only have Driver 18 fail with IM002 — prefer pyodbc (``_execute_mssql_batches``) and
    only use this as a last resort (go-sqlcmd when available).
    """
    env = {**os.environ, "SQLCMDPASSWORD": password}
    last: subprocess.CompletedProcess[str] | None = None
    for exe in _sqlcmd_candidates():
        last = subprocess.run(
            [exe, "-S", host, "-U", user, "-C", "-b", "-Q", query],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if last.returncode == 0:
            return last
        blob = f"{last.stderr or ''}{last.stdout or ''}".lower()
        # Try next binary when the classic driver-17 sqlcmd cannot load.
        if "driver 17" in blob or "data source name not found" in blob:
            continue
        return last
    assert last is not None
    return last


@dataclass(frozen=True, slots=True)
class BackupInfo:
    """One backup file in the catalog."""

    file_name: str
    path: str
    kind: str
    size_bytes: int
    created_at: str
    sha256: str


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    raise TypeError(f"Cannot serialize {type(value)!r}")


def ensure_backup_root(root: str | Path) -> Path:
    """Create the backup directory if missing and return it."""
    path = Path(root).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def sha256_file(path: Path) -> str:
    """Return the hex SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _kind_for(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return "logical"
    if suffix == ".bak":
        return "mssql"
    return "other"


def list_backups(root: str | Path) -> list[BackupInfo]:
    """List .json and .bak backups newest first."""
    directory = ensure_backup_root(root)
    rows: list[BackupInfo] = []
    for path in directory.iterdir():
        if not path.is_file() or path.suffix.lower() not in {".json", ".bak"}:
            continue
        created = datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat()
        rows.append(
            BackupInfo(
                file_name=path.name,
                path=str(path),
                kind=_kind_for(path),
                size_bytes=path.stat().st_size,
                created_at=created,
                sha256=sha256_file(path),
            )
        )
    return sorted(rows, key=lambda item: item.created_at, reverse=True)


def resolve_backup_file(root: str | Path, file_name: str) -> Path:
    """Resolve a backup file name under the root, rejecting path traversal."""
    safe = Path(file_name).name
    if safe != file_name or ".." in file_name:
        raise DomainError("invalid_backup", "Backup file name is invalid.")
    path = (ensure_backup_root(root) / safe).resolve()
    root_path = ensure_backup_root(root)
    if not str(path).startswith(str(root_path)) or not path.is_file():
        raise DomainError("not_found", "Backup file not found.")
    return path


def normalize_backup_root(path_text: str) -> Path:
    """Validate a user-chosen backup folder, create it, and prove it is writable."""
    raw = (path_text or "").strip().strip('"').strip("'")
    if not raw:
        raise DomainError("invalid_backup_root", "Enter a folder path for backups.")
    path = Path(raw).expanduser()
    path = path.resolve() if path.is_absolute() else (Path.cwd() / path).resolve()
    if len(path.parts) < 2:
        raise DomainError(
            "invalid_backup_root",
            "Choose a full folder path (for example C:\\HCM Airfare\\var\\backups).",
        )
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".atlas_backup_write_ok"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except OSError as error:
        raise DomainError(
            "invalid_backup_root",
            f"Cannot write to backup folder: {error}",
        ) from error
    return path


def persist_backup_root(path: Path, config: Any) -> str:
    """Update live settings + AIRFARE_BACKUP_ROOT in the service .env when present."""
    resolved = str(path)
    config.backup_root = resolved
    os.environ["AIRFARE_BACKUP_ROOT"] = resolved
    try:
        from airfare_management.setup.config_writer import read_env, write_env
        from airfare_management.whatsapp.port_ops import resolve_runtime_env_path

        env_path = resolve_runtime_env_path(config)
        if env_path is not None and env_path.is_file():
            values = read_env(env_path)
            values["AIRFARE_BACKUP_ROOT"] = resolved
            write_env(env_path, values)
    except Exception:  # noqa: BLE001 — path still applies for this process
        pass
    return resolved


def _path_is_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".atlas_backup_write_ok"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _windows_drives() -> list[dict[str, Any]]:
    drives: list[dict[str, Any]] = []
    if os.name != "nt":
        root = Path("/")
        drives.append(
            {
                "name": "/",
                "path": str(root),
                "kind": "drive",
                "writable": _path_is_writable(root),
            }
        )
        return drives
    import string

    for letter in string.ascii_uppercase:
        root = Path(f"{letter}:\\")
        if not root.exists():
            continue
        drives.append(
            {
                "name": f"{letter}:",
                "path": str(root),
                "kind": "drive",
                "writable": _path_is_writable(root),
            }
        )
    return drives


def backup_folder_presets(current_root: str | Path | None = None) -> list[dict[str, Any]]:
    """Smart quick-picks for the folder browser (default catalog, Desktop, Documents, D:)."""
    candidates: list[tuple[str, Path]] = []
    if current_root:
        try:
            candidates.append(("Current catalog", Path(str(current_root)).resolve()))
        except OSError:
            pass
    candidates.extend(
        [
            ("App default", Path(r"C:\HCM Airfare\var\backups")),
            ("Desktop", Path.home() / "Desktop" / "ATLAS-HCM-Backups"),
            ("Documents", Path.home() / "Documents" / "ATLAS-HCM-Backups"),
            ("D: ATLAS data", Path(r"D:\ATLAS-HCM-Data\backups")),
            ("ProgramData", Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "ATLAS HCM" / "backups"),
        ]
    )
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for label, path in candidates:
        try:
            resolved = path.resolve() if path.exists() or path.parent.exists() else path
        except OSError:
            resolved = path
        key = str(resolved).casefold()
        if key in seen:
            continue
        seen.add(key)
        exists = resolved.exists()
        writable = _path_is_writable(resolved) if (exists or resolved.parent.exists()) else False
        out.append(
            {
                "label": label,
                "path": str(resolved),
                "exists": exists,
                "writable": writable,
            }
        )
    return out


def browse_backup_folders(
    path_text: str | None = None,
    *,
    current_root: str | Path | None = None,
) -> dict[str, Any]:
    """List server folders for the Backup folder picker (admin-only UI).

    Browsers cannot open a native Windows folder dialog for *server* paths that SQL Server
    must write to — so the API exposes a guided explorer instead (drives, breadcrumbs, children).
    """
    raw = (path_text or "").strip().strip('"').strip("'")
    if not raw:
        # Start at current catalog parent or C:\
        if current_root:
            try:
                start = Path(str(current_root)).resolve()
                target = start if start.is_dir() else start.parent
            except OSError:
                target = Path("C:\\") if os.name == "nt" else Path("/")
        else:
            target = Path("C:\\") if os.name == "nt" else Path("/")
    else:
        target = Path(raw).expanduser()
        try:
            target = target.resolve()
        except OSError as error:
            raise DomainError("invalid_backup_root", f"Cannot open folder: {error}") from error

    if target.is_file():
        target = target.parent
    if not target.exists():
        # Smart presets (Desktop/Documents/…) may not exist yet — create on browse.
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise DomainError(
                "invalid_backup_root",
                f"Folder not found and could not be created: {error}",
            ) from error
    if not target.is_dir():
        raise DomainError("invalid_backup_root", f"Not a folder: {target}")

    # Breadcrumbs
    crumbs: list[dict[str, str]] = []
    try:
        parts = target.parts
        if os.name == "nt" and parts:
            acc = Path(parts[0] + ("\\" if not parts[0].endswith("\\") else ""))
            crumbs.append({"name": parts[0].rstrip("\\"), "path": str(acc)})
            for part in parts[1:]:
                acc = acc / part
                crumbs.append({"name": part, "path": str(acc)})
        else:
            acc = Path("/")
            crumbs.append({"name": "/", "path": "/"})
            for part in parts[1:]:
                acc = acc / part
                crumbs.append({"name": part, "path": str(acc)})
    except Exception:  # noqa: BLE001
        crumbs = [{"name": target.name or str(target), "path": str(target)}]

    children: list[dict[str, Any]] = []
    try:
        entries = sorted(target.iterdir(), key=lambda p: p.name.casefold())
    except OSError as error:
        raise DomainError("invalid_backup_root", f"Cannot list folder: {error}") from error
    for entry in entries[:400]:
        if not entry.is_dir():
            continue
        # Skip obvious noise / reparse noise for a cleaner picker
        name = entry.name
        if name.startswith(".") and name not in {".", ".."}:
            continue
        try:
            children.append(
                {
                    "name": name,
                    "path": str(entry.resolve()),
                    "kind": "folder",
                }
            )
        except OSError:
            children.append({"name": name, "path": str(entry), "kind": "folder"})

    parent = str(target.parent) if target.parent != target else None
    return {
        "path": str(target),
        "parent": parent,
        "writable": _path_is_writable(target),
        "breadcrumbs": crumbs,
        "folders": children,
        "drives": _windows_drives(),
        "presets": backup_folder_presets(current_root),
        "backup_count": _count_backup_files(target),
    }


def _count_backup_files(folder: Path) -> int:
    try:
        return sum(
            1
            for p in folder.iterdir()
            if p.is_file() and p.suffix.lower() in {".bak", ".json"}
        )
    except OSError:
        return 0


def create_backup_subfolder(parent_text: str, name: str) -> dict[str, Any]:
    """Create a new subfolder under an existing browsable directory."""
    parent = normalize_backup_root(parent_text)
    cleaned = SAFE_NAME.sub("_", (name or "").strip()).strip("._")
    if not cleaned:
        raise DomainError("invalid_backup_root", "Enter a folder name.")
    if len(cleaned) > 80:
        raise DomainError("invalid_backup_root", "Folder name is too long.")
    dest = (parent / cleaned).resolve()
    if not str(dest).startswith(str(parent)):
        raise DomainError("invalid_backup_root", "Invalid folder name.")
    dest.mkdir(parents=False, exist_ok=False)
    return {"path": str(dest), "name": dest.name}


def reveal_backup_folder(path_text: str) -> dict[str, Any]:
    """Open the folder in Windows Explorer (local admin convenience)."""
    path = Path(path_text).expanduser()
    try:
        path = path.resolve()
    except OSError as error:
        raise DomainError("invalid_backup_root", f"Cannot open folder: {error}") from error
    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        subprocess.Popen(  # noqa: S603
            ["explorer", str(path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        subprocess.Popen(  # noqa: S603
            ["xdg-open", str(path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return {"status": "opened", "path": str(path)}


_MAX_UPLOAD_BYTES = 4 * 1024 * 1024 * 1024  # 4 GiB


def import_uploaded_backup(root: str | Path, file_name: str, content: bytes) -> BackupInfo:
    """Save an uploaded .bak / .json into the catalog (download / copy / foreign host)."""
    safe = Path(file_name).name
    suffix = Path(safe).suffix.lower()
    if suffix not in {".bak", ".json"}:
        raise DomainError(
            "invalid_backup",
            "Upload a .bak (native MSSQL) or .json (logical) backup file.",
        )
    if not content:
        raise DomainError("invalid_backup", "Uploaded backup is empty.")
    if len(content) > _MAX_UPLOAD_BYTES:
        raise DomainError("invalid_backup", "Backup file is too large to upload (max 4 GB).")
    directory = ensure_backup_root(root)
    dest = directory / safe
    if dest.exists():
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        dest = directory / f"{dest.stem}-{stamp}{dest.suffix}"
    dest.write_bytes(content)
    return BackupInfo(
        file_name=dest.name,
        path=str(dest),
        kind=_kind_for(dest),
        size_bytes=dest.stat().st_size,
        created_at=datetime.now(UTC).isoformat(),
        sha256=sha256_file(dest),
    )


def _row_dict(item: object, fields: tuple[str, ...]) -> dict[str, Any]:
    return {name: getattr(item, name) for name in fields}


def export_logical_payload(session: Session) -> dict[str, Any]:
    """Serialize operational tables into a portable JSON document."""
    return {
        "format": LOGICAL_FORMAT,
        "created_at": datetime.now(UTC).isoformat(),
        "tables": {
            "companies": [
                _row_dict(item, ("id", "code", "name", "currency", "active"))
                for item in session.scalars(select(CompanyRow).order_by(CompanyRow.code))
            ],
            "lookups": [
                _row_dict(
                    item, ("id", "lookup_type", "code", "name", "active", "version")
                )
                for item in session.scalars(
                    select(LookupRow).where(LookupRow.deleted_at.is_(None)).order_by(
                        LookupRow.lookup_type, LookupRow.code
                    )
                )
            ],
            "employees": [
                _row_dict(
                    item,
                    (
                        "id",
                        "company_id",
                        "code",
                        "full_name",
                        "join_date",
                        "department",
                        "branch",
                        "pay_group",
                        "repair_center",
                        "designation",
                        "nationality",
                        "passport_no",
                        "email",
                        "custom_airfare_rate",
                        "max_entitlement_cap_rate",
                        "active",
                        "version",
                    ),
                )
                for item in session.scalars(
                    select(EmployeeRow).where(EmployeeRow.deleted_at.is_(None)).order_by(
                        EmployeeRow.code
                    )
                )
            ],
            "opening_balances": [
                _row_dict(
                    item,
                    (
                        "id",
                        "employee_id",
                        "balance_year",
                        "opening_days",
                        "paid_days",
                        "opening_amount",
                        "maximum_payout",
                        "version",
                    ),
                )
                for item in session.scalars(
                    select(OpeningBalanceRow).where(OpeningBalanceRow.deleted_at.is_(None))
                )
            ],
            "entitlement_rates": [
                _row_dict(
                    item,
                    (
                        "id",
                        "scope_type",
                        "scope_id",
                        "amount",
                        "effective_from",
                        "effective_to",
                        "cap_amount",
                        "version",
                    ),
                )
                for item in session.scalars(
                    select(EntitlementRateRow).where(EntitlementRateRow.deleted_at.is_(None))
                )
            ],
            "preferences": [
                _row_dict(
                    item,
                    (
                        "id",
                        "scope_type",
                        "scope_id",
                        "preference_key",
                        "value",
                        "is_locked",
                        "version",
                    ),
                )
                for item in session.scalars(
                    select(PreferenceRow).where(PreferenceRow.deleted_at.is_(None))
                )
            ],
            "tickets": [
                _row_dict(
                    item,
                    (
                        "id",
                        "employee_id",
                        "travel_date",
                        "origin_code",
                        "destination_code",
                        "ticket_cost",
                        "entitlement",
                        "company_paid",
                        "excess_handling",
                        "status",
                        "notes",
                        "ticket_number",
                        "version",
                    ),
                )
                for item in session.scalars(
                    select(TicketRow).where(TicketRow.deleted_at.is_(None))
                )
            ],
            "loans": [
                _row_dict(
                    item,
                    (
                        "id",
                        "employee_id",
                        "source_ticket_id",
                        "principal",
                        "annual_rate",
                        "installments",
                        "monthly_installment",
                        "outstanding",
                        "status",
                        "deferred_until",
                        "first_due_date",
                        "loan_number",
                        "version",
                    ),
                )
                for item in session.scalars(select(LoanRow).where(LoanRow.deleted_at.is_(None)))
            ],
            "loan_payments": [
                _row_dict(item, ("id", "loan_id", "amount", "paid_on", "reference", "version"))
                for item in session.scalars(
                    select(LoanPaymentRow).where(LoanPaymentRow.deleted_at.is_(None))
                )
            ],
            "loan_installments": [
                _row_dict(
                    item,
                    (
                        "id",
                        "loan_id",
                        "number",
                        "due_date",
                        "opening_balance",
                        "principal",
                        "interest",
                        "payment",
                        "closing_balance",
                        "version",
                    ),
                )
                for item in session.scalars(
                    select(LoanInstallmentRow).where(LoanInstallmentRow.deleted_at.is_(None))
                )
            ],
            "ess_requests": [
                _row_dict(
                    item,
                    (
                        "id",
                        "employee_id",
                        "request_type",
                        "travel_date",
                        "origin_code",
                        "destination_code",
                        "status",
                        "notes",
                        "version",
                        "trip_type",
                        "return_date",
                        "leave_start_date",
                        "leave_end_date",
                        "ticket_id",
                        "created_at",
                        "deleted_at",
                    ),
                )
                # Deleted requests are kept too: their notes are the approval/edit/delete history.
                for item in session.scalars(
                    select(EssRequestRow).where(
                        EssRequestRow.employee_id.in_(
                            select(EmployeeRow.id).where(EmployeeRow.deleted_at.is_(None))
                        )
                    )
                )
            ],
            "documents": [
                _row_dict(
                    item,
                    (
                        "id",
                        "document_number",
                        "kind",
                        "employee_id",
                        "template_key",
                        "title",
                        "status",
                        "params",
                        "pdf_key",
                        "issued_at",
                        "issued_by",
                        "version",
                    ),
                )
                for item in session.scalars(
                    select(DocumentRow).where(DocumentRow.deleted_at.is_(None))
                )
            ],
        },
    }


def create_logical_backup(session: Session, root: str | Path, label: str = "HCM") -> BackupInfo:
    """Write a logical JSON backup and return catalog metadata."""
    directory = ensure_backup_root(root)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    safe_label = SAFE_NAME.sub("_", label) or "HCM"
    path = directory / f"{safe_label}-logical-{stamp}.json"
    payload = export_logical_payload(session)
    path.write_text(json.dumps(payload, default=_json_default, indent=2), encoding="utf-8")
    return BackupInfo(
        file_name=path.name,
        path=str(path),
        kind="logical",
        size_bytes=path.stat().st_size,
        created_at=datetime.now(UTC).isoformat(),
        sha256=sha256_file(path),
    )


def prune_backups(root: str | Path, retention_days: int) -> int:
    """Delete backup files older than retention_days. Returns deleted count."""
    if retention_days <= 0:
        return 0
    cutoff = datetime.now(UTC).timestamp() - retention_days * 86400
    deleted = 0
    for path in ensure_backup_root(root).iterdir():
        if path.is_file() and path.suffix.lower() in {".json", ".bak"} and path.stat().st_mtime < cutoff:
            path.unlink(missing_ok=True)
            deleted += 1
    return deleted


def _database_name_from_url(database_url: str) -> str:
    match = re.search(r"/([^/?]+)(?:\?|$)", database_url.split("@")[-1])
    return match.group(1) if match else "HCM_Airfare_Management"


def _is_mssql(database_url: str) -> bool:
    return database_url.startswith("mssql")


def parse_mssql_url(database_url: str) -> dict[str, str | None]:
    """Extract server/user/password/database from a SQLAlchemy MSSQL URL."""
    from urllib.parse import unquote

    parsed = urlparse(database_url)
    server = parsed.hostname or "127.0.0.1"
    if parsed.port:
        server = f"{server},{parsed.port}"
    return {
        "server": server,
        "user": unquote(parsed.username) if parsed.username else None,
        "password": unquote(parsed.password) if parsed.password else None,
        "database": _database_name_from_url(database_url),
    }


def _rewrite_database_in_url(database_url: str, database: str) -> str:
    """Point a SQLAlchemy MSSQL URL at another catalog (typically ``master`` for RESTORE)."""
    parsed = urlparse(database_url)
    return urlunparse(parsed._replace(path=f"/{database}"))


def resolve_mssql_login(
    database_url: str,
    *,
    db_user: str | None,
    db_password: str | None,
    server: str | None = None,
) -> tuple[str, str, str, str]:
    """Prefer explicit AIRFARE_DB_* values, otherwise parse AIRFARE_DATABASE_URL."""
    parsed = parse_mssql_url(database_url)
    user = (db_user or parsed["user"] or "").strip()
    password = db_password if db_password not in (None, "") else (parsed["password"] or "")
    # Prefer URL host unless an explicit backup login pair is configured.
    if db_user and server:
        host = server.strip()
    else:
        host = str(parsed["server"] or server or "127.0.0.1").strip()
    database = str(parsed["database"] or "HCM_Airfare_Management")
    if not user or password is None or str(password) == "":
        raise DomainError(
            "credentials_required",
            "Native MSSQL backup needs SQL login. Put user:password in AIRFARE_DATABASE_URL "
            "(the same URL the API uses), or set AIRFARE_DB_USER and AIRFARE_DB_PASSWORD.",
        )
    return user, str(password), host, database


def _execute_mssql_batches(database_url: str, batches: list[str]) -> None:
    """Run T-SQL that cannot live in a transaction (BACKUP/RESTORE) via pyodbc autocommit.

    Always connect through the app's ODBC driver (Driver 18 on this host). Prefer
    ``master`` for RESTORE so we are not holding a session on the database being replaced
    (Microsoft / SSMS: close connections, then WITH REPLACE).
    """
    from sqlalchemy import create_engine

    engine = create_engine(database_url, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            raw = connection.connection.dbapi_connection
            cursor = raw.cursor()
            try:
                for batch in batches:
                    cursor.execute(batch)
                    while cursor.nextset():
                        pass
            finally:
                cursor.close()
    finally:
        engine.dispose()


def _execute_mssql_query(database_url: str, sql: str) -> tuple[list[str], list[tuple[Any, ...]]]:
    """Run a result-producing T-SQL batch (FILELISTONLY / HEADERONLY / SELECT)."""
    from sqlalchemy import create_engine

    engine = create_engine(database_url, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            raw = connection.connection.dbapi_connection
            cursor = raw.cursor()
            try:
                cursor.execute(sql)
                columns = [col[0] for col in (cursor.description or [])]
                rows = [tuple(row) for row in cursor.fetchall()]
                while cursor.nextset():
                    pass
                return columns, rows
            finally:
                cursor.close()
    finally:
        engine.dispose()


def _mssql_admin_url(database_url: str) -> str:
    """URL aimed at ``master`` — required for RESTORE / exclusive access."""
    return _rewrite_database_in_url(database_url, "master")


def _row_map(columns: list[str], row: tuple[Any, ...]) -> dict[str, Any]:
    return {str(columns[i]): row[i] for i in range(min(len(columns), len(row)))}


def _assert_backup_version_compatible(admin_url: str, bak_escaped: str) -> None:
    """Reject newer-engine .bak on older SQL Server (Microsoft compatibility rule)."""
    try:
        columns, rows = _execute_mssql_query(
            admin_url, f"RESTORE HEADERONLY FROM DISK = N'{bak_escaped}'"
        )
    except Exception:  # noqa: BLE001 — older hosts may lack HEADERONLY details
        return
    if not rows:
        return
    header = _row_map(columns, rows[0])
    bak_major = header.get("SoftwareVersionMajor")
    try:
        bak_major_i = int(bak_major) if bak_major is not None else 0
    except (TypeError, ValueError):
        bak_major_i = 0
    try:
        _cols, server_rows = _execute_mssql_query(
            admin_url, "SELECT CAST(SERVERPROPERTY('ProductMajorVersion') AS int)"
        )
        server_major = int(server_rows[0][0]) if server_rows else 0
    except Exception:  # noqa: BLE001
        return
    if bak_major_i and server_major and bak_major_i > server_major:
        raise DomainError(
            "version_incompatible",
            f"This backup was taken on SQL Server major version {bak_major_i}; "
            f"this server is {server_major}. SQL Server cannot restore a newer .bak "
            "onto an older engine — use logical JSON restore, or restore on equal/newer SQL.",
        )


def _sql_data_directory(admin_url: str, database: str) -> Path:
    """Folder for data files — existing DB path, else model DB path (SSMS MOVE pattern)."""
    db_ident = database.replace("'", "''")
    try:
        _cols, rows = _execute_mssql_query(
            admin_url,
            "SELECT TOP (1) physical_name FROM sys.master_files "
            f"WHERE database_id = DB_ID(N'{db_ident}') AND type = 0 "
            "ORDER BY file_id",
        )
        if rows and rows[0][0]:
            return Path(str(rows[0][0])).resolve().parent
    except Exception:  # noqa: BLE001
        pass
    try:
        _cols, rows = _execute_mssql_query(
            admin_url,
            "SELECT TOP (1) physical_name FROM sys.master_files "
            "WHERE database_id = DB_ID(N'model') AND type = 0 ORDER BY file_id",
        )
        if rows and rows[0][0]:
            return Path(str(rows[0][0])).resolve().parent
    except Exception:  # noqa: BLE001
        pass
    return Path(r"C:\Program Files\Microsoft SQL Server\MSSQL15.MSSQLSERVER\MSSQL\DATA")


def _restore_move_fragment(admin_url: str, bak_escaped: str, database: str) -> str:
    """Build ``MOVE …`` clauses so cross-path / cross-version restores land in local DATA."""
    try:
        columns, rows = _execute_mssql_query(
            admin_url, f"RESTORE FILELISTONLY FROM DISK = N'{bak_escaped}'"
        )
    except Exception:  # noqa: BLE001
        return ""
    if not rows:
        return ""
    target_dir = _sql_data_directory(admin_url, database)
    target_dir.mkdir(parents=True, exist_ok=True)
    used_names: set[str] = set()
    moves: list[str] = []
    for row in rows:
        item = _row_map(columns, row)
        logical = str(item.get("LogicalName") or "").strip()
        if not logical:
            continue
        typ = str(item.get("Type") or "").strip().upper()
        physical = str(item.get("PhysicalName") or "")
        suffix = Path(physical).suffix.lower() if physical else ""
        if not suffix:
            suffix = ".mdf" if typ == "D" else ".ldf" if typ == "L" else ".ndf"
        base = f"{SAFE_NAME.sub('_', database)}_{SAFE_NAME.sub('_', logical)}{suffix}"
        dest_name = base
        n = 2
        while dest_name.casefold() in used_names:
            dest_name = f"{Path(base).stem}_{n}{suffix}"
            n += 1
        used_names.add(dest_name.casefold())
        dest = (target_dir / dest_name).resolve()
        logical_sql = logical.replace("'", "''")
        dest_sql = str(dest).replace("'", "''")
        moves.append(f"MOVE N'{logical_sql}' TO N'{dest_sql}'")
    return ", ".join(moves)


def _format_mssql_error(primary: BaseException, fallback: subprocess.CompletedProcess[str] | None) -> str:
    parts = [str(primary).strip()]
    if fallback is not None:
        for chunk in (fallback.stderr, fallback.stdout):
            text = (chunk or "").strip()
            if text:
                parts.append(text)
    detail = " | ".join(p for p in parts if p)
    lowered = detail.lower()
    if "driver 17" in lowered or "data source name not found" in lowered:
        detail += (
            " — Install ODBC Driver 17 only if you rely on legacy sqlcmd; "
            "Atlas restores via ODBC Driver 18 + master. Restart the API after this fix."
        )
    return detail[:500]


def create_native_mssql_backup(
    *,
    database_url: str,
    root: str | Path,
    db_user: str | None,
    db_password: str | None,
    server: str = "127.0.0.1",
) -> BackupInfo:
    """Create a native SQL Server .bak using the app connection (pyodbc) or sqlcmd fallback."""
    if not _is_mssql(database_url):
        raise DomainError(
            "native_unavailable",
            "Native MSSQL backup requires an mssql+pyodbc database URL.",
        )
    user, password, host, database = resolve_mssql_login(
        database_url, db_user=db_user, db_password=db_password, server=server or None
    )
    directory = ensure_backup_root(root)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    path = directory / f"{SAFE_NAME.sub('_', database)}-{stamp}.bak"
    escaped = str(path).replace("'", "''")
    db_ident = _quote_mssql_database(database)
    admin_url = _mssql_admin_url(database_url)
    # Prefer compressed + checksum; Express / older editions may reject COMPRESSION.
    backup_variants = [
        (
            f"BACKUP DATABASE {db_ident} TO DISK = N'{escaped}' "
            "WITH COPY_ONLY, COMPRESSION, CHECKSUM, INIT, STATS = 10"
        ),
        (
            f"BACKUP DATABASE {db_ident} TO DISK = N'{escaped}' "
            "WITH COPY_ONLY, CHECKSUM, INIT, STATS = 10"
        ),
        (
            f"BACKUP DATABASE {db_ident} TO DISK = N'{escaped}' "
            "WITH COPY_ONLY, INIT, STATS = 10"
        ),
    ]
    verify_sql = f"RESTORE VERIFYONLY FROM DISK = N'{escaped}' WITH CHECKSUM"
    verify_plain = f"RESTORE VERIFYONLY FROM DISK = N'{escaped}'"
    last_error: BaseException | None = None
    for backup_sql in backup_variants:
        try:
            _execute_mssql_batches(admin_url, [backup_sql])
            try:
                _execute_mssql_batches(admin_url, [verify_sql])
            except Exception:  # noqa: BLE001 — checksum optional on older sets
                _execute_mssql_batches(admin_url, [verify_plain])
            last_error = None
            break
        except Exception as error:  # noqa: BLE001
            last_error = error
            path.unlink(missing_ok=True)
    if last_error is not None:
        # Last resort: sqlcmd / go-sqlcmd (may fail on Driver-18-only hosts).
        backup_sql = backup_variants[-1]
        completed = _run_sqlcmd(
            host=host,
            user=user,
            password=password,
            query=f"{backup_sql}; {verify_plain};",
        )
        if completed.returncode != 0 or not path.is_file():
            detail = _format_mssql_error(last_error, completed)
            raise DomainError("backup_failed", f"Native MSSQL backup failed: {detail}") from last_error
    if not path.is_file():
        raise DomainError(
            "backup_failed",
            "Native backup finished without creating a .bak file. "
            "Check that the SQL Server service account can write to the backup folder.",
        )
    return BackupInfo(
        file_name=path.name,
        path=str(path),
        kind="mssql",
        size_bytes=path.stat().st_size,
        created_at=datetime.now(UTC).isoformat(),
        sha256=sha256_file(path),
    )


def restore_native_mssql(
    *,
    database_url: str,
    backup_path: Path,
    db_user: str | None,
    db_password: str | None,
    server: str = "127.0.0.1",
) -> dict[str, Any]:
    """Restore a native .bak after exclusive access (WITH REPLACE).

    Research (Microsoft RESTORE / SSMS Options):
    - Connect to ``master``, close other connections (SINGLE_USER + ROLLBACK),
      then ``WITH REPLACE`` (and ``RECOVERY``).
    - ``CHECKSUM`` is preferred when the backup was taken with checksum; older /
      cross-version sets may omit it — retry without CHECKSUM.
    - Restoring a **newer** SQL Server backup onto an **older** engine is rejected by
      SQL Server itself; older → newer (same or higher major) is the supported direction.
    """
    if not _is_mssql(database_url):
        raise DomainError("native_unavailable", "Native restore requires MSSQL.")
    if backup_path.suffix.lower() != ".bak":
        raise DomainError("invalid_backup", "Native restore requires a .bak file.")
    if not backup_path.is_file():
        raise DomainError("not_found", f"Backup file not found: {backup_path.name}")
    user, password, host, database = resolve_mssql_login(
        database_url, db_user=db_user, db_password=db_password, server=server or None
    )
    escaped = str(backup_path.resolve()).replace("'", "''")
    db_ident = _quote_mssql_database(database)
    admin_url = _mssql_admin_url(database_url)
    _assert_backup_version_compatible(admin_url, escaped)
    move_fragment = _restore_move_fragment(admin_url, escaped, database)
    # Microsoft: WITH REPLACE + RECOVERY; MOVE when paths differ across versions/hosts.
    base_options = ["REPLACE", "RECOVERY"]
    option_sets: list[list[str]] = [
        [*base_options, "CHECKSUM"],
        list(base_options),
    ]
    last_error: BaseException | None = None
    for extras in option_sets:
        with_parts = list(extras)
        if move_fragment:
            with_parts.append(move_fragment)
        with_clause = "WITH " + ", ".join(with_parts)
        batches = [
            f"IF DB_ID(N'{database}') IS NOT NULL "
            f"ALTER DATABASE {db_ident} SET SINGLE_USER WITH ROLLBACK IMMEDIATE",
            f"RESTORE DATABASE {db_ident} FROM DISK = N'{escaped}' {with_clause}",
            f"ALTER DATABASE {db_ident} SET MULTI_USER",
        ]
        try:
            _execute_mssql_batches(admin_url, batches)
            last_error = None
            break
        except Exception as error:  # noqa: BLE001
            last_error = error
            # Best-effort: never leave the DB stuck in single-user after a failed attempt.
            try:
                _execute_mssql_batches(
                    admin_url, [f"ALTER DATABASE {db_ident} SET MULTI_USER"]
                )
            except Exception:  # noqa: BLE001
                pass
    if last_error is not None:
        with_clause = "WITH REPLACE, RECOVERY" + (f", {move_fragment}" if move_fragment else "")
        batches = [
            f"IF DB_ID(N'{database}') IS NOT NULL "
            f"ALTER DATABASE {db_ident} SET SINGLE_USER WITH ROLLBACK IMMEDIATE",
            f"RESTORE DATABASE {db_ident} FROM DISK = N'{escaped}' {with_clause}",
            f"ALTER DATABASE {db_ident} SET MULTI_USER",
        ]
        completed = _run_sqlcmd(
            host=host, user=user, password=password, query=";\n".join(batches) + ";"
        )
        if completed.returncode != 0:
            detail = _format_mssql_error(last_error, completed)
            raise DomainError(
                "restore_failed", f"Native MSSQL restore failed: {detail}"
            ) from last_error
    return {
        "status": "restored",
        "kind": "mssql",
        "database": database,
        "file_name": backup_path.name,
        "moved_files": bool(move_fragment),
    }


def restore_logical_backup(
    session: Session,
    backup_path: Path,
    *,
    erase_fn: Any,
    seed_preferences_fn: Any,
) -> dict[str, Any]:
    """Replace operational data from a logical JSON backup."""
    if backup_path.suffix.lower() != ".json":
        raise DomainError("invalid_backup", "Logical restore requires a .json backup.")
    payload = json.loads(backup_path.read_text(encoding="utf-8"))
    if payload.get("format") != LOGICAL_FORMAT:
        raise DomainError("invalid_backup", "Unsupported logical backup format.")
    tables = payload.get("tables") or {}
    erased = erase_fn(session)
    restored_counts: dict[str, int] = {}

    def _load(model: type, rows: list[dict[str, Any]], transform: Any | None = None) -> None:
        count = 0
        for raw in rows:
            data = transform(raw) if transform else dict(raw)
            session.add(model(**data))
            count += 1
        restored_counts[model.__tablename__] = count

    # Keep existing companies/users; re-seed companies only when empty.
    if session.scalar(select(CompanyRow).limit(1)) is None:
        _load(CompanyRow, tables.get("companies") or [])
    if session.scalar(select(LookupRow).where(LookupRow.deleted_at.is_(None)).limit(1)) is None:
        now = datetime.now(UTC)
        for raw in tables.get("lookups") or []:
            session.add(
                LookupRow(
                    id=str(raw["id"]),
                    lookup_type=raw["lookup_type"],
                    code=raw["code"],
                    name=raw["name"],
                    active=bool(raw.get("active", True)),
                    version=int(raw.get("version") or 1),
                    created_at=now,
                    updated_at=now,
                )
            )
        restored_counts["lookups"] = len(tables.get("lookups") or [])

    from datetime import date as date_cls

    def _employee(raw: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(UTC)
        return {
            "id": UUID(str(raw["id"])),
            "company_id": str(raw["company_id"]),
            "code": raw["code"],
            "full_name": raw["full_name"],
            "join_date": date_cls.fromisoformat(str(raw["join_date"])),
            "department": raw.get("department") or "",
            "branch": raw.get("branch") or "",
            "pay_group": raw.get("pay_group") or "",
            "repair_center": raw.get("repair_center") or "",
            "designation": raw.get("designation") or "",
            "nationality": raw.get("nationality") or "",
            "passport_no": raw.get("passport_no") or "",
            "email": raw.get("email"),
            "custom_airfare_rate": (
                Decimal(str(raw["custom_airfare_rate"]))
                if raw.get("custom_airfare_rate") is not None
                else None
            ),
            "max_entitlement_cap_rate": (
                Decimal(str(raw["max_entitlement_cap_rate"]))
                if raw.get("max_entitlement_cap_rate") is not None
                else None
            ),
            "active": bool(raw.get("active", True)),
            "version": int(raw.get("version") or 1),
            "created_at": now,
            "updated_at": now,
        }

    _load(EmployeeRow, tables.get("employees") or [], _employee)
    session.flush()

    def _balance(raw: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(UTC)
        return {
            "id": str(raw["id"]),
            "employee_id": UUID(str(raw["employee_id"])),
            "balance_year": int(raw["balance_year"]),
            "opening_days": Decimal(str(raw["opening_days"])),
            "paid_days": Decimal(str(raw.get("paid_days") or 0)),
            "opening_amount": Decimal(str(raw["opening_amount"])),
            "maximum_payout": Decimal(str(raw.get("maximum_payout") or 0)),
            "version": int(raw.get("version") or 1),
            "created_at": now,
            "updated_at": now,
        }

    _load(OpeningBalanceRow, tables.get("opening_balances") or [], _balance)

    def _rate(raw: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(UTC)
        return {
            "id": str(raw["id"]),
            "scope_type": raw["scope_type"],
            "scope_id": raw.get("scope_id") or "",
            "amount": Decimal(str(raw["amount"])),
            "effective_from": date_cls.fromisoformat(str(raw["effective_from"])),
            "effective_to": (
                date_cls.fromisoformat(str(raw["effective_to"]))
                if raw.get("effective_to")
                else None
            ),
            "cap_amount": (
                Decimal(str(raw["cap_amount"])) if raw.get("cap_amount") is not None else None
            ),
            "version": int(raw.get("version") or 1),
            "created_at": now,
            "updated_at": now,
        }

    _load(EntitlementRateRow, tables.get("entitlement_rates") or [], _rate)

    for raw in tables.get("preferences") or []:
        session.add(
            PreferenceRow(
                id=str(raw["id"]),
                scope_type=raw["scope_type"],
                scope_id=raw.get("scope_id") or "",
                preference_key=raw["preference_key"],
                value=raw.get("value"),
                is_locked=bool(raw.get("is_locked", False)),
                version=int(raw.get("version") or 1),
            )
        )
    restored_counts["preferences"] = len(tables.get("preferences") or [])

    def _ticket(raw: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(UTC)
        return {
            "id": str(raw["id"]),
            "employee_id": UUID(str(raw["employee_id"])),
            "travel_date": date_cls.fromisoformat(str(raw["travel_date"])),
            "origin_code": raw["origin_code"],
            "destination_code": raw["destination_code"],
            "ticket_cost": Decimal(str(raw["ticket_cost"])),
            "entitlement": Decimal(str(raw["entitlement"])),
            "company_paid": Decimal(str(raw["company_paid"])),
            "excess_handling": raw.get("excess_handling") or "SELF_PAID",
            "status": raw.get("status") or "draft",
            "notes": raw.get("notes") or "",
            "ticket_number": raw.get("ticket_number"),
            "version": int(raw.get("version") or 1),
            "created_at": now,
            "updated_at": now,
        }

    _load(TicketRow, tables.get("tickets") or [], _ticket)
    session.flush()

    def _loan(raw: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(UTC)
        return {
            "id": str(raw["id"]),
            "employee_id": UUID(str(raw["employee_id"])),
            "source_ticket_id": raw.get("source_ticket_id"),
            "principal": Decimal(str(raw["principal"])),
            "annual_rate": Decimal(str(raw["annual_rate"])),
            "installments": int(raw["installments"]),
            "monthly_installment": Decimal(str(raw["monthly_installment"])),
            "outstanding": Decimal(str(raw["outstanding"])),
            "status": raw.get("status") or "active",
            "deferred_until": (
                date_cls.fromisoformat(str(raw["deferred_until"]))
                if raw.get("deferred_until")
                else None
            ),
            "first_due_date": date_cls.fromisoformat(str(raw["first_due_date"])),
            "loan_number": raw.get("loan_number"),
            "version": int(raw.get("version") or 1),
            "created_at": now,
            "updated_at": now,
        }

    _load(LoanRow, tables.get("loans") or [], _loan)
    session.flush()

    def _payment(raw: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(UTC)
        return {
            "id": str(raw["id"]),
            "loan_id": str(raw["loan_id"]),
            "amount": Decimal(str(raw["amount"])),
            "paid_on": date_cls.fromisoformat(str(raw["paid_on"])),
            "reference": raw.get("reference") or "",
            "version": int(raw.get("version") or 1),
            "created_at": now,
            "updated_at": now,
        }

    _load(LoanPaymentRow, tables.get("loan_payments") or [], _payment)

    def _installment(raw: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(UTC)
        return {
            "id": str(raw["id"]),
            "loan_id": str(raw["loan_id"]),
            "number": int(raw["number"]),
            "due_date": date_cls.fromisoformat(str(raw["due_date"])),
            "opening_balance": Decimal(str(raw["opening_balance"])),
            "principal": Decimal(str(raw["principal"])),
            "interest": Decimal(str(raw["interest"])),
            "payment": Decimal(str(raw["payment"])),
            "closing_balance": Decimal(str(raw["closing_balance"])),
            "version": int(raw.get("version") or 1),
            "created_at": now,
            "updated_at": now,
        }

    _load(LoanInstallmentRow, tables.get("loan_installments") or [], _installment)

    def _ess(raw: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(UTC)

        def day(key: str) -> date_cls | None:
            return date_cls.fromisoformat(str(raw[key])[:10]) if raw.get(key) else None

        def moment(key: str) -> datetime | None:
            return datetime.fromisoformat(str(raw[key])) if raw.get(key) else None

        return {
            "id": str(raw["id"]),
            "employee_id": UUID(str(raw["employee_id"])),
            "request_type": raw["request_type"],
            "travel_date": date_cls.fromisoformat(str(raw["travel_date"])),
            "origin_code": raw["origin_code"],
            "destination_code": raw["destination_code"],
            "status": raw.get("status") or "submitted",
            "notes": raw.get("notes") or "",
            "version": int(raw.get("version") or 1),
            "trip_type": raw.get("trip_type"),
            "return_date": day("return_date"),
            "leave_start_date": day("leave_start_date"),
            "leave_end_date": day("leave_end_date"),
            "ticket_id": raw.get("ticket_id"),
            "created_at": moment("created_at") or now,
            "deleted_at": moment("deleted_at"),
            "updated_at": now,
        }

    _load(EssRequestRow, tables.get("ess_requests") or [], _ess)

    def _document(raw: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(UTC)
        issued_at = raw.get("issued_at")
        return {
            "id": str(raw["id"]),
            "document_number": raw.get("document_number"),
            "kind": raw["kind"],
            "employee_id": UUID(str(raw["employee_id"])),
            "template_key": raw["template_key"],
            "title": raw["title"],
            "status": raw.get("status") or "issued",
            "params": dict(raw.get("params") or {}),
            "pdf_key": raw.get("pdf_key"),
            "issued_at": (
                datetime.fromisoformat(str(issued_at)) if issued_at else now
            ),
            "issued_by": raw.get("issued_by"),
            "version": int(raw.get("version") or 1),
            "created_at": now,
            "updated_at": now,
        }

    _load(DocumentRow, tables.get("documents") or [], _document)
    seed_preferences_fn(session)
    session.flush()
    return {
        "status": "restored",
        "kind": "logical",
        "file_name": backup_path.name,
        "erased": erased,
        "restored": restored_counts,
    }


def unlink_users_from_employees(session: Session) -> int:
    """Clear user→employee links before deleting employees."""
    count = 0
    for user in session.scalars(select(UserRow).where(UserRow.employee_id.is_not(None))):
        user.employee_id = None
        count += 1
    return count
