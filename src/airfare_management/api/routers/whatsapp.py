"""WhatsApp / Evolution BFF + webhook ingress."""

import json
import logging
import os
import re
import subprocess
from collections.abc import Callable, Generator
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from airfare_management.api.dependencies import Claims
from airfare_management.config import Settings, get_settings
from airfare_management.whatsapp.client import EvolutionClient, EvolutionError
from airfare_management.whatsapp.cta_jwt import consume_cta_token, mint_cta_token, new_external_id, CtaJwtError
from airfare_management.whatsapp import events as wa_events
from airfare_management.whatsapp.gates import AttachmentGateError, validate_attachment_bytes
from airfare_management.whatsapp.nonce import NonceStore, build_button_id, parse_button_payload
from airfare_management.whatsapp.templates import (
    build_marketing_digest,
    list_templates,
    require_template,
)

LOGGER = logging.getLogger("airfare.whatsapp.api")

# Read-only status/list for HR; mutating Evolution control plane is admin-only.
WaReadRoles = ("admin", "SYSTEM_ADMIN", "HR_MANAGER", "hr")
WaMutateRoles = ("admin", "SYSTEM_ADMIN")  # create/send/connect/drain — not bare hr

_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U00002700-\U000027BF"
    "\U0001F600-\U0001F64F"
    "]+",
    flags=re.UNICODE,
)


class CreateInstanceBody(BaseModel):
    instance_name: str = Field(min_length=3, max_length=64)
    mode: Literal["baileys", "cloud"] = "baileys"
    token: str | None = None
    number: str | None = None
    business_id: str | None = None


class SendTextBody(BaseModel):
    instance_name: str
    number: str = Field(min_length=8, max_length=20)
    text: str = Field(min_length=1, max_length=1024)
    external_id: str | None = None


class SendMediaBody(BaseModel):
    instance_name: str
    number: str = Field(min_length=8, max_length=20)
    media_url: str
    file_name: str
    mimetype: str
    caption: str = Field(default="", max_length=1024)
    external_id: str | None = None


class SendTemplateBody(BaseModel):
    instance_name: str
    number: str = Field(min_length=8, max_length=20)
    name: str
    language: str = "en_US"
    components: list[dict[str, Any]] = Field(default_factory=list)
    external_id: str | None = None


class TestSendBody(BaseModel):
    instance_name: str
    number: str = Field(min_length=8, max_length=20)
    template_hint: str = "usr_request_received_en"
    text: str = Field(min_length=1, max_length=1024)


class DigestPreviewBody(BaseModel):
    language: str = "en"
    lines: list[str] = Field(default_factory=list, max_length=40)


class SimulateButtonBody(BaseModel):
    instance_name: str = "lab"
    button_id: str
    sender_jid: str = Field(min_length=8, max_length=32)


class CtaMintBody(BaseModel):
    external_id: str | None = None
    jid: str = Field(min_length=8, max_length=32)
    purpose: str = "download"


class CtaConsumeBody(BaseModel):
    token: str = Field(min_length=20)


# Simple per-process send rate window for digest fallback (E2E-07)
_SEND_WINDOW: list[float] = []
_SEND_LIMIT_PER_MIN = 20


_INSTANCE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,62}[A-Za-z0-9]$")


def _strip_emoji(text: str) -> str:
    return _EMOJI_RE.sub("", text).strip()


def _digits(number: str) -> str:
    return re.sub(r"[^\d]", "", number or "")


def _require_instance_name(name: str) -> str:
    """Reject path/body instance names that are unsafe to proxy to Evolution."""
    cleaned = (name or "").strip()
    if not _INSTANCE_NAME_RE.fullmatch(cleaned):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "invalid_instance_name",
                "message": "Instance name must be 3–64 letters, digits, dots, underscores or hyphens.",
            },
        )
    return cleaned


def _evolution_host_is_local(base_url: str) -> bool:
    host = (urlparse(base_url or "").hostname or "").casefold()
    return host in {"127.0.0.1", "localhost", "::1"}


def _install_root_candidates() -> list[Path]:
    here = Path(__file__).resolve()
    # routers → api → airfare_management → src → install root
    parents = list(here.parents)
    roots: list[Path] = [Path.cwd()]
    if len(parents) > 4:
        roots.append(parents[4])
    if len(parents) > 3:
        roots.append(parents[3])
    # Walk every ancestor looking for evolution-api or start-evolution.ps1
    for parent in parents[:8]:
        roots.append(parent)
    env_root = os.environ.get("AIRFARE_INSTALL_ROOT") or os.environ.get("ATLAS_INSTALL_ROOT")
    if env_root:
        roots.insert(0, Path(env_root))
    # Well-known adopt / Program Files locations (script-not-found on other machines)
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    roots.extend(
        [
            Path(r"C:\HCM Airfare"),
            Path(program_files) / "ATLAS HCM",
            Path(program_files) / "ATLAS HCM" / "bin" / "companion",
        ]
    )
    seen: set[str] = set()
    out: list[Path] = []
    for root in roots:
        try:
            key = str(root.resolve()) if root.exists() else str(root)
        except OSError:
            key = str(root)
        if key in seen:
            continue
        seen.add(key)
        out.append(root)
    return out


def _find_start_evolution_script() -> Path | None:
    for root in _install_root_candidates():
        for candidate in (
            root / "start-evolution.ps1",
            root / "bin" / "companion" / "start-evolution.ps1",
            root / "companion" / "start-evolution.ps1",
        ):
            if candidate.is_file():
                return candidate
    return None


def _find_evolution_src() -> Path | None:
    for root in _install_root_candidates():
        for candidate in (
            root / "evolution-api" / "src",
            root / "src",  # when root is already evolution-api
        ):
            if (candidate / "package.json").is_file():
                return candidate
    return None


def _evolution_deps_report() -> dict[str, Any]:
    """Operator-safe diagnosis of local Evolution tree (no secrets)."""
    evo_src = _find_evolution_src()
    script = _find_start_evolution_script()
    npm_ok = False
    try:
        npm_ok = (
            subprocess.run(  # noqa: S603
                ["where", "npm"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        npm_ok = False
    modules = (evo_src / "node_modules") if evo_src else None
    baileys = (modules / "baileys") if modules else None
    tsx = (modules / "tsx") if modules else None
    postgres_up = False
    try:
        import socket

        with socket.create_connection(("127.0.0.1", 5432), timeout=1.0):
            postgres_up = True
    except OSError:
        postgres_up = False
    missing: list[str] = []
    if evo_src is None:
        missing.append("evolution_source")
    if modules is None or not modules.is_dir():
        missing.append("node_modules")
    elif baileys is not None and not baileys.is_dir():
        missing.append("baileys")
    elif tsx is not None and not tsx.is_dir():
        missing.append("tsx")
    if not npm_ok:
        missing.append("npm")
    if not postgres_up:
        missing.append("postgresql")
    if script is None:
        missing.append("start_evolution_script")
    return {
        "evolution_src_present": evo_src is not None,
        "node_modules_present": bool(modules and modules.is_dir()),
        "baileys_present": bool(baileys and baileys.is_dir()),
        "tsx_present": bool(tsx and tsx.is_dir()),
        "npm_on_path": npm_ok,
        "postgresql_up": postgres_up,
        "start_script_present": script is not None,
        "missing": missing,
        "repair_hint": (
            None
            if not missing
            else (
                "On the ATLAS server run Repair-Evolution-Dependencies.ps1 then "
                "start-evolution.ps1 (or Settings → Start Evolution)."
                if any(m in missing for m in ("node_modules", "baileys", "tsx"))
                else (
                    "Install Node.js so npm is on PATH, then Repair-Evolution-Dependencies.ps1."
                    if "npm" in missing
                    else (
                        "Start the PostgreSQL Windows service, then start-evolution.ps1."
                        if "postgresql" in missing
                        else (
                            "Copy companion\\start-evolution.ps1 next to the API "
                            "(or run Install-ATLAS-Evolution-Startup.ps1)."
                            if "start_evolution_script" in missing
                            else "Evolution source tree missing — reinstall WhatsApp component."
                        )
                    )
                )
            )
        ),
    }


def _read_evolution_status_json(script: Path | None) -> dict[str, Any] | None:
    candidates: list[Path] = []
    if script is not None:
        candidates.append(script.parent / "logs" / "evolution-status.json")
        # companion\ → install root logs
        if script.parent.name.lower() in {"companion"}:
            candidates.append(script.parent.parent.parent / "logs" / "evolution-status.json")
            candidates.append(script.parent.parent / "logs" / "evolution-status.json")
    for root in _install_root_candidates():
        candidates.append(root / "logs" / "evolution-status.json")
    seen: set[str] = set()
    for status_path in candidates:
        key = str(status_path)
        if key in seen:
            continue
        seen.add(key)
        if not status_path.is_file():
            continue
        try:
            raw = json.loads(status_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(raw, dict):
            continue
        return {
            "state": raw.get("state"),
            "exit_code": raw.get("exit_code"),
            "detail": str(raw.get("detail") or "")[:200],
            "start_mode": raw.get("start_mode"),
            "ts": raw.get("ts"),
        }
    return None


class EnsureLocalBody(BaseModel):
    force_restart: bool = False
    repair_deps: bool = True


class WaPortApplyBody(BaseModel):
    """Apply Evolution base URL / port (admin). Prefer port for local fixes."""

    port: int | None = Field(default=None, ge=1024, le=65535)
    base_url: str | None = Field(default=None, max_length=256)
    sync_evolution: bool = True
    restart_local: bool = False


def _run_powershell_file(script: Path, *extra_args: str, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    args = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        *extra_args,
    ]
    return subprocess.run(  # noqa: S603 - fixed powershell + known script path
        args,
        cwd=str(script.parent if script.parent.name.lower() != "companion" else script.parent.parent.parent),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _inline_start_evolution(*, force_restart: bool, repair_deps: bool) -> dict[str, Any]:
    """Start Evolution without start-evolution.ps1 when the tree is present."""
    evo_src = _find_evolution_src()
    if evo_src is None:
        return {
            "ok": False,
            "exit_code": 2,
            "message": "evolution-api\\src not found on this server.",
        }
    # evo_src is normally <install>\evolution-api\src
    if evo_src.name.lower() == "src" and evo_src.parent.name.lower() == "evolution-api":
        install_root = evo_src.parent.parent
    else:
        install_root = evo_src.parent
    # Prefer Repair script next to tree / companion.
    repair = None
    for root in _install_root_candidates():
        for cand in (
            root / "Repair-Evolution-Dependencies.ps1",
            root / "bin" / "companion" / "Repair-Evolution-Dependencies.ps1",
            root / "companion" / "Repair-Evolution-Dependencies.ps1",
        ):
            if cand.is_file():
                repair = cand
                break
        if repair:
            break
    stdout_parts: list[str] = []
    stderr_parts: list[str] = []
    if repair_deps and repair is not None:
        try:
            repaired = _run_powershell_file(repair, timeout=600)
            stdout_parts.append(repaired.stdout or "")
            stderr_parts.append(repaired.stderr or "")
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "exit_code": 504,
                "message": "Dependency repair timed out. Check logs\\evolution-deps-repair.log.",
            }
        except OSError as exc:
            LOGGER.warning("wa_ensure_repair_os_error", extra={"detail": str(exc)[:200]})
    elif repair_deps:
        # Inline npm ci when Repair script is absent but npm exists.
        try:
            ci = subprocess.run(  # noqa: S603
                ["npm.cmd", "ci", "--no-fund", "--no-audit"],
                cwd=str(evo_src),
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
            )
            stdout_parts.append(ci.stdout or "")
            stderr_parts.append(ci.stderr or "")
            if ci.returncode != 0:
                inst = subprocess.run(  # noqa: S603
                    ["npm.cmd", "install", "--no-fund", "--no-audit"],
                    cwd=str(evo_src),
                    capture_output=True,
                    text=True,
                    timeout=600,
                    check=False,
                )
                stdout_parts.append(inst.stdout or "")
                stderr_parts.append(inst.stderr or "")
        except (OSError, subprocess.TimeoutExpired) as exc:
            stderr_parts.append(str(exc)[:200])

    if force_restart:
        try:
            subprocess.run(  # noqa: S603
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-Command",
                    (
                        "Get-NetTCPConnection -LocalPort 8080 -State Listen -EA SilentlyContinue | "
                        "ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -EA SilentlyContinue }"
                    ),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass

    log_dir = install_root / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        log_dir = Path.cwd() / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
    out_log = log_dir / "evolution-out.log"
    err_log = log_dir / "evolution-err.log"
    try:
        with out_log.open("a", encoding="utf-8"):
            pass
        with err_log.open("a", encoding="utf-8"):
            pass
        subprocess.Popen(  # noqa: S603
            ["cmd.exe", "/c", "npm.cmd start"],
            cwd=str(evo_src),
            stdout=out_log.open("a", encoding="utf-8"),
            stderr=err_log.open("a", encoding="utf-8"),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        return {
            "ok": False,
            "exit_code": 1,
            "message": f"Could not launch npm start: {exc!s}"[:200],
            "stdout_tail": "".join(stdout_parts)[-800:],
            "stderr_tail": "".join(stderr_parts)[-400:],
        }

    import time

    import httpx

    ok = False
    for _ in range(45):
        time.sleep(2)
        try:
            resp = httpx.get("http://127.0.0.1:8080/", timeout=2.0)
            if resp.status_code < 500:
                ok = True
                break
        except httpx.HTTPError:
            continue
    return {
        "ok": ok,
        "exit_code": 0 if ok else 1,
        "message": (
            "Evolution is reachable (inline start)."
            if ok
            else "Inline start finished but HTTP :8080 not ready — check logs\\evolution-err.log "
            "and Repair-Evolution-Dependencies.ps1."
        ),
        "stdout_tail": "".join(stdout_parts)[-800:],
        "stderr_tail": "".join(stderr_parts)[-400:],
        "mode": "inline",
    }


def _assert_safe_media_ref(media: str) -> None:
    """Block SSRF via Evolution media fetch: data: URIs or public https only."""
    import ipaddress
    from urllib.parse import urlparse

    value = (media or "").strip()
    if value.startswith("data:"):
        return
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.hostname:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "unsafe_media_url",
                "message": "media_url must be a data URI or an https URL.",
            },
        )
    host = parsed.hostname.lower()
    if host in {"localhost", "metadata.google.internal"} or host.endswith(".local"):
        raise HTTPException(
            status_code=400,
            detail={"code": "unsafe_media_url", "message": "media_url host is not allowed."},
        )
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return
    if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved:
        raise HTTPException(
            status_code=400,
            detail={"code": "unsafe_media_url", "message": "media_url must not target a private host."},
        )


def _client(settings: Settings) -> EvolutionClient:
    return EvolutionClient(settings.evolution_base_url, settings.evolution_api_key)


def _nonce_store(settings: Settings) -> NonceStore:
    return NonceStore(
        settings.redis_url,
        action_hours=settings.whatsapp_nonce_hours,
        replay_hours=settings.whatsapp_nonce_replay_hours,
        sessions=wa_events.session_factory(),
    )


def _rate_limit_or_digest() -> dict[str, Any] | None:
    """Return digest directive when send rate exceeded; else None."""
    import time

    now = time.time()
    cutoff = now - 60
    while _SEND_WINDOW and _SEND_WINDOW[0] < cutoff:
        _SEND_WINDOW.pop(0)
    if len(_SEND_WINDOW) >= _SEND_LIMIT_PER_MIN:
        return {
            "code": "rate_limited",
            "action": "bulk_digest",
            "template_hint": "mgr_bulk_digest_en",
            "message": "Per-minute send cap reached. Use MARKETING digest template with STOP.",
        }
    _SEND_WINDOW.append(now)
    return None


def _instance_is_cloud(settings: Settings, instance_name: str) -> bool:
    meta = wa_events.get_instance_meta(instance_name) or {}
    if str(meta.get("mode") or "").lower() == "cloud":
        return True
    try:
        raw = _client(settings).fetch_instances()
    except EvolutionError:
        return False
    rows = raw if isinstance(raw, list) else []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = (
            row.get("instanceName")
            or row.get("name")
            or (row.get("instance") or {}).get("instanceName")
            or ""
        )
        if str(name) != instance_name:
            continue
        integration = str(row.get("integration") or "")
        return "BUSINESS" in integration.upper()
    return False


def create_whatsapp_router(
    database: Callable[[], Generator[Session, None, None]],
    authorized: Callable[..., Callable[[Claims], Claims]],
) -> APIRouter:
    router = APIRouter(tags=["whatsapp"])

    def require_configured(settings: Settings) -> None:
        if not settings.evolution_enabled:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "evolution_disabled",
                    "message": "Set AIRFARE_EVOLUTION_ENABLED=true and AIRFARE_EVOLUTION_API_KEY.",
                },
            )
        if not settings.evolution_api_key:
            raise HTTPException(status_code=503, detail="AIRFARE_EVOLUTION_API_KEY missing")

    def _friendly_reach_error(raw: str) -> str:
        """Office-readable Evolution failure; never returns keys or full stack traces."""
        text = (raw or "").casefold()
        if "10061" in text or "refused" in text:
            return (
                "Connection refused on the Evolution port — the helper is not running. "
                "On the ATLAS server use Start Evolution on this server, or run "
                "start-evolution.ps1 / restart-service.ps1. If Evolution runs on another "
                "machine, set AIRFARE_EVOLUTION_BASE_URL to that host."
            )
        if "timed out" in text or "timeout" in text:
            return (
                "Evolution timed out — the helper is slow or stuck. "
                "On the ATLAS server use Start Evolution (force) or run "
                "start-evolution.ps1 -ForceRestart."
            )
        if "401" in text or "unauthorized" in text:
            return (
                "Evolution answered, but ATLAS's key does not match. "
                "Ask an administrator to align the Evolution authentication key."
            )
        return (
            "Evolution did not answer. On the ATLAS server start Evolution locally, "
            "or point AIRFARE_EVOLUTION_BASE_URL at a reachable Evolution host, "
            "then wait until this panel shows Connected."
        )

    @router.get("/v1/admin/wa/status")
    def wa_status(
        _: Annotated[Claims, Depends(authorized(*WaReadRoles))],
    ) -> dict[str, Any]:
        settings = get_settings()
        reachable = False
        reach_error = None
        if settings.evolution_enabled and settings.evolution_api_key:
            try:
                _client(settings).fetch_instances()
                reachable = True
            except EvolutionError as exc:
                LOGGER.warning("wa_status_evolution_error", extra={"detail": str(exc)[:200]})
                reach_error = _friendly_reach_error(str(exc))
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("wa_status_unexpected_error", exc_info=True)
                reach_error = _friendly_reach_error(str(exc))
        local_host = _evolution_host_is_local(settings.evolution_base_url)
        script = _find_start_evolution_script()
        evo_src = _find_evolution_src()
        deps = _evolution_deps_report() if local_host else None
        # Native Node tree is enough — Docker is optional and not required on other machines.
        can_ensure = bool(local_host and (script is not None or evo_src is not None))
        remote_hint = None
        if settings.evolution_enabled and not local_host:
            remote_hint = (
                "ATLAS is pointing at a remote Evolution URL. Start Evolution on that host "
                "(native Node+PostgreSQL or Docker — Docker is optional), keep the API key "
                "aligned, and set Evolution SERVER_URL to the same URL ATLAS uses."
            )
        elif settings.evolution_enabled and not reachable:
            if deps and deps.get("missing"):
                remote_hint = deps.get("repair_hint") or (
                    "Local Evolution deps incomplete. Docker is not required — install Node.js "
                    "+ PostgreSQL, then run Repair-Evolution-Dependencies.ps1 and start-evolution.ps1."
                )
            else:
                remote_hint = (
                    "Local Evolution is offline (common after reboot). Docker is not required. "
                    "Use Start Evolution on this server, or run start-evolution.ps1 / "
                    "Install-ATLAS-Evolution-Startup.ps1. Or point AIRFARE_EVOLUTION_BASE_URL "
                    "at Evolution on another machine."
                )
        from airfare_management.whatsapp.port_ops import parse_base_url_port

        from airfare_management.application.wa_keepalive import get_keepalive_status

        return {
            "enabled": settings.evolution_enabled,
            "configured": bool(settings.evolution_api_key),
            "reachable": reachable,
            "reach_error": reach_error,
            "base_url": settings.evolution_base_url if settings.evolution_enabled else None,
            "port": parse_base_url_port(settings.evolution_base_url),
            "local_host": local_host,
            "can_ensure_local": can_ensure,
            "ensure_script_present": script is not None,
            "evolution_src_present": evo_src is not None,
            "deps": deps,
            "docker_required": False,
            "last_ensure": _read_evolution_status_json(script),
            "remote_hint": remote_hint,
            "default_instance": settings.whatsapp_default_instance,
            "webhook_public_url": settings.evolution_webhook_public_url or None,
            "keepalive": get_keepalive_status(),
            "decision_lock": {
                "no_emoji": True,
                "external_id": "uuidv4",
                "cta_jwt_minutes": settings.whatsapp_cta_jwt_minutes,
                "nonce_hours": settings.whatsapp_nonce_hours,
                "cloud_first_buttons": True,
                "templates": len(list_templates()),
            },
        }

    @router.get("/v1/admin/wa/port-check")
    def wa_port_check(
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        """Scan Evolution HTTP ports; never recommend Postgres 5432. Fail soft for UI."""
        from airfare_management.whatsapp.port_ops import (
            DEFAULT_EVOLUTION_PORT,
            build_local_base_url,
            check_evolution_ports,
        )

        try:
            return check_evolution_ports(get_settings())
        except Exception as exc:  # noqa: BLE001 — desk must not 500 the Settings panel
            LOGGER.exception("wa_port_check_failed")
            settings = get_settings()
            return {
                "enabled": settings.evolution_enabled,
                "configured_key": bool(settings.evolution_api_key),
                "current": {
                    "base_url": settings.evolution_base_url,
                    "port": None,
                    "reachable": False,
                    "tcp_open": False,
                    "infra": False,
                    "role": "unknown",
                },
                "candidates": [],
                "mismatch": True,
                "wrong_infra_port": False,
                "recommended_port": DEFAULT_EVOLUTION_PORT,
                "recommended_base_url": build_local_base_url(DEFAULT_EVOLUTION_PORT),
                "suggest_free_port": DEFAULT_EVOLUTION_PORT,
                "used_ports": [],
                "listen_inventory": [],
                "official_default_port": DEFAULT_EVOLUTION_PORT,
                "docs": "https://docs.evolutionfoundation.com.br/en/evolution-api/configuration/env",
                "diagnosis": (
                    f"Port check hit an internal error ({type(exc).__name__}). "
                    f"Apply Evolution default {DEFAULT_EVOLUTION_PORT}, then Start Evolution. "
                    "If deps are missing, run Repair-Evolution-Dependencies.ps1."
                ),
                "error": str(exc)[:240],
            }

    @router.post("/v1/admin/wa/port")
    def wa_port_apply(
        body: WaPortApplyBody,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        """Change AIRFARE_EVOLUTION_BASE_URL (and local Evolution SERVER_PORT) systematically."""
        from airfare_management.whatsapp.port_ops import (
            apply_evolution_base_url,
            build_local_base_url,
            check_evolution_ports,
            replace_url_port,
        )

        settings = get_settings()
        require_configured(settings)
        if body.base_url:
            target = body.base_url.strip().rstrip("/")
        elif body.port is not None:
            current = settings.evolution_base_url or build_local_base_url(body.port)
            target = replace_url_port(current, body.port)
        else:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "port_required",
                    "message": "Provide port (e.g. 8080) or full base_url.",
                },
            )
        try:
            applied = apply_evolution_base_url(
                target, settings=settings, sync_evolution=body.sync_evolution
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail={"code": "invalid_port_url", "message": str(exc)},
            ) from exc

        report = check_evolution_ports(get_settings())
        return {
            "ok": True,
            "applied": applied,
            "restart_local_requested": bool(body.restart_local),
            "next": (
                "Click Start Evolution / Force restart so Evolution binds the new SERVER_PORT, "
                "then re-check."
                if body.restart_local or body.sync_evolution
                else "Re-check port, then Start Evolution if still offline."
            ),
            "port_check": report,
        }

    @router.post("/v1/admin/wa/ensure-local")
    def wa_ensure_local(
        body: EnsureLocalBody,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        """Start or recycle co-located Evolution via start-evolution.ps1 (admin only)."""
        settings = get_settings()
        require_configured(settings)
        if not _evolution_host_is_local(settings.evolution_base_url):
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "evolution_not_local",
                    "message": (
                        "AIRFARE_EVOLUTION_BASE_URL is not localhost. Start Evolution on that "
                        "host, or change the URL back to http://127.0.0.1:8080 for local ensure."
                    ),
                    "base_url": settings.evolution_base_url,
                },
            )
        script = _find_start_evolution_script()
        inline_meta: dict[str, Any] | None = None
        completed_code = 1
        stdout_tail = ""
        stderr_tail = ""
        mode = "script"

        if script is not None:
            args = [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script),
            ]
            if body.force_restart:
                args.append("-ForceRestart")
            LOGGER.info(
                "wa_ensure_local_start",
                extra={"force_restart": body.force_restart, "script": script.name},
            )
            try:
                workdir = script.parent
                if script.parent.name.lower() == "companion":
                    grand = script.parent.parent
                    workdir = grand.parent if grand.name.lower() == "bin" else grand
                completed = subprocess.run(  # noqa: S603
                    args,
                    cwd=str(workdir),
                    capture_output=True,
                    text=True,
                    timeout=300,
                    check=False,
                )
                completed_code = completed.returncode
                stdout_tail = (completed.stdout or "")[-800:]
                stderr_tail = (completed.stderr or "")[-400:]
            except subprocess.TimeoutExpired:
                raise HTTPException(
                    status_code=504,
                    detail={
                        "code": "ensure_timeout",
                        "message": (
                            "start-evolution.ps1 timed out. If npm deps are missing, run "
                            "Repair-Evolution-Dependencies.ps1 (Docker is not required)."
                        ),
                    },
                ) from None
            except OSError as exc:
                LOGGER.warning("wa_ensure_local_os_error", extra={"detail": str(exc)[:200]})
                raise HTTPException(
                    status_code=500,
                    detail={
                        "code": "ensure_failed",
                        "message": "Could not launch start-evolution.ps1 on this server.",
                    },
                ) from None
        else:
            # No companion script — start native Node Evolution from evolution-api\src.
            LOGGER.info(
                "wa_ensure_local_inline",
                extra={"force_restart": body.force_restart, "repair_deps": body.repair_deps},
            )
            inline_meta = _inline_start_evolution(
                force_restart=body.force_restart,
                repair_deps=body.repair_deps,
            )
            completed_code = int(inline_meta.get("exit_code") or 1)
            stdout_tail = str(inline_meta.get("stdout_tail") or "")
            stderr_tail = str(inline_meta.get("stderr_tail") or "")
            mode = "inline"

        status_blob = _read_evolution_status_json(script)
        reachable = False
        reach_error = None
        try:
            _client(settings).fetch_instances()
            reachable = True
        except EvolutionError as exc:
            reach_error = _friendly_reach_error(str(exc))
        except Exception as exc:  # noqa: BLE001
            reach_error = _friendly_reach_error(str(exc))

        ok = completed_code == 0 and reachable
        if inline_meta and inline_meta.get("ok") and reachable:
            ok = True
        message = (
            "Evolution is reachable (native Node — Docker not required)."
            if ok
            else (
                (inline_meta or {}).get("message")
                or (
                    "Evolution ensure finished but :8080 is still unreachable. "
                    "On a machine without Docker: install Node.js + PostgreSQL, run "
                    "Repair-Evolution-Dependencies.ps1, then start-evolution.ps1. "
                    "Or set AIRFARE_EVOLUTION_BASE_URL to Evolution on another host."
                )
            )
        )
        return {
            "ok": ok,
            "exit_code": completed_code,
            "reachable": reachable,
            "reach_error": reach_error,
            "base_url": settings.evolution_base_url,
            "force_restart": body.force_restart,
            "mode": mode,
            "docker_required": False,
            "deps": _evolution_deps_report(),
            "last_ensure": status_blob,
            "stdout_tail": stdout_tail,
            "stderr_tail": stderr_tail,
            "message": message,
        }

    @router.get("/v1/admin/wa/templates")
    def wa_templates(
        _: Annotated[Claims, Depends(authorized(*WaReadRoles))],
    ) -> dict[str, Any]:
        return {
            "templates": list_templates(),
            "note": "Register these names in Meta Business Manager (EN+AR). Cloud-only for interactive.",
        }

    @router.get("/v1/admin/wa/instances")
    def list_instances(
        _: Annotated[Claims, Depends(authorized(*WaReadRoles))],
    ) -> dict[str, Any]:
        settings = get_settings()
        require_configured(settings)
        client = _client(settings)
        try:
            raw = client.fetch_instances()
        except EvolutionError as exc:
            # Fall back to local meta when Evolution is down
            wa_events.push_event(
                event_type="ERROR",
                instance="*",
                summary=str(exc)[:200],
                detail={"payload": getattr(exc, "payload", None)},
            )
            LOGGER.warning("wa_list_instances_failed", extra={"detail": str(exc)[:200]})
            return {
                "instances": wa_events.list_instance_meta(),
                "evolution_error": _friendly_reach_error(str(exc)),
            }

        items: list[dict[str, Any]] = []
        rows = raw if isinstance(raw, list) else raw.get("instance", raw) if isinstance(raw, dict) else []
        if isinstance(rows, dict):
            rows = [rows]
        if not isinstance(rows, list):
            rows = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = (
                row.get("instanceName")
                or row.get("name")
                or (row.get("instance") or {}).get("instanceName")
                or ""
            )
            state = (
                row.get("connectionStatus")
                or row.get("status")
                or (row.get("instance") or {}).get("status")
                or "unknown"
            )
            # fetchInstances.connectionStatus is often STALE (stays "open" after Baileys close).
            # Live connectionState is authoritative — otherwise UI allows Send Test and gets 500.
            if name:
                try:
                    live = client.connection_state(str(name))
                    if isinstance(live, dict):
                        inst = live.get("instance") if isinstance(live.get("instance"), dict) else live
                        live_state = str((inst or {}).get("state") or "").lower()
                        if live_state:
                            state = live_state
                except EvolutionError:
                    pass
            phone = row.get("owner") or row.get("ownerJid") or row.get("number") or ""
            if isinstance(phone, str) and "@" in phone:
                phone = phone.split("@")[0]
            meta = {
                "name": str(name),
                "state": str(state).lower(),
                "phone": str(phone) if phone else None,
                "mode": "cloud" if "BUSINESS" in str(row.get("integration", "")).upper() else "baileys",
            }
            # meta includes name=; set_instance_meta param is instance_name so this is safe
            wa_events.set_instance_meta(str(name), **meta)
            items.append(meta)
        # Merge local-only metas
        known = {i["name"] for i in items}
        for local in wa_events.list_instance_meta():
            if local.get("name") not in known:
                items.append(local)
        return {"instances": items}

    @router.post("/v1/admin/wa/instances")
    def create_instance(
        body: CreateInstanceBody,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        settings = get_settings()
        require_configured(settings)
        if body.mode == "cloud" and not (body.token and body.number and body.business_id):
            raise HTTPException(
                status_code=400,
                detail="Cloud mode requires token, number (Phone Number ID), and business_id",
            )
        integration = "WHATSAPP-BUSINESS" if body.mode == "cloud" else "WHATSAPP-BAILEYS"
        client = _client(settings)
        webhook_url = settings.evolution_webhook_public_url or None
        try:
            result = client.create_instance(
                instance_name=body.instance_name,
                integration=integration,
                qrcode=body.mode == "baileys",
                webhook_url=webhook_url,
                webhook_secret=settings.evolution_webhook_secret,
                token=body.token,
                number=body.number,
                business_id=body.business_id,
            )
        except EvolutionError as exc:
            raise HTTPException(status_code=502, detail={"code": "evolution_error", "message": str(exc), "payload": exc.payload}) from exc

        always_online = None
        if body.mode == "baileys":
            try:
                always_online = client.ensure_always_online(body.instance_name)
            except EvolutionError:
                always_online = {"ok": False}

        qr = None
        if isinstance(result, dict):
            q = result.get("qrcode") or {}
            if isinstance(q, dict):
                qr = q.get("base64")
        wa_events.set_instance_meta(
            body.instance_name,
            state="qrcode" if qr else "connecting",
            mode=body.mode,
            phone=body.number,
        )
        wa_events.push_event(
            event_type="INSTANCE_CREATE",
            instance=body.instance_name,
            summary=f"Created {body.mode} instance",
        )
        return {
            "instance": body.instance_name,
            "mode": body.mode,
            "qrcode_base64": qr,
            "always_online": always_online,
            "raw": result,
        }

    @router.post("/v1/admin/wa/instances/{instance_name}/connect")
    def connect_instance(
        instance_name: str,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        instance_name = _require_instance_name(instance_name)
        settings = get_settings()
        require_configured(settings)
        client = _client(settings)
        try:
            result = client.connect(instance_name)
        except EvolutionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        try:
            always_online = client.ensure_always_online(instance_name)
        except EvolutionError:
            always_online = {"ok": False}
        qr = None
        if isinstance(result, dict):
            qr = (result.get("base64") or (result.get("qrcode") or {}).get("base64"))
        wa_events.push_event(event_type="CONNECT", instance=instance_name, summary="connect called")
        return {
            "instance": instance_name,
            "qrcode_base64": qr,
            "always_online": always_online,
            "raw": result,
        }

    @router.get("/v1/admin/wa/instances/{instance_name}/status")
    def instance_status(
        instance_name: str,
        _: Annotated[Claims, Depends(authorized(*WaReadRoles))],
    ) -> dict[str, Any]:
        instance_name = _require_instance_name(instance_name)
        settings = get_settings()
        require_configured(settings)
        client = _client(settings)
        try:
            result = client.connection_state(instance_name)
        except EvolutionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        state = "unknown"
        if isinstance(result, dict):
            state = str(
                result.get("instance", {}).get("state")
                if isinstance(result.get("instance"), dict)
                else result.get("state") or result.get("status") or "unknown"
            ).lower()
        wa_events.set_instance_meta(instance_name, state=state)
        return {"instance": instance_name, "state": state, "raw": result}

    @router.get("/v1/admin/wa/instances/{instance_name}/qr")
    def instance_qr(
        instance_name: str,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        instance_name = _require_instance_name(instance_name)
        settings = get_settings()
        require_configured(settings)
        client = _client(settings)
        try:
            result = client.connect(instance_name)
        except EvolutionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        qr = None
        if isinstance(result, dict):
            qr = result.get("base64") or (result.get("qrcode") or {}).get("base64")
        return {"instance": instance_name, "qrcode_base64": qr}

    @router.post("/v1/admin/wa/instances/{instance_name}/webhook/sync")
    def sync_webhook(
        instance_name: str,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        instance_name = _require_instance_name(instance_name)
        settings = get_settings()
        require_configured(settings)
        if not settings.evolution_webhook_public_url:
            raise HTTPException(status_code=400, detail="AIRFARE_EVOLUTION_WEBHOOK_PUBLIC_URL not set")
        client = _client(settings)
        try:
            result = client.set_webhook(
                instance_name,
                settings.evolution_webhook_public_url,
                settings.evolution_webhook_secret,
            )
        except EvolutionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {"ok": True, "raw": result}

    @router.post("/v1/admin/wa/send/text")
    def send_text(
        body: SendTextBody,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        settings = get_settings()
        require_configured(settings)
        limited = _rate_limit_or_digest()
        if limited:
            raise HTTPException(status_code=429, detail=limited)
        text = _strip_emoji(body.text)
        if not text:
            raise HTTPException(status_code=400, detail="Empty text after emoji strip")
        number = _digits(body.number)
        external_id = body.external_id or new_external_id()
        # UUID-only external IDs on the wire (decision #2)
        try:
            import uuid as _uuid

            _uuid.UUID(external_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="external_id must be UUIDv4") from exc
        meta = wa_events.get_instance_meta(body.instance_name) or {}
        state = str(meta.get("state") or "").lower()
        if state in {"close", "closed"}:
            queued = wa_events.enqueue_outbox(
                instance=body.instance_name,
                kind="text",
                payload={"number": number, "text": text, "external_id": external_id},
            )
            return {"ok": False, "queued": True, "outbox": queued, "external_id": external_id}
        client = _client(settings)
        try:
            result = client.send_text(body.instance_name, number, text)
        except EvolutionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        wa_events.push_event(
            event_type="SEND_TEXT",
            instance=body.instance_name,
            summary=f"text → {number}",
            detail={"external_id": external_id},
        )
        return {"ok": True, "external_id": external_id, "raw": result}

    @router.post("/v1/admin/wa/send/media")
    def send_media(
        body: SendMediaBody,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        settings = get_settings()
        require_configured(settings)
        instance = _require_instance_name(body.instance_name)
        _assert_safe_media_ref(body.media_url)
        number = _digits(body.number)
        external_id = body.external_id or new_external_id()
        caption = _strip_emoji(body.caption)
        mediatype = "document" if "pdf" in body.mimetype else "image"
        client = _client(settings)
        try:
            result = client.send_media(
                instance,
                number=number,
                mediatype=mediatype,
                mimetype=body.mimetype,
                media=body.media_url,
                file_name=body.file_name,
                caption=caption,
            )
        except EvolutionError as exc:
            # Fallback: text + CTA
            portal = settings.whatsapp_portal_base_url.rstrip("/")
            try:
                token = mint_cta_token(settings, external_id=external_id, jid=number, purpose="download")
                fallback = (
                    f"Document delivery failed. Download: {portal}/portal/wa/download?t={token}"
                )
                client.send_text(instance, number, _strip_emoji(fallback))
            except Exception:  # noqa: BLE001
                LOGGER.exception("media_fallback_failed")
            raise HTTPException(status_code=502, detail={"code": "media_failed", "message": str(exc)}) from exc
        wa_events.push_event(
            event_type="SEND_MEDIA",
            instance=instance,
            summary=f"media → {number}",
            detail={"external_id": external_id, "file": body.file_name},
        )
        return {"ok": True, "external_id": external_id, "raw": result}

    @router.post("/v1/admin/wa/send/template")
    def send_template(
        body: SendTemplateBody,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        settings = get_settings()
        require_configured(settings)
        # Decision #8 — interactive / template path is Cloud-only
        if not _instance_is_cloud(settings, body.instance_name):
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "cloud_required",
                    "message": "Interactive templates require a WHATSAPP-BUSINESS (Cloud) instance.",
                },
            )
        lang = body.language or "en"
        try:
            tpl = require_template(body.name, lang)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"code": str(exc), "message": "Unknown or mismatched template"}) from exc
        number = _digits(body.number)
        external_id = body.external_id or new_external_id()
        payload = {
            "number": number,
            "name": tpl.name,
            "language": body.language if "_" in body.language else f"{tpl.language}_{'US' if tpl.language == 'en' else 'AE'}",
            "components": body.components,
        }
        client = _client(settings)
        try:
            result = client.send_template(body.instance_name, payload)
        except EvolutionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        wa_events.push_event(
            event_type="SEND_TEMPLATE",
            instance=body.instance_name,
            summary=f"{tpl.name} → {number}",
            detail={"external_id": external_id, "category": tpl.category},
        )
        return {"ok": True, "external_id": external_id, "template": tpl.name, "raw": result}

    @router.post("/v1/admin/wa/send/test")
    def send_test(
        body: TestSendBody,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        settings = get_settings()
        require_configured(settings)
        text = _strip_emoji(body.text)
        number = _digits(body.number)
        if not number:
            raise HTTPException(status_code=400, detail="Phone number required")
        external_id = new_external_id()
        client = _client(settings)
        instance = (body.instance_name or settings.whatsapp_default_instance or "").strip()
        # Dual-confirm open — never POST sendText while connecting/close (opaque Evolution 500).
        live = client.require_stable_open(instance)
        if live != "open":
            live = client.wait_until_open(instance, attempts=4, sleep_seconds=1.0)
        if live != "open":
            raise HTTPException(
                status_code=503,
                detail=(
                    f"WhatsApp instance '{instance}' is {live} (not Connected). "
                    "Scan QR in Settings → WhatsApp until status is Connected, then retry. "
                    "Only one Evolution instance may use this phone."
                ),
            )
        try:
            result = client.send_text_resilient(instance, number, text, retries=2)
        except EvolutionError as exc:
            detail = str(exc)
            code = 503 if (exc.status_code == 503 or "refused" in detail.lower()) else 502
            if "Connection Closed" in detail or client.live_state(instance) != "open":
                detail = (
                    f"{detail}. Session not Connected — scan QR for '{instance}' "
                    "(logout duplicate instances sharing the same phone)."
                )
                code = 503
            raise HTTPException(status_code=code, detail=detail) from exc
        return {
            "ok": True,
            "external_id": external_id,
            "template_hint": body.template_hint,
            "raw": result,
        }

    @router.post("/v1/admin/wa/attachments/upload")
    async def upload_attachment(
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
        file: Annotated[UploadFile, File()],
        template_name: str = Query(default="attachment"),
    ) -> dict[str, Any]:
        settings = get_settings()
        data = await file.read()
        filename = file.filename or "upload.bin"
        try:
            gate = validate_attachment_bytes(
                data,
                declared_mime=file.content_type,
                filename=filename,
                max_bytes=settings.whatsapp_max_attachment_bytes,
                require_clamav=settings.whatsapp_require_clamav,
            )
        except AttachmentGateError as exc:
            wa_events.push_event(
                event_type="SECURITY",
                instance="*",
                summary=f"attachment blocked: {exc.code}",
            )
            raise HTTPException(status_code=400, detail={"code": exc.code, "message": str(exc)}) from exc

        ext_id = new_external_id()
        ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        safe_name = f"{ext_id}_{template_name}_{ts}.{gate.extension}"
        root = Path(settings.attachment_root).resolve() / "whatsapp-attachments" / datetime.now(timezone.utc).strftime("%Y-%m-%d")
        root.mkdir(parents=True, exist_ok=True)
        dest = root / safe_name
        dest.write_bytes(data)

        # Local serve URL (dev). Production should replace with S3 pre-sign.
        public = f"{settings.api_base_url.rstrip('/')}/v1/admin/wa/attachments/files/{datetime.now(timezone.utc).strftime('%Y-%m-%d')}/{safe_name}"
        return {
            "ok": True,
            "attachment_id": ext_id,
            "file_name": safe_name,
            "mimetype": gate.mime,
            "mediatype": gate.mediatype,
            "size": gate.size,
            "media_url": public,
            "path": str(dest),
        }

    @router.get("/v1/admin/wa/attachments/files/{day}/{filename}")
    def serve_attachment(
        day: str,
        filename: str,
        _: Annotated[Claims, Depends(authorized(*WaReadRoles))],
    ) -> Any:
        settings = get_settings()
        from fastapi.responses import FileResponse

        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or ".." in filename or "/" in filename:
            raise HTTPException(status_code=400, detail="invalid path")
        path = Path(settings.attachment_root).resolve() / "whatsapp-attachments" / day / filename
        if not path.is_file():
            raise HTTPException(status_code=404, detail="not found")
        return FileResponse(path)

    @router.get("/v1/admin/wa/events")
    def list_events(
        _: Annotated[Claims, Depends(authorized(*WaReadRoles))],
        limit: int = Query(default=50, ge=1, le=50),
    ) -> dict[str, Any]:
        return {"events": wa_events.list_events(limit)}

    @router.post("/v1/admin/wa/nonce/issue")
    def issue_nonce(
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
        external_id: str = Query(...),
        action: str = Query(...),
        recipient_jid: str = Query(...),
    ) -> dict[str, Any]:
        settings = get_settings()
        store = _nonce_store(settings)
        nonce = store.issue(
            external_id=external_id,
            action=action,
            recipient_jid=_digits(recipient_jid),
        )
        button_id = build_button_id(action, external_id, nonce)
        return {"nonce": nonce, "button_id": button_id, "ttl_hours": settings.whatsapp_nonce_hours}

    @router.post("/v1/admin/wa/digest/preview")
    def digest_preview(
        body: DigestPreviewBody,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        text = build_marketing_digest(language=body.language, lines=body.lines, include_stop=True)
        if "STOP" not in text:
            raise HTTPException(status_code=500, detail="digest_missing_stop")
        return {
            "ok": True,
            "category": "MARKETING",
            "text": text,
            "template_hint": "mgr_bulk_digest_en" if body.language.startswith("en") else "mgr_bulk_digest_ar",
        }

    @router.post("/v1/admin/wa/cta/mint")
    def cta_mint(
        body: CtaMintBody,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        settings = get_settings()
        external_id = body.external_id or new_external_id()
        try:
            token = mint_cta_token(
                settings,
                external_id=external_id,
                jid=_digits(body.jid),
                purpose=body.purpose,
            )
        except CtaJwtError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        portal = (settings.whatsapp_portal_base_url or settings.api_base_url).rstrip("/")
        return {
            "ok": True,
            "external_id": external_id,
            "token": token,
            "ttl_minutes": settings.whatsapp_cta_jwt_minutes,
            "url": f"{portal}/portal/wa/{body.purpose}?t={token}",
        }

    @router.post("/v1/admin/wa/cta/consume")
    def cta_consume(
        body: CtaConsumeBody,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        settings = get_settings()
        try:
            claims = consume_cta_token(settings, body.token, wa_events.session_factory())
        except CtaJwtError as exc:
            raise HTTPException(status_code=401, detail={"code": str(exc)}) from exc
        return {"ok": True, "claims": {k: claims[k] for k in ("sub", "jid", "purpose", "jti", "exp") if k in claims}}

    @router.post("/v1/admin/wa/lab/simulate-button")
    def lab_simulate_button(
        body: SimulateButtonBody,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        """Lab-only Approve cascade without Meta — feeds the same webhook handler path."""
        settings = get_settings()
        try:
            parsed = parse_button_payload(body.button_id)
            store = _nonce_store(settings)
            store.validate_and_consume(parsed, _digits(body.sender_jid))
        except ValueError as exc:
            wa_events.push_event(
                event_type="BUTTON_FAIL",
                instance=body.instance_name,
                summary=str(exc),
                detail={"button_id": body.button_id},
            )
            return {"ok": False, "reason": str(exc), "processed": False}
        wa_events.push_event(
            event_type="BUTTON_OK",
            instance=body.instance_name,
            summary=f"{parsed.action} {parsed.external_id}",
            detail={"jid": _digits(body.sender_jid), "lab": True},
        )
        return {
            "ok": True,
            "action": parsed.action,
            "external_id": parsed.external_id,
            "processed": True,
            "lab": True,
        }

    @router.get("/v1/admin/wa/outbox")
    def wa_outbox(
        _: Annotated[Claims, Depends(authorized(*WaReadRoles))],
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        return {"outbox": wa_events.list_outbox(limit)}

    @router.post("/v1/admin/wa/outbox/{instance_name}/drain")
    def wa_outbox_drain(
        instance_name: str,
        _: Annotated[Claims, Depends(authorized(*WaMutateRoles))],
    ) -> dict[str, Any]:
        ready = wa_events.drain_outbox(instance_name)
        return {"ok": True, "ready": ready, "count": len(ready)}

    async def _handle_evolution_webhook(
        request: Request,
        authorization: str | None,
        *,
        event_path: str | None = None,
    ) -> dict[str, Any]:
        """Ingress for Evolution webhooks (base URL and byEvents path suffixes)."""
        settings = get_settings()
        expected = f"Bearer {settings.evolution_webhook_secret}"
        if not authorization or authorization != expected:
            wa_events.push_event(
                event_type="SECURITY",
                instance="*",
                summary="webhook rejected: bad signature",
            )
            raise HTTPException(status_code=401, detail="unauthorized")

        try:
            payload = await request.json()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail="invalid json") from exc

        # Evolution byEvents posts to /webhook/evolution/{event-kebab}; payload.event may also be set.
        path_event = (event_path or "").strip("/").replace("-", ".") if event_path else ""
        event = str(payload.get("event") or payload.get("type") or path_event or "unknown")
        instance = str(payload.get("instance") or "*")
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        wa_events.push_event(
            event_type=event.upper(),
            instance=instance,
            summary=event,
            detail={"keys": list(data.keys())[:20], "path": event_path or ""},
        )

        # Connection updates
        if "CONNECTION" in event.upper():
            state = str(
                (data.get("state") or data.get("status") or "")
            ).lower()
            if state:
                wa_events.set_instance_meta(instance, state=state)
            if state == "open":
                wa_events.drain_outbox(instance)

        # QR updates
        if "QRCODE" in event.upper():
            qr = data.get("qrcode") or data.get("base64")
            if isinstance(qr, dict):
                qr = qr.get("base64")
            if isinstance(qr, str) and qr:
                wa_events.set_instance_meta(instance, state="qrcode", last_qr=qr[:80] + "…")

        # Button clicks
        button_id = _extract_button_id(data)
        if button_id:
            remote = ""
            key = data.get("key") if isinstance(data.get("key"), dict) else {}
            remote = str(key.get("remoteJid") or "")
            jid = _digits(remote.split("@")[0] if remote else "")
            try:
                parsed = parse_button_payload(button_id)
                store = _nonce_store(settings)
                store.validate_and_consume(parsed, jid)
                wa_events.push_event(
                    event_type="BUTTON_OK",
                    instance=instance,
                    summary=f"{parsed.action} {parsed.external_id}",
                    detail={"jid": jid},
                )
                # Confirm to manager (best-effort)
                if settings.evolution_enabled and settings.evolution_api_key and jid:
                    try:
                        _client(settings).send_text(
                            instance,
                            jid,
                            f"Action recorded: {parsed.action}. Request reference: {parsed.external_id}. Status updated.",
                        )
                    except EvolutionError:
                        LOGGER.warning("confirm_send_failed", exc_info=True)
                return {
                    "ok": True,
                    "action": parsed.action,
                    "external_id": parsed.external_id,
                    "processed": True,
                }
            except ValueError as exc:
                reason = str(exc)
                wa_events.push_event(
                    event_type="BUTTON_FAIL",
                    instance=instance,
                    summary=reason,
                    detail={"button_id": button_id, "jid": jid},
                )
                if settings.evolution_enabled and settings.evolution_api_key and jid:
                    try:
                        msg = (
                            "This request has expired. A new approval message has been sent."
                            if reason == "expired"
                            else f"This action could not be processed. Reason: {reason}. If urgent, use the portal link."
                        )
                        _client(settings).send_text(instance, jid, msg)
                    except EvolutionError:
                        LOGGER.warning("error_notify_failed", exc_info=True)
                return {"ok": False, "reason": reason, "processed": False}

        return {"ok": True, "processed": False}

    @router.post("/v1/webhook/evolution")
    async def evolution_webhook(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        return await _handle_evolution_webhook(request, authorization)

    @router.post("/v1/webhook/evolution/{event_path:path}")
    async def evolution_webhook_by_event(
        event_path: str,
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        # Evolution webhookByEvents / byEvents appends kebab event names:
        # /connection-update, /messages-upsert, /messages-update, /qrcode-updated, ...
        return await _handle_evolution_webhook(request, authorization, event_path=event_path)

    return router


def _extract_button_id(data: dict[str, Any]) -> str | None:
    msg = data.get("message") if isinstance(data.get("message"), dict) else {}
    for key in ("buttonsResponseMessage", "templateButtonReplyMessage", "listResponseMessage"):
        node = msg.get(key)
        if isinstance(node, dict):
            for field in ("selectedButtonId", "selectedId", "id", "buttonId"):
                val = node.get(field)
                if isinstance(val, str) and "|" in val:
                    return val
    # Cloud interactive
    interactive = msg.get("interactiveResponseMessage") or msg.get("interactive")
    if isinstance(interactive, dict):
        br = interactive.get("buttonReply") or interactive.get("nativeFlowResponseMessage") or {}
        if isinstance(br, dict):
            for field in ("id", "selectedButtonId"):
                val = br.get(field)
                if isinstance(val, str) and "|" in val:
                    return val
    return None
