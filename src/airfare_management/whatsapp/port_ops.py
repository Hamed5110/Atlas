"""Evolution WhatsApp port discovery + safe .env apply (IQ200).

Official Evolution API (evolutionfoundation / EvolutionAPI):
  SERVER_PORT default **8080**, SERVER_URL=http://localhost:8080
  PostgreSQL lives on **5432** (DATABASE_CONNECTION_URI only — never Evolution HTTP).

Wrong-port failure mode: ATLAS ``AIRFARE_EVOLUTION_BASE_URL`` pointed at 5432 (Postgres)
or another infra port. TCP is "open" but Evolution never accepts the apikey/path.
"""

from __future__ import annotations

import os
import socket
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse, urlunparse
from urllib.request import Request, urlopen

from airfare_management.config import Settings, get_settings
from airfare_management.setup.config_writer import read_env, write_env

# Evolution HTTP candidates (official default first; 8485 = ATLAS WinSW native bind).
_SCAN_PORTS = (8080, 8081, 8082, 8083, 8084, 8085, 8090, 8485, 3000, 5000, 4000)

# Never treat these as Evolution — TCP open does not mean WhatsApp API.
_INFRA_PORTS: dict[int, str] = {
    5432: "PostgreSQL (Evolution database — not the API)",
    1433: "Microsoft SQL Server (HCM)",
    6379: "Redis",
    3389: "ATLAS HCM API/UI",
    3355: "Legacy ATLAS Node (retired)",
    3390: "HCM sidecar probe",
    11434: "Ollama local AI",
    80: "HTTP (ambiguous)",
    443: "HTTPS (ambiguous)",
    22: "SSH",
    25: "SMTP",
    3306: "MySQL",
}

DEFAULT_EVOLUTION_PORT = 8080
_OFFICIAL_DOCS = (
    "https://docs.evolutionfoundation.com.br/en/evolution-api/configuration/env"
)


def port_role(port: int | None) -> str:
    if port is None:
        return "unknown"
    p = int(port)
    if p in _INFRA_PORTS:
        return _INFRA_PORTS[p]
    if p == DEFAULT_EVOLUTION_PORT:
        return "Evolution API (official default SERVER_PORT)"
    if p == 8485:
        return "Evolution API (ATLAS WinSW native bind)"
    if 8080 <= p <= 8099 or p in {3000, 4000, 5000}:
        return "Likely Evolution / Node API"
    return "Unknown service"


def is_infra_port(port: int | None) -> bool:
    return port is not None and int(port) in _INFRA_PORTS


def parse_base_url_port(base_url: str) -> int | None:
    try:
        host = urlparse(base_url or "")
        if host.port:
            return int(host.port)
        if (host.scheme or "").lower() == "https":
            return 443
        if (host.scheme or "").lower() == "http":
            return 80
    except Exception:  # noqa: BLE001
        return None
    return None


def build_local_base_url(port: int, *, host: str = "127.0.0.1") -> str:
    return f"http://{host}:{int(port)}"


def tcp_open(host: str, port: int, timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def port_is_free(port: int, *, bind: str = "0.0.0.0") -> bool:
    """True when nothing is listening / exclusive bind succeeds (AtlasProbe-style)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((bind, int(port)))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def suggest_free_port(start: int = DEFAULT_EVOLUTION_PORT, *, limit: int = 200) -> int | None:
    start = max(1024, int(start))
    if is_infra_port(start):
        start = DEFAULT_EVOLUTION_PORT
    for port in range(start, min(65535, start + limit) + 1):
        if is_infra_port(port):
            continue
        if port_is_free(port):
            return port
    return None


def probe_evolution(
    base_url: str,
    api_key: str,
    *,
    timeout: float = 1.2,
) -> dict[str, Any]:
    """Lightweight Evolution reachability (instances or manager). Rejects raw Postgres."""
    root = (base_url or "").rstrip("/")
    headers = {"apikey": api_key} if api_key else {}
    # Keep path list short — port-check must finish under UI timeouts.
    paths = ("/instance/fetchInstances", "/")
    last_error = "no response"
    for path in paths:
        url = f"{root}{path}"
        try:
            req = Request(url, headers=headers, method="GET")
            with urlopen(req, timeout=timeout) as resp:  # noqa: S310 — operator-controlled local URL
                code = getattr(resp, "status", None) or resp.getcode()
                body_head = (resp.read(64) or b"")[:64]
                # Postgres wire protocol is binary — not HTTP JSON/HTML.
                if body_head.startswith(b"\x00") or b"PostgreSQL" in body_head:
                    return {
                        "ok": False,
                        "url": url,
                        "http_status": int(code),
                        "error": "response looks like a database, not Evolution HTTP",
                    }
                if 200 <= int(code) < 500:
                    return {"ok": True, "url": url, "http_status": int(code), "error": None}
        except HTTPError as exc:
            # Auth/path mismatch still proves HTTP Evolution-like service.
            if exc.code in {401, 403, 404}:
                return {"ok": True, "url": url, "http_status": exc.code, "error": None}
            last_error = f"HTTP {exc.code}"
        except (URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)[:200]
    return {"ok": False, "url": root, "http_status": None, "error": last_error}


def resolve_runtime_env_path(settings: Settings | None = None) -> Path | None:
    """Locate the service .env without inventing secrets."""
    settings = settings or get_settings()
    candidates: list[Path] = []
    for raw in (
        settings.error_journal_path,
        settings.attachment_root,
        settings.document_root,
        settings.backup_root,
    ):
        try:
            p = Path(raw)
            candidates.append(p.parent.parent / "config" / ".env")
            candidates.append(p.parent / "config" / ".env")
            candidates.append(p.parent / ".env")
        except Exception:  # noqa: BLE001
            continue
    program_data = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    candidates.extend(
        [
            program_data / "ATLAS HCM" / "config" / ".env",
            Path(r"D:\ATLAS-HCM-Data\config\.env"),
            Path(r"C:\HCM Airfare\.env"),
            Path.cwd() / ".env",
        ]
    )
    seen: set[str] = set()
    for path in candidates:
        key = str(path).casefold()
        if key in seen:
            continue
        seen.add(key)
        if path.is_file():
            return path
    return None


def _evolution_env_candidates() -> list[Path]:
    roots = [
        Path(r"C:\Program Files\ATLAS HCM\evolution-api"),
        Path(r"C:\HCM Airfare\evolution-api"),
        Path.cwd() / "evolution-api",
    ]
    out: list[Path] = []
    for root in roots:
        out.append(root / ".env")
        out.append(root / "src" / ".env")
    return out


def _safe_read_env(path: Path) -> dict[str, str]:
    """Read .env; Program Files may deny the API service account (Errno 13)."""
    try:
        return read_env(path)
    except OSError as exc:
        return {"__read_error__": f"{type(exc).__name__}: {exc}"}


def read_used_evolution_ports() -> list[dict[str, Any]]:
    """Ports Evolution / ATLAS have been configured to use (history for desk UI)."""
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()

    def _add(source: str, port: int | None, url: str | None = None) -> None:
        if port is None:
            return
        key = (source, int(port))
        if key in seen:
            return
        seen.add(key)
        found.append(
            {
                "source": source,
                "port": int(port),
                "base_url": url or build_local_base_url(int(port)),
                "role": port_role(int(port)),
                "infra": is_infra_port(int(port)),
            }
        )

    for path in _evolution_env_candidates():
        if not path.is_file():
            continue
        values = _safe_read_env(path)
        if values.get("__read_error__"):
            found.append(
                {
                    "source": f"evolution.env:{path}",
                    "port": None,
                    "base_url": None,
                    "role": "unreadable (.env permission)",
                    "infra": False,
                    "error": values["__read_error__"][:160],
                }
            )
            continue
        raw_port = (values.get("SERVER_PORT") or "").strip()
        raw_url = (values.get("SERVER_URL") or "").strip()
        port = int(raw_port) if raw_port.isdigit() else parse_base_url_port(raw_url)
        _add(f"evolution.env:{path}", port, raw_url or None)

    atlas = resolve_runtime_env_path()
    if atlas is not None:
        values = _safe_read_env(atlas)
        if not values.get("__read_error__"):
            url = (values.get("AIRFARE_EVOLUTION_BASE_URL") or "").strip()
            _add(f"atlas.env:{atlas}", parse_base_url_port(url), url or None)

    proc = (os.environ.get("AIRFARE_EVOLUTION_BASE_URL") or "").strip()
    if proc:
        _add("process.env", parse_base_url_port(proc), proc)

    _add("official_default", DEFAULT_EVOLUTION_PORT, build_local_base_url(DEFAULT_EVOLUTION_PORT))
    return found


def sync_evolution_server_env(port: int, *, api_key: str | None = None) -> list[str]:
    """Update Evolution SERVER_PORT / SERVER_URL when the tree is on this machine."""
    if is_infra_port(port):
        raise ValueError(
            f"Port {port} is {port_role(port)} — Evolution SERVER_PORT must be an HTTP API "
            f"port (official default {DEFAULT_EVOLUTION_PORT}). See {_OFFICIAL_DOCS}"
        )
    touched: list[str] = []
    for path in _evolution_env_candidates():
        if not path.is_file():
            continue
        values = read_env(path)
        values["SERVER_PORT"] = str(int(port))
        values["SERVER_URL"] = build_local_base_url(port, host="localhost")
        if api_key and not values.get("AUTHENTICATION_API_KEY"):
            values["AUTHENTICATION_API_KEY"] = api_key
        write_env(path, values)
        touched.append(str(path))
    return touched


def apply_evolution_base_url(
    base_url: str,
    *,
    settings: Settings | None = None,
    sync_evolution: bool = True,
) -> dict[str, Any]:
    """Persist URL to service .env + process env and clear settings cache."""
    settings = settings or get_settings()
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned.startswith("http://") and not cleaned.startswith("https://"):
        raise ValueError("base_url must start with http:// or https://")
    parsed = urlparse(cleaned)
    if not parsed.hostname:
        raise ValueError("base_url host is required")
    port = parse_base_url_port(cleaned)
    if port is None:
        raise ValueError("base_url must include an explicit port (e.g. http://127.0.0.1:8080)")
    if is_infra_port(port):
        raise ValueError(
            f"Port {port} is {port_role(port)}. Evolution API listens on SERVER_PORT "
            f"(default {DEFAULT_EVOLUTION_PORT}), not the database port. "
            f"Use http://127.0.0.1:{DEFAULT_EVOLUTION_PORT} — {_OFFICIAL_DOCS}"
        )

    env_path = resolve_runtime_env_path(settings)
    written = False
    if env_path is not None:
        values = read_env(env_path)
        values["AIRFARE_EVOLUTION_ENABLED"] = values.get("AIRFARE_EVOLUTION_ENABLED") or "true"
        values["AIRFARE_EVOLUTION_BASE_URL"] = cleaned
        write_env(env_path, values)
        written = True

    os.environ["AIRFARE_EVOLUTION_BASE_URL"] = cleaned
    os.environ["AIRFARE_EVOLUTION_ENABLED"] = os.environ.get("AIRFARE_EVOLUTION_ENABLED") or "true"
    get_settings.cache_clear()

    evo_files: list[str] = []
    if sync_evolution and (parsed.hostname or "").casefold() in {"127.0.0.1", "localhost", "::1"}:
        evo_files = sync_evolution_server_env(port, api_key=settings.evolution_api_key or None)

    return {
        "base_url": cleaned,
        "port": port,
        "env_path": str(env_path) if env_path else None,
        "env_written": written,
        "evolution_env_updated": evo_files,
        "settings_reloaded": True,
        "restart_hint": (
            "URL applied for this API process. If Evolution was started on the old port, "
            "use Start Evolution / restart AtlasWhatsApp so SERVER_PORT matches."
        ),
        "docs": _OFFICIAL_DOCS,
    }


def inventory_listen_snapshot(host: str = "127.0.0.1") -> list[dict[str, Any]]:
    """Classify key ATLAS-related ports that are listening now (fast, bounded)."""
    # Only the ports operators confuse — avoid scanning every Evolution candidate twice.
    ports = (DEFAULT_EVOLUTION_PORT, 8485, 8081, 3389, 8443, 5432, 1433, 6379, 11434, 3355)
    rows: list[dict[str, Any]] = []
    for port in ports:
        open_tcp = tcp_open(host, port)
        if not open_tcp and port not in {DEFAULT_EVOLUTION_PORT, 5432, 3389}:
            continue
        rows.append(
            {
                "port": port,
                "tcp_open": open_tcp,
                "role": port_role(port),
                "infra": is_infra_port(port),
                "evolution_candidate": port in _SCAN_PORTS and not is_infra_port(port),
            }
        )
    return rows


def check_evolution_ports(settings: Settings | None = None) -> dict[str, Any]:
    """IQ200 desk report: configured URL vs what is actually answering Evolution HTTP."""
    settings = settings or get_settings()
    configured = (settings.evolution_base_url or "").rstrip("/")
    configured_port = parse_base_url_port(configured)
    host = urlparse(configured).hostname or "127.0.0.1"
    api_key = settings.evolution_api_key or ""
    configured_is_infra = is_infra_port(configured_port)

    current = {
        "base_url": configured,
        "port": configured_port,
        "role": port_role(configured_port),
        "infra": configured_is_infra,
        "tcp_open": bool(configured_port and tcp_open(host, configured_port)),
        "reachable": False,
        "probe": None,
    }
    if configured and api_key and not configured_is_infra:
        probe = probe_evolution(configured, api_key)
        current["probe"] = probe
        current["reachable"] = bool(probe.get("ok"))
    elif configured_is_infra:
        current["probe"] = {
            "ok": False,
            "error": f"Configured port is {port_role(configured_port)} — not Evolution",
        }

    candidates: list[dict[str, Any]] = []
    seen: set[int] = set()
    # Fast scan: official default + ATLAS WinSW native (8485) + near neighbors.
    ports = [DEFAULT_EVOLUTION_PORT, 8485, 8081, 8082, 8083, 8090]
    if configured_port and not is_infra_port(configured_port):
        ports = [configured_port, *[p for p in ports if p != configured_port]]
    # Include ports discovered from readable Evolution .env SERVER_PORT values.
    for used in read_used_evolution_ports():
        up = used.get("port")
        if isinstance(up, int) and not is_infra_port(up) and up not in ports:
            ports.append(up)
    probe_host = host if host not in {"", None} else "127.0.0.1"
    for port in ports:
        if port in seen or is_infra_port(port):
            continue
        seen.add(port)
        open_tcp = tcp_open(probe_host, port)
        entry: dict[str, Any] = {
            "port": port,
            "base_url": build_local_base_url(port, host=probe_host if probe_host != "127.0.0.1" else "127.0.0.1"),
            "tcp_open": open_tcp,
            "reachable": False,
            "recommended": False,
            "role": port_role(port),
            "infra": False,
        }
        # Only HTTP-probe open ports — closed ports need Start Evolution, not deep scan.
        if open_tcp and api_key:
            probe = probe_evolution(entry["base_url"], api_key)
            entry["reachable"] = bool(probe.get("ok"))
            entry["http_status"] = probe.get("http_status")
            entry["probe_error"] = probe.get("error")
        candidates.append(entry)

    # Prefer a port that actually answered as Evolution HTTP.
    recommended = next((c for c in candidates if c["reachable"]), None)
    if recommended is None:
        # Prefer official default if free or already open — never infra.
        default_entry = next(
            (c for c in candidates if c["port"] == DEFAULT_EVOLUTION_PORT), None
        )
        if default_entry is not None:
            recommended = default_entry
        else:
            recommended = next((c for c in candidates if c["tcp_open"]), None)
    if recommended:
        recommended["recommended"] = True

    mismatch = bool(
        current["port"]
        and recommended
        and recommended.get("reachable")
        and int(recommended["port"]) != int(current["port"])
        and not current["reachable"]
    )
    wrong_infra = configured_is_infra

    free = suggest_free_port(DEFAULT_EVOLUTION_PORT)
    used = read_used_evolution_ports()
    listen = inventory_listen_snapshot(host if host not in {"", None} else "127.0.0.1")

    if wrong_infra:
        diagnosis = (
            f"ATLAS URL uses port {configured_port} ({port_role(configured_port)}). "
            f"Evolution API HTTP default is {DEFAULT_EVOLUTION_PORT} "
            f"(SERVER_PORT — official docs). Apply {DEFAULT_EVOLUTION_PORT}, then Start Evolution."
        )
    elif mismatch and recommended:
        diagnosis = (
            f"ATLAS points at port {current['port']} but Evolution answers on "
            f"{recommended['port']} — apply the recommended port."
        )
    elif current["reachable"]:
        diagnosis = "Evolution is reachable on the configured URL."
    elif not any(c["tcp_open"] for c in candidates):
        diagnosis = (
            f"Nothing answered on Evolution scan ports. Start Evolution on "
            f"{DEFAULT_EVOLUTION_PORT} (or Apply free port {free}), then re-check. "
            f"Do not use 5432 — that is PostgreSQL."
        )
    else:
        diagnosis = (
            "A port is open but Evolution did not accept the API key / path. "
            "Confirm AUTHENTICATION_API_KEY matches AIRFARE_EVOLUTION_API_KEY, "
            f"and that the open port is Evolution (not Postgres 5432)."
        )

    return {
        "enabled": settings.evolution_enabled,
        "configured_key": bool(api_key),
        "current": current,
        "candidates": candidates,
        "mismatch": mismatch or wrong_infra,
        "wrong_infra_port": wrong_infra,
        "recommended_port": (
            DEFAULT_EVOLUTION_PORT
            if wrong_infra
            else (recommended["port"] if recommended else DEFAULT_EVOLUTION_PORT)
        ),
        "recommended_base_url": (
            build_local_base_url(DEFAULT_EVOLUTION_PORT)
            if wrong_infra
            else (recommended["base_url"] if recommended else build_local_base_url(DEFAULT_EVOLUTION_PORT))
        ),
        "suggest_free_port": free,
        "used_ports": used,
        "listen_inventory": listen,
        "official_default_port": DEFAULT_EVOLUTION_PORT,
        "docs": _OFFICIAL_DOCS,
        "diagnosis": diagnosis,
    }


def replace_url_port(base_url: str, port: int) -> str:
    if is_infra_port(port):
        raise ValueError(f"Port {port} is {port_role(port)} — not valid for Evolution URL")
    parsed = urlparse((base_url or "").strip() or "http://127.0.0.1:8080")
    host = parsed.hostname or "127.0.0.1"
    scheme = parsed.scheme or "http"
    netloc = f"{host}:{int(port)}"
    return urlunparse((scheme, netloc, "", "", "", "")).rstrip("/")
