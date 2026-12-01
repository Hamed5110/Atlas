"""In-process Evolution WhatsApp keepalive (soft reconnect + alwaysOnline).

Why
---
Baileys (EvolutionAPI) keeps a WebSocket with ``keepAliveIntervalMs=30_000``. When the
host briefly stalls or WhatsApp drops the socket (408 timedOut / 428), the instance
moves to ``close``. Without traffic ATLAS never noticed — Settings showed offline until
the next send. Hard heal (logout/delete) would wipe credentials; this daemon only calls
``/instance/connect`` and ensures ``alwaysOnline`` (markOnlineOnConnect).

Refs: EvolutionAPI baileys.service keepAliveIntervalMs; PR #2732 (408 reconnect);
docs settings alwaysOnline → markOnlineOnConnect.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

LOGGER = logging.getLogger("airfare.wa_keepalive")


@dataclass
class WaKeepaliveState:
    enabled: bool = False
    running: bool = False
    interval_seconds: int = 90
    last_tick_at: str | None = None
    last_ok: bool | None = None
    last_detail: str = ""
    last_instance: str | None = None
    last_state: str | None = None
    always_online_applied: bool = False
    tick_count: int = 0
    reconnect_count: int = 0
    errors: list[str] = field(default_factory=list)


_state = WaKeepaliveState()
_stop = threading.Event()
_thread: threading.Thread | None = None
_lock = threading.Lock()


def get_keepalive_status() -> dict[str, Any]:
    with _lock:
        return {
            "enabled": _state.enabled,
            "running": _state.running,
            "interval_seconds": _state.interval_seconds,
            "last_tick_at": _state.last_tick_at,
            "last_ok": _state.last_ok,
            "last_detail": _state.last_detail,
            "last_instance": _state.last_instance,
            "last_state": _state.last_state,
            "always_online_applied": _state.always_online_applied,
            "tick_count": _state.tick_count,
            "reconnect_count": _state.reconnect_count,
            "recent_errors": list(_state.errors[-5:]),
        }


def _record_error(msg: str) -> None:
    with _lock:
        _state.errors.append(f"{datetime.now(UTC).isoformat()} {msg}")
        if len(_state.errors) > 20:
            _state.errors = _state.errors[-20:]


def run_keepalive_once() -> dict[str, Any]:
    """One soft tick: ensure alwaysOnline once, soft-reconnect if not open."""
    from airfare_management.config import get_settings
    from airfare_management.whatsapp.client import EvolutionClient, EvolutionError

    settings = get_settings()
    result: dict[str, Any] = {
        "enabled": bool(settings.evolution_enabled),
        "ok": False,
        "action": "skip",
    }
    if not settings.evolution_enabled or not settings.evolution_api_key:
        result["detail"] = "evolution_disabled"
        with _lock:
            _state.last_tick_at = datetime.now(UTC).isoformat()
            _state.last_ok = False
            _state.last_detail = "evolution_disabled"
        return result

    client = EvolutionClient(
        base_url=settings.evolution_base_url,
        api_key=settings.evolution_api_key,
    )
    preferred = (settings.whatsapp_default_instance or "").strip() or "atlas"
    # Drop lab/smoke rivals so they cannot kick 97334130996 / CENTRAHUB offline.
    try:
        from airfare_management.whatsapp.client import _instance_row_name, is_lab_instance_name

        rows = client.fetch_instances()
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                rival = _instance_row_name(row)
                if not rival or rival.casefold() == preferred.casefold():
                    continue
                if not is_lab_instance_name(rival):
                    continue
                try:
                    client.logout(rival, force=True)
                    client.delete_instance(rival, force=True)
                    result.setdefault("removed_rivals", []).append(rival)
                    LOGGER.info("wa_keepalive_removed_lab_rival %s", rival)
                except Exception as exc:  # noqa: BLE001
                    _record_error(f"rival:{rival}:{exc}"[:160])
    except EvolutionError:
        pass

    try:
        name, listed = client.resolve_open_instance(preferred)
    except EvolutionError as exc:
        detail = f"unreachable:{exc}"[:200]
        LOGGER.warning("wa_keepalive_unreachable %s", detail)
        _record_error(detail)
        with _lock:
            _state.last_tick_at = datetime.now(UTC).isoformat()
            _state.last_ok = False
            _state.last_detail = detail
            _state.tick_count += 1
        result["detail"] = detail
        return result

    target = (name or preferred).strip()
    result["instance"] = target

    with _lock:
        need_settings = not _state.always_online_applied
    if need_settings:
        applied = client.ensure_always_online(target)
        result["always_online"] = applied
        if applied.get("ok"):
            with _lock:
                _state.always_online_applied = True

    before = client.live_state(target)
    soft = client.soft_reconnect(target) if before != "open" else {
        "instance": target,
        "before": before,
        "after": before,
        "action": "none",
    }
    after = str(soft.get("after") or client.live_state(target))
    ok = after == "open"
    detail = f"{soft.get('action')}:{before}->{after}"
    result.update({"ok": ok, "action": soft.get("action"), "before": before, "after": after, "detail": detail})

    with _lock:
        _state.last_tick_at = datetime.now(UTC).isoformat()
        _state.last_ok = ok
        _state.last_detail = detail
        _state.last_instance = target
        _state.last_state = after
        _state.tick_count += 1
        if soft.get("action") == "connect" and ok:
            _state.reconnect_count += 1

    if soft.get("action") == "connect":
        LOGGER.info("wa_keepalive_reconnect instance=%s %s", target, detail)
    return result


def _loop(interval: int) -> None:
    LOGGER.info("wa_keepalive_started interval=%ss", interval)
    with _lock:
        _state.running = True
    _stop.wait(20)  # let API + Evolution finish boot
    while not _stop.is_set():
        try:
            run_keepalive_once()
        except Exception as exc:  # noqa: BLE001
            LOGGER.exception("wa_keepalive_tick_failed")
            _record_error(str(exc)[:300])
        _stop.wait(max(30, interval))
    with _lock:
        _state.running = False
    LOGGER.info("wa_keepalive_stopped")


def start_wa_keepalive(*, enabled: bool = True, interval_seconds: int = 90) -> dict[str, Any]:
    global _thread
    with _lock:
        _state.enabled = bool(enabled)
        _state.interval_seconds = max(30, int(interval_seconds))
        if not enabled:
            return get_keepalive_status()
        if _thread is not None and _thread.is_alive():
            return get_keepalive_status()
        _stop.clear()
        _state.always_online_applied = False
        _thread = threading.Thread(
            target=_loop,
            args=(_state.interval_seconds,),
            name="wa-evolution-keepalive",
            daemon=True,
        )
        _thread.start()
    return get_keepalive_status()


def stop_wa_keepalive() -> None:
    _stop.set()
    t = _thread
    if t is not None and t.is_alive():
        t.join(timeout=8)
