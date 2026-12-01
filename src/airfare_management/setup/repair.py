"""Self-diagnosis for repair: read the error log, re-verify the install, emit an action plan.

The plan is written as ``repair-plan.txt`` (``action|code|description`` per line) so the
Pascal installer can execute it without a JSON parser, and as ``repair-plan.json``.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from airfare_management.setup.config_writer import read_env
from airfare_management.setup.events import SetupError, last_run_failures
from airfare_management.setup.health import http_get

# code -> (action the installer runs, plain-language explanation)
CATALOG: dict[str, tuple[str, str]] = {
    "E101": ("redownload-deps", "A prerequisite download failed; retry with backoff, then the prereqs folder"),
    "E102": ("redownload-deps", "A downloaded file failed its hash/signature check; download it again"),
    "E103": ("reinstall-deps", "A prerequisite installer returned an error; run it again"),
    "E104": ("reinstall-deps", "ODBC Driver 18 for SQL Server is missing; install it"),
    "E201": ("reset-acl", "Folder permissions are wrong; reset them"),
    "E202": ("stop-services", "Files were locked; stop ATLAS services and copy again"),
    "E203": ("reinstall-files", "Installed files are missing or changed; restore them from Setup"),
    "E205": ("rewrite-config", "The settings file is missing or unreadable; write it again"),
    "E301": ("ask-database", "SQL Server cannot be reached; check server, port and TCP/IP"),
    "E302": ("ask-database", "SQL login failed; enter the credentials again"),
    "E303": ("ask-database", "The SQL login lacks permissions; use a login with dbcreator/db_owner"),
    "E304": ("provision", "Database upgrade did not finish; run provisioning again"),
    "E305": ("ask-database", "The chosen database belongs to another application; choose another name"),
    "E306": ("ask-database", "SQL Server is older than 2016; use a supported server"),
    "E307": ("ask-database", "ATLAS tables exist without migration history; needs a manual baseline"),
    "E401": ("reinstall-service", "The ATLAS service is not registered; register it again"),
    "E402": ("restart-service", "The ATLAS service did not start; restart it"),
    "E403": ("restart-service", "The API did not become healthy; restart and re-check"),
    "E410": ("restart-whatsapp", "The WhatsApp gateway is not answering; restart AtlasWhatsApp / start-evolution.ps1"),
    "E411": ("ask-whatsapp", "PostgreSQL for WhatsApp is not reachable"),
    "E412": ("ask-whatsapp", "PostgreSQL superuser password is wrong"),
    "E413": ("provision-whatsapp", "WhatsApp database migration failed; run it again"),
    # Docker path is opt-in (/WAMODE=docker) only — default installs use native Node Evolution.
    "E430": ("install-docker", "Docker Desktop missing (only needed when AIRFARE_WHATSAPP_RUNTIME=docker)"),
    "E431": ("start-docker", "Docker engine not ready (docker runtime only); open Docker Desktop or switch to native"),
    "E432": ("provision-whatsapp-docker", "Evolution Compose files missing (docker runtime only)"),
    "E433": ("provision-whatsapp-docker", "docker compose up failed (docker runtime only); prefer /WAMODE=native"),
    "E420": ("restart-ai", "Ollama is not answering; restart it"),
    "E421": ("pull-models", "AI model download did not finish; download again"),
    "E501": ("ask-port", "The application port is in use by another program"),
    "E502": ("ask-port", "The application port is inside a Windows reserved range"),
}
INTERACTIVE = frozenset(a for a, _ in CATALOG.values() if a.startswith("ask-"))


@dataclass
class Finding:
    check: str
    ok: bool
    code: str | None = None
    detail: str = ""
    action: str | None = None


def _finding(check: str, code: str, detail: str) -> Finding:
    action, _ = CATALOG.get(code, ("manual", ""))
    return Finding(check=check, ok=False, code=code, detail=detail, action=action)


def verify_manifest(install_dir: Path, limit: int = 50) -> list[str]:
    """Relative paths whose size or SHA-256 differs from install-manifest.json."""
    manifest_path = install_dir / "install-manifest.json"
    if not manifest_path.is_file():
        return ["install-manifest.json"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    bad: list[str] = []
    for entry in manifest.get("files", []):
        path = install_dir / entry["path"]
        try:
            if path.stat().st_size != entry["size"]:
                bad.append(entry["path"])
            elif entry.get("sha256"):
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                if digest != entry["sha256"]:
                    bad.append(entry["path"])
        except OSError:
            bad.append(entry["path"])
        if len(bad) >= limit:
            break
    return bad


def _check_database(env: dict[str, str]) -> list[Finding]:
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.engine import make_url

    from airfare_management.setup.provision import SQL_SCRIPTS, classify_sql_error

    findings: list[Finding] = []
    url = make_url(env["AIRFARE_DATABASE_URL"])
    engine = create_engine(url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names(schema="dbo"))
            if "alembic_version" not in tables:
                findings.append(_finding("schema", "E304", "Migration history table is missing"))
                return findings
            current = conn.execute(text("SELECT version_num FROM dbo.alembic_version")).scalar()
            objects = conn.execute(
                text(
                    "SELECT COUNT(*) FROM sys.objects WHERE name IN "
                    "('vw_employee_summary','sp_generate_report','sp_Entitlement_AccrueAnnual')"
                )
            ).scalar()
        findings.append(Finding("database-connect", True, detail=f"{url.database} reachable"))
        head = _alembic_head()
        if head and current != head:
            findings.append(_finding("schema", "E304", f"Schema at {current}, expected {head}"))
        else:
            findings.append(Finding("schema", True, detail=f"Schema at {current}"))
        if int(objects or 0) < 3:
            findings.append(
                _finding("sql-objects", "E304", f"Reporting/entitlement SQL objects incomplete ({len(SQL_SCRIPTS)} scripts)")
            )
        else:
            findings.append(Finding("sql-objects", True, detail="Views and procedures present"))
    except SetupError as exc:
        findings.append(_finding("database-connect", exc.code, str(exc)))
    except Exception as exc:  # noqa: BLE001 - any driver failure is reported, not raised
        err = classify_sql_error(exc)
        findings.append(_finding("database-connect", err.code, str(err)))
    finally:
        engine.dispose()
    return findings


def _alembic_head() -> str | None:
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        app_root = Path(__file__).resolve().parents[3]
        cfg = Config(str(app_root / "alembic.ini"))
        cfg.set_main_option("script_location", str(app_root / "migrations"))
        heads = ScriptDirectory.from_config(cfg).get_heads()
        return heads[0] if len(heads) == 1 else None
    except Exception:  # noqa: BLE001
        return None


def diagnose(
    *, install_dir: Path, data_dir: Path, components: dict[str, bool], current_run: str | None = None
) -> list[Finding]:
    findings: list[Finding] = []
    log_dir = data_dir / "logs"

    run_id, failures = last_run_failures(log_dir, exclude_run=current_run)
    for event in failures:
        code = event.get("code")
        if code:
            findings.append(
                _finding(f"log:{event.get('step')}", code, f"Run {run_id}: {event.get('message', '')[:300]}")
            )

    bad = verify_manifest(install_dir)
    if bad:
        findings.append(_finding("files", "E203", f"{len(bad)} file(s) differ, e.g. {', '.join(bad[:5])}"))
    else:
        findings.append(Finding("files", True, detail="All installed files match the manifest"))

    probe = data_dir / "logs" / ".write-test"
    try:
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok", encoding="ascii")
        probe.unlink()
        findings.append(Finding("data-folder", True, detail=str(data_dir)))
    except OSError as exc:
        findings.append(_finding("data-folder", "E201", f"{data_dir}: {exc}"))

    env_path = data_dir / "config" / ".env"
    env = read_env(env_path)
    if not env.get("AIRFARE_DATABASE_URL"):
        findings.append(_finding("config", "E205", f"{env_path} missing or incomplete"))
        return findings
    findings.append(Finding("config", True, detail=str(env_path)))

    try:
        import pyodbc

        if "ODBC Driver 18 for SQL Server" in pyodbc.drivers():
            findings.append(Finding("odbc-driver", True, detail="ODBC Driver 18 present"))
        else:
            findings.append(_finding("odbc-driver", "E104", "ODBC Driver 18 for SQL Server not registered"))
            return findings
    except ImportError as exc:
        findings.append(_finding("runtime", "E203", f"pyodbc cannot load: {exc}"))
        return findings

    findings.extend(_check_database(env))

    port = int(env.get("AIRFARE_PORT", "3389"))
    status, _ = http_get(f"http://127.0.0.1:{port}/health/live")
    if status == 200:
        findings.append(Finding("api", True, detail=f"API live on port {port}"))
    else:
        findings.append(_finding("api", "E403", f"API not answering on port {port} (HTTP {status})"))

    if components.get("whatsapp") and env.get("AIRFARE_EVOLUTION_ENABLED", "").lower() == "true":
        base = env.get("AIRFARE_EVOLUTION_BASE_URL", "http://127.0.0.1:8080")
        status, _ = http_get(base)
        if 200 <= status < 500:
            findings.append(Finding("whatsapp", True, detail=f"Gateway answering at {base}"))
        else:
            findings.append(_finding("whatsapp", "E410", f"Gateway not answering at {base}"))

    if components.get("ai") and env.get("AIRFARE_AI_OLLAMA_ENABLED", "").lower() == "true":
        base = env.get("AIRFARE_AI_OLLAMA_BASE_URL", "http://127.0.0.1:11434")
        status, body = http_get(f"{base}/api/tags")
        if status != 200:
            findings.append(_finding("ai", "E420", f"Ollama not answering at {base}"))
        else:
            names = {m.get("name", "") for m in json.loads(body).get("models", [])}
            wanted = [env.get("AIRFARE_AI_OLLAMA_MODEL", ""), env.get("AIRFARE_AI_EMBED_MODEL", "")]
            missing = [m for m in wanted if m and m not in names and f"{m}:latest" not in names]
            if missing:
                findings.append(_finding("ai-models", "E421", f"Missing models: {', '.join(missing)}"))
            else:
                findings.append(Finding("ai", True, detail="Ollama and models ready"))
    return findings


def write_plan(findings: list[Finding], out_dir: Path) -> list[dict[str, Any]]:
    """Deduplicated actions, safest first; interactive actions last."""
    order = [
        "stop-services", "reinstall-files", "reset-acl", "redownload-deps", "reinstall-deps",
        "rewrite-config", "provision", "reinstall-service", "restart-service",
        "provision-whatsapp", "restart-whatsapp",
        # Docker actions last — native Evolution is the default WhatsApp path.
        "install-docker", "start-docker", "provision-whatsapp-docker",
        "restart-ai", "pull-models",
    ]
    seen: dict[str, dict[str, Any]] = {}
    for finding in findings:
        if finding.ok or not finding.action:
            continue
        entry = seen.setdefault(finding.action, {"action": finding.action, "codes": [], "details": []})
        if finding.code and finding.code not in entry["codes"]:
            entry["codes"].append(finding.code)
        entry["details"].append(finding.detail)
    plan = sorted(
        seen.values(),
        key=lambda e: (e["action"] in INTERACTIVE, order.index(e["action"]) if e["action"] in order else 99),
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = []
    for entry in plan:
        description = CATALOG.get(entry["codes"][0], ("", entry["details"][0]))[1] if entry["codes"] else ""
        lines.append(f"{entry['action']}|{','.join(entry['codes'])}|{description}")
    (out_dir / "repair-plan.txt").write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    (out_dir / "repair-plan.json").write_text(
        json.dumps({"findings": [asdict(f) for f in findings], "plan": plan}, indent=2, default=str),
        encoding="utf-8",
    )
    return plan


def components_from_env() -> dict[str, bool]:
    return {
        "whatsapp": os.environ.get("ATLAS_COMPONENT_WHATSAPP", "1") == "1",
        "ai": os.environ.get("ATLAS_COMPONENT_AI", "1") == "1",
    }
