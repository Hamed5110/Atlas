"""Test biometric MSSQL connectivity and Evolution WhatsApp self-heal for Time Tracking."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from airfare_management.infrastructure.ops_store_schema import TtFailureKbRow
from airfare_management.infrastructure.secret_box import decrypt_secret
from airfare_management.infrastructure.time_tracking_schema import TtBiometricConnectionRow

LOGGER = logging.getLogger("airfare.time_tracking.heal")

# Persistent failure → fix knowledge base (local AI learn-from-failures loop)
_KB_PATH = Path(__file__).resolve().parents[3] / "data" / "tt_evolution_failure_kb.json"

SEED_KB: dict[str, dict[str, Any]] = {
    "attendance_report_columns": {
        "symptoms": ["Emp Department", "emp_department", "FORBIDDEN_COLUMNS"],
        "fix": "remove_emp_department_column",
        "steps": [
            "Use airfare_management.application.tt_attendance_report column contracts",
            "Never emit Emp Department (duplicate of Department)",
            "Re-run repair_attendance_report_contract + true-mode V&V",
        ],
        "auto_apply": False,
        "sources": [
            "operator late.xlsx feedback 2026-09-14",
            "HCM attendance date-wise best practice (Odoo/PravahERP/Clockify)",
        ],
    },
    "evolution_disabled": {
        "symptoms": ["evolution_disabled", "Evolution disabled"],
        "fix": "enable_evolution_settings",
        "steps": [
            "Set AIRFARE_EVOLUTION_ENABLED=true",
            "Set AIRFARE_EVOLUTION_API_KEY",
            "Restart API worker",
        ],
        "auto_apply": False,
    },
    "instance_close": {
        "symptoms": ["state\": \"close\"", "connection close", "not open"],
        "fix": "reconnect_instance",
        "steps": ["GET /instance/connect/{name}", "Await QR if needed", "Poll connectionState until open"],
        "auto_apply": True,
        "sources": [
            "https://docs.evolutionfoundation.com.br/en/evolution-api/get-connection-state (2026)",
            "https://mintlify.wiki/EvolutionAPI/evolution-api/api/instance/connect (2026)",
        ],
    },
    "qr_expired": {
        "symptoms": ["qr", "expired", "QRCODE"],
        "fix": "refresh_qr",
        "steps": ["Call connect again for fresh QR (~60s TTL)", "Prompt admin to re-scan"],
        "auto_apply": True,
        "sources": ["Evolution connect docs — QR expires ~45–60s (2026)"],
    },
    "unreachable": {
        "symptoms": ["unreachable", "Connection refused", "ConnectTimeout", "ConnectError"],
        "fix": "wait_retry_backoff",
        "steps": ["Verify Evolution host:port", "Retry with exponential backoff"],
        "auto_apply": True,
    },
    "auth_failed": {
        "symptoms": ["401", "403", "apikey", "Unauthorized"],
        "fix": "check_api_key",
        "steps": ["Verify AIRFARE_EVOLUTION_API_KEY", "Rotate key if leaked"],
        "auto_apply": False,
    },
}


_KB_SESSIONS: Callable[[], Session] | None = None
# Only used when no database is bound (unit tests); production always persists to MSSQL.
_KB_MEMORY: dict[str, dict[str, Any]] = {}


def kb_store_configured() -> bool:
    return _KB_SESSIONS is not None


def configure_kb_store(sessions: Callable[[], Session] | None) -> None:
    """Persist the KB in MSSQL (tt_failure_kb); import the legacy JSON file once."""
    global _KB_SESSIONS
    _KB_SESSIONS = sessions
    if sessions is None or not _KB_PATH.exists():
        return
    try:
        with sessions() as session:
            if session.scalar(select(TtFailureKbRow.fix_key).limit(1)) is not None:
                return
            data = json.loads(_KB_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key, entry in data.items():
                    if isinstance(entry, dict):
                        session.add(TtFailureKbRow(fix_key=str(key)[:100], entry=entry))
                session.commit()
        LOGGER.info("tt_evolution_kb_imported_to_mssql")
    except Exception:  # noqa: BLE001
        LOGGER.warning("tt_evolution_kb_import_failed", exc_info=True)


def _load_kb_overrides() -> dict[str, dict[str, Any]]:
    if _KB_SESSIONS is not None:
        with _KB_SESSIONS() as session:
            return {row.fix_key: dict(row.entry or {}) for row in session.scalars(select(TtFailureKbRow))}
    return dict(_KB_MEMORY)


def load_failure_kb() -> dict[str, dict[str, Any]]:
    merged = dict(SEED_KB)
    try:
        merged.update(_load_kb_overrides())
    except Exception:  # noqa: BLE001
        LOGGER.warning("tt_evolution_kb_load_failed", exc_info=True)
    return merged


def save_failure_kb(kb: dict[str, dict[str, Any]]) -> None:
    try:
        if _KB_SESSIONS is not None:
            with _KB_SESSIONS() as session:
                existing = {row.fix_key: row for row in session.scalars(select(TtFailureKbRow))}
                for key, entry in kb.items():
                    row = existing.get(key)
                    if row is None:
                        session.add(TtFailureKbRow(fix_key=key[:100], entry=entry))
                    elif row.entry != entry:
                        row.entry = entry
                session.commit()
            return
        _KB_MEMORY.update(kb)
    except Exception:  # noqa: BLE001
        LOGGER.warning("tt_evolution_kb_save_failed", exc_info=True)


def classify_failure(error: str) -> str:
    err = (error or "").lower()
    kb = load_failure_kb()
    for key, entry in kb.items():
        for symptom in entry.get("symptoms") or []:
            if str(symptom).lower() in err:
                return key
    return "unknown"


def learn_failure(error: str, *, fix_key: str, resolution: str, worked: bool) -> None:
    """Write successful resolutions back so the same failure is not re-researched."""
    kb = load_failure_kb()
    entry = kb.setdefault(
        fix_key,
        {"symptoms": [], "fix": fix_key, "steps": [], "auto_apply": True, "history": []},
    )
    symptoms = list(entry.get("symptoms") or [])
    snippet = (error or "")[:120]
    if snippet and snippet not in symptoms:
        symptoms.append(snippet)
    entry["symptoms"] = symptoms[-20:]
    history = list(entry.get("history") or [])
    history.append(
        {
            "at": datetime.now(UTC).isoformat(),
            "resolution": resolution,
            "worked": worked,
            "error": (error or "")[:300],
        }
    )
    entry["history"] = history[-50:]
    if worked:
        entry["last_successful_fix"] = resolution
    kb[fix_key] = entry
    save_failure_kb(kb)


def _odbc_escape(value: str) -> str:
    """ODBC brace-escape for values containing ; { } (Microsoft connection-string rules)."""
    if any(ch in value for ch in ";{}"):
        return "{" + value.replace("}", "}}") + "}"
    return value


def build_biometric_odbc_cs(
    *,
    host: str,
    port: int,
    database_name: str,
    username: str,
    password: str,
    trust_server_certificate: bool = True,
    login_timeout: int = 8,
    encrypt: str = "yes",
) -> str:
    """ODBC Driver 18 connection string for lab/SQL-auth biometric sources.

    Research (Microsoft Learn 2024–2026):
    - Driver 18 defaults Encrypt=yes; lab SQL often needs TrustServerCertificate=yes
      https://learn.microsoft.com/sql/connect/odbc/connection-troubleshooting
    - Use UID/PWD with Trusted_Connection=no (never mix with yes)
      https://stackoverflow.com/questions/61269651
    - Prefer LoginTimeout (not Connection Timeout) to avoid invalid attribute
    - Encrypt/TrustServerCertificate values must be yes/no (not true/false)
    """
    trust = "yes" if trust_server_certificate else "no"
    server = f"{host.strip()},{int(port)}" if port else host.strip()
    return (
        f"DRIVER={{ODBC Driver 18 for SQL Server}};"
        f"SERVER={_odbc_escape(server)};"
        f"DATABASE={_odbc_escape(database_name.strip())};"
        f"UID={_odbc_escape(username.strip())};"
        f"PWD={_odbc_escape(password)};"
        f"Trusted_Connection=no;"
        f"Encrypt={encrypt};"
        f"TrustServerCertificate={trust};"
        f"LoginTimeout={int(login_timeout)};"
    )


def diagnose_mssql_error(message: str) -> dict[str, str]:
    """Map ODBC/SQL codes to actionable guidance for Test Connection / Sync."""
    text = message or ""
    lower = text.lower()
    # Prefer network/login/db codes over compound "Invalid connection string attribute"
    # noise that ODBC Driver 18 often appends to timeout failures.
    if "18456" in text or "login failed for user" in lower:
        return {
            "code": "sql_login_failed",
            "hint": (
                "SQL login rejected (18456). Check username/password, SQL Server mixed-mode "
                "authentication, and that the login is enabled. Prefer a read-only SQL login "
                "instead of sa. Cite: Microsoft MSSQLSERVER_18456."
            ),
        }
    if "4060" in text or "cannot open database" in lower:
        return {
            "code": "database_unavailable",
            "hint": (
                "Login reached the server but cannot open that database (4060). Confirm the "
                "database name in SSMS (spelling/case), that it is online, and the login is mapped "
                "to it. Cite: Microsoft MSSQLSERVER_4060 / 4064."
            ),
        }
    if (
        "08001" in text
        or "named pipes" in lower
        or "tcp provider" in lower
        or "wait operation timed out" in lower
        or "login timeout expired" in lower
        or "network-related" in lower
    ):
        return {
            "code": "network_unreachable",
            "hint": (
                "Cannot reach SQL Server (host/port/firewall/VLAN). Confirm Host IP and port 1433, "
                "and that this PC is on the biometric network."
            ),
        }
    if "invalid connection string attribute" in lower or "invalid value specified for connection string" in lower:
        return {
            "code": "bad_connection_string",
            "hint": (
                "ODBC rejected a connection attribute. Driver 18 needs Encrypt=yes|no and "
                "TrustServerCertificate=yes|no (not true/false). Cite: Microsoft ODBC Driver 18 docs."
            ),
        }
    if "42s22" in lower or "invalid column" in lower or "iattendace" in lower:
        return {
            "code": "schema_mismatch",
            "hint": "Connected, but punch table/column names do not match (expect iAttendanceId).",
        }
    return {
        "code": "unknown",
        "hint": "See raw ODBC error. Verify Host, Database, Username, Password in SSMS first.",
    }


def probe_biometric_connection(
    *,
    host: str,
    port: int,
    database_name: str,
    username: str,
    password: str,
    table_name: str = "esslpunchlog",
    trust_server_certificate: bool = True,
    timeout_seconds: int = 8,
) -> dict[str, Any]:
    """Short-lived pyodbc probe — never pools credentials into the app pool.

    Pattern: validate from backend only; frontend never stores plaintext long-term;
    prefer read-only SQL login in production (Microsoft least-privilege guidance).
    """
    import pyodbc

    if not host or not database_name or not username:
        return {"ok": False, "error": "host, database_name, and username are required"}
    if not password:
        return {"ok": False, "error": "password is required for test (or save connection first)"}

    table = (table_name or "esslpunchlog").replace("]", "").replace("[", "")
    cs = build_biometric_odbc_cs(
        host=host,
        port=port,
        database_name=database_name,
        username=username,
        password=password,
        trust_server_certificate=trust_server_certificate,
        login_timeout=timeout_seconds,
        encrypt="yes",
    )
    try:
        with pyodbc.connect(cs, timeout=timeout_seconds) as cx:
            cur = cx.cursor()
            cur.execute(
                f"SELECT TOP 1 iAttendanceId FROM [{table}] ORDER BY iAttendanceId DESC"
            )
            row = cur.fetchone()
            sample_id = int(row[0]) if row else None
        return {
            "ok": True,
            "message": "Connection successful — online punch source reachable",
            "host": host,
            "database_name": database_name,
            "table_name": table,
            "sample_max_iAttendanceId": sample_id,
            "driver": "ODBC Driver 18 for SQL Server",
            "encrypt": "yes",
            "trust_server_certificate": trust_server_certificate,
        }
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        safe = msg.replace(password, "***") if password else msg
        # Retry once with Encrypt=optional for older SQL that rejects mandatory TLS
        if "certificate" in safe.lower() or "ssl provider" in safe.lower():
            try:
                cs2 = build_biometric_odbc_cs(
                    host=host,
                    port=port,
                    database_name=database_name,
                    username=username,
                    password=password,
                    trust_server_certificate=True,
                    login_timeout=timeout_seconds,
                    encrypt="optional",
                )
                with pyodbc.connect(cs2, timeout=timeout_seconds) as cx:
                    cur = cx.cursor()
                    cur.execute(
                        f"SELECT TOP 1 iAttendanceId FROM [{table}] ORDER BY iAttendanceId DESC"
                    )
                    row = cur.fetchone()
                    sample_id = int(row[0]) if row else None
                return {
                    "ok": True,
                    "message": "Connection successful (Encrypt=optional fallback)",
                    "host": host,
                    "database_name": database_name,
                    "table_name": table,
                    "sample_max_iAttendanceId": sample_id,
                    "encrypt": "optional",
                }
            except Exception as exc2:  # noqa: BLE001
                safe = str(exc2).replace(password, "***") if password else str(exc2)
        diag = diagnose_mssql_error(safe)
        # Extra online check: if login fails on DB, try master to separate password vs DB name
        detail = ""
        if diag["code"] in {"sql_login_failed", "database_unavailable"}:
            try:
                cs_master = build_biometric_odbc_cs(
                    host=host,
                    port=port,
                    database_name="master",
                    username=username,
                    password=password,
                    trust_server_certificate=trust_server_certificate,
                    login_timeout=timeout_seconds,
                )
                with pyodbc.connect(cs_master, timeout=timeout_seconds) as cx:
                    cur = cx.cursor()
                    cur.execute(
                        "SELECT name FROM sys.databases WHERE name = ?",
                        database_name,
                    )
                    exists = cur.fetchone() is not None
                if not exists:
                    detail = (
                        f" Login to master succeeded — database '{database_name}' was not found "
                        "on this server. Fix the Database name field."
                    )
                    diag = {
                        "code": "database_not_found",
                        "hint": (
                            f"SQL login works, but database '{database_name}' does not exist. "
                            "Open SSMS → Databases and copy the exact name (often eTimeTrackLite / "
                            "etrimetracklite1)."
                        ),
                    }
                else:
                    detail = (
                        f" Login works and database '{database_name}' exists — the login likely "
                        "lacks CONNECT/SELECT rights on it."
                    )
            except Exception:  # noqa: BLE001
                detail = " Could not authenticate even to master — fix sa/SQL password first."

        return {
            "ok": False,
            "error": (safe[:450] + detail)[:500],
            "diagnosis_code": diag["code"],
            "hint": diag["hint"],
        }


def test_saved_connection(conn: TtBiometricConnectionRow, *, password_override: str = "") -> dict[str, Any]:
    password = password_override
    if not password or password == "********":
        password = decrypt_secret(conn.password_encrypted)
    return probe_biometric_connection(
        host=conn.host,
        port=conn.port,
        database_name=conn.database_name,
        username=conn.username,
        password=password,
        table_name=conn.table_name,
        trust_server_certificate=conn.trust_server_certificate,
    )


def _evolution_looks_unreachable(error: object) -> bool:
    text = str(error or "").casefold()
    return any(
        token in text
        for token in (
            "10061",
            "refused",
            "unreachable",
            "connecterror",
            "timed out",
            "timeout",
            "connection reset",
            "name or service not known",
            "getaddrinfo failed",
        )
    )


def _offline_admin_action() -> list[str]:
    return [
        "Evolution is not running on the ATLAS server (port 8080)",
        "Use Settings → WhatsApp → Start Evolution on this server, or run "
        "start-evolution.ps1 / restart-service.ps1 (PostgreSQL starts first when needed)",
        "Or set AIRFARE_EVOLUTION_BASE_URL to Evolution on another machine",
        "Wait until Settings → WhatsApp shows Connected, then retry",
    ]


def _qr_admin_action(instance: str) -> list[str]:
    name = (instance or "").strip() or "your WhatsApp instance"
    return [
        "Only one Evolution instance may use this WhatsApp number",
        f"Open Settings → WhatsApp → select {name} → scan QR until Connected",
        "Wait until Connected, then retry Heal / Send test",
    ]


def heal_evolution_before_send(*, max_attempts: int = 3) -> dict[str, Any]:
    """Detect/diagnose/fix Evolution session before sending TT alerts."""
    from airfare_management.config import get_settings
    from airfare_management.whatsapp.client import EvolutionClient

    settings = get_settings()
    result: dict[str, Any] = {
        "enabled": bool(settings.evolution_enabled),
        "attempts": [],
        "ready": False,
        "instance": settings.whatsapp_default_instance,
    }
    if not settings.evolution_enabled:
        result["error"] = "evolution_disabled"
        result["kb"] = classify_failure("evolution_disabled")
        return result

    client = EvolutionClient(
        base_url=settings.evolution_base_url,
        api_key=settings.evolution_api_key,
    )
    instance = (settings.whatsapp_default_instance or "").strip()
    # Lab/smoke instance names must not block production sends when a real
    # linked session (owner JID) exists under another instance name.
    if "smoke" in instance.lower() or instance.lower() in {"test", "atlas-test"}:
        try:
            listed = client.fetch_instances()
        except Exception:  # noqa: BLE001
            listed = []
        if isinstance(listed, list):
            for row in listed:
                if not isinstance(row, dict):
                    continue
                name = str(
                    row.get("instanceName")
                    or row.get("name")
                    or (row.get("instance") or {}).get("instanceName")
                    or ""
                ).strip()
                owner = str(row.get("ownerJid") or row.get("owner") or row.get("number") or "")
                if name and owner and "smoke" not in name.lower():
                    instance = name
                    result["instance"] = name
                    result["preferred_override"] = name
                    break
    # Multiple Baileys instances on the same phone fight (stream 515) → Connection Closed.
    try:
        rows = client.fetch_instances()
    except Exception as exc:  # noqa: BLE001
        if _evolution_looks_unreachable(exc):
            result["error"] = "evolution_unreachable"
            result["kb"] = classify_failure(str(exc))
            result["needs_qr"] = False
            result["admin_action"] = _offline_admin_action()
            learn_failure(
                str(exc),
                fix_key="unreachable",
                resolution="start_evolution",
                worked=False,
            )
            return result
        result["rival_scan_error"] = str(exc)[:160]
        rows = []
    else:
        preferred = (instance or "").strip()
        preferred_phone = ""
        by_phone: dict[str, list[str]] = {}
        all_names: list[str] = []
        if isinstance(rows, list):
            from airfare_management.whatsapp.client import (
                PROTECTED_OWNER_PHONES,
                _instance_row_name,
                _instance_row_phone,
                is_lab_instance_name,
            )

            for row in rows:
                if not isinstance(row, dict):
                    continue
                name = _instance_row_name(row)
                phone = _instance_row_phone(row)
                if not name:
                    continue
                all_names.append(name)
                if phone:
                    by_phone.setdefault(phone, []).append(name)
                    if name.casefold() == preferred.casefold():
                        preferred_phone = phone
                    if not preferred_phone and phone in PROTECTED_OWNER_PHONES:
                        preferred_phone = phone
            # Lab smoke instances steal the Baileys socket from CENTRAHUB / 97334130996.
            for rival in all_names:
                if rival.casefold() == preferred.casefold():
                    continue
                if not is_lab_instance_name(rival):
                    continue
                try:
                    client.logout(rival, force=True)
                    client.delete_instance(rival, force=True)
                    result.setdefault("removed_rivals", []).append(rival)
                except Exception as exc:  # noqa: BLE001
                    result.setdefault("logout_rival_errors", []).append(f"{rival}:{exc}"[:120])
            rivals = by_phone.get(preferred_phone) or []
            # Never logout/delete the preferred instance. Extra instances on the same
            # phone kick Baileys offline (stream 515) — remove rivals only.
            if preferred and preferred_phone and len(rivals) > 1:
                for rival in rivals:
                    if rival.casefold() == preferred.casefold():
                        continue
                    if client.is_protected_session(rival):
                        continue
                    try:
                        client.logout(rival, force=True)
                        client.delete_instance(rival, force=True)
                        result.setdefault("removed_rivals", []).append(rival)
                    except Exception as exc:  # noqa: BLE001
                        result.setdefault("logout_rival_errors", []).append(f"{rival}:{exc}"[:120])

    for attempt in range(1, max_attempts + 1):
        try:
            name, state = client.resolve_open_instance(instance)
            target = name or instance
            # Soft path only: wait / connect — never logout the preferred phone session.
            if state != "open":
                soft = client.soft_reconnect(target)
                entry_soft = {
                    "attempt": attempt,
                    "instance": target,
                    "soft": soft,
                    "state": soft.get("after") or state,
                }
                result["attempts"].append(entry_soft)
                state = str(soft.get("after") or client.live_state(target))
                if state != "open":
                    state = client.wait_until_open(target, attempts=6, sleep_seconds=1.0)
            else:
                # Confirm still open after a short settle (stale "open" → Connection Closed).
                state = client.require_stable_open(target, settle_seconds=0.5)
                if state != "open":
                    soft = client.soft_reconnect(target)
                    state = str(soft.get("after") or client.wait_until_open(target, attempts=6, sleep_seconds=1.0))
            entry = {"attempt": attempt, "instance": target, "state": state}
            result["attempts"].append(entry)
            if state == "open" and target:
                # Require two consecutive live opens — Baileys often flaps open→close
                # and sendMedia then returns HTTP 500 "Connection Closed".
                confirm = client.require_stable_open(target, settle_seconds=0.8)
                entry["confirm"] = confirm
                if confirm != "open":
                    entry["action"] = "open_flapped"
                    learn_failure(
                        f"state flap {confirm}",
                        fix_key="instance_close",
                        resolution="wait_until_open",
                        worked=False,
                    )
                    continue
                result["ready"] = True
                result["instance"] = target
                learn_failure("state open", fix_key="instance_close", resolution="already_open", worked=True)
                return result
            entry["action"] = "wait_until_open"
            learn_failure(
                f"state {state}",
                fix_key="instance_close",
                resolution="wait_until_open",
                worked=False,
            )
        except Exception as exc:  # noqa: BLE001
            result["attempts"].append({"attempt": attempt, "error": str(exc)[:200]})
            key = classify_failure(str(exc))
            learn_failure(str(exc), fix_key=key, resolution="probe_failed", worked=False)
            if _evolution_looks_unreachable(exc):
                result["error"] = "evolution_unreachable"
                result["needs_qr"] = False
                result["kb"] = classify_failure(str(exc))
                result["admin_action"] = _offline_admin_action()
                # CRITICAL: never logout/delete when Evolution is down — that wipes
                # the linked phone (e.g. 97334130996) and forces a new QR forever.
                return result

    # Soft recovery only. NEVER logout/delete the preferred instance here —
    # that was logging out production phones (97334130996 / CENTRAHUB) on every
    # failed send when Evolution was briefly down or Baileys flapped.
    target = (instance or "").strip() or settings.whatsapp_default_instance
    qr: str | None = None
    try:
        soft = client.soft_reconnect(target)
        result["soft_fallback"] = soft
        live_after = str(soft.get("after") or client.live_state(target))
        result["live_after_soft"] = live_after
        if live_after == "open":
            confirm = client.require_stable_open(target, settle_seconds=0.6)
            if confirm == "open":
                result["ready"] = True
                result["instance"] = target
                learn_failure("state open", fix_key="instance_close", resolution="soft_reconnect", worked=True)
                return result
        # Surface QR if Evolution returns one on connect (pairing) — do not logout.
        try:
            conn = client.connect(target)
            qr = client.extract_qr_base64(conn)
            result["connect_raw_keys"] = list(conn.keys()) if isinstance(conn, dict) else []
            result["live_after_connect"] = client.live_state(target)
        except Exception as exc:  # noqa: BLE001
            result["connect_error"] = str(exc)[:200]
    except Exception as exc:  # noqa: BLE001
        result["soft_fallback_error"] = str(exc)[:200]
        if _evolution_looks_unreachable(exc):
            result["error"] = "evolution_unreachable"
            result["needs_qr"] = False
            result["kb"] = classify_failure(str(exc))
            result["admin_action"] = _offline_admin_action()
            return result

    # If every probe failed because Evolution itself is down, do not ask for a QR scan.
    probe_errors = [
        str(item.get("error") or "")
        for item in result.get("attempts") or []
        if isinstance(item, dict) and item.get("error")
    ]
    if any(_evolution_looks_unreachable(err) for err in probe_errors) and not qr:
        result["error"] = "evolution_unreachable"
        result["needs_qr"] = False
        result["kb"] = classify_failure(probe_errors[0] if probe_errors else "unreachable")
        result["admin_action"] = _offline_admin_action()
        return result

    result["error"] = "not_ready_after_heal"
    # Only request QR when Evolution is up but session is unpaired — never after logout.
    result["needs_qr"] = bool(qr) or str(result.get("live_after_soft") or "") in {
        "close",
        "closed",
        "refused",
        "connecting",
    }
    result["qrcode_base64"] = qr
    result["kb"] = classify_failure("not open")
    result["admin_action"] = (
        _qr_admin_action(target) if result["needs_qr"] else _offline_admin_action()
    )
    result["preserve_session"] = True
    result["note"] = (
        "Preferred instance was NOT logged out. Soft reconnect only. "
        "Keep one Evolution instance per phone (97334130996)."
    )
    return result


def heal_attendance_report_contract() -> dict[str, Any]:
    """Local AI self-repair probe for HCM attendance report column contract."""
    from airfare_management.application.tt_attendance_report import repair_attendance_report_contract

    result = repair_attendance_report_contract()
    learn_failure(
        "emp_department" if not result.get("ok") else "attendance_report_ok",
        fix_key="attendance_report_columns",
        resolution=str(result.get("resolution") or ""),
        worked=bool(result.get("ok")),
    )
    return result
