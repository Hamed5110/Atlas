"""In-process Time Tracking scheduler (auto sync + WhatsApp queue).

Why this exists
---------------
Celery beat requires Redis + a separate worker process. On the Windows HCM host,
``start-service.ps1`` only launches uvicorn — so beat never ran and Sync log showed
only ``manual`` triggers. Research (Celery docs, FastAPI+Beat guides) still recommends
Celery for multi-node; for single-node ATLAS we also run an in-API daemon thread so
auto sync works without Redis.

Schedule (defaults)
-------------------
- Biometric sync: every 900s (15 min) → ``sync_all_companies(trigger=\"schedule\")``
- Alerts: every 60s → evaluate today's ladder + ``process_alert_queue``
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

LOGGER = logging.getLogger("airfare.tt_scheduler")


@dataclass
class TtSchedulerState:
    enabled: bool = False
    running: bool = False
    sync_interval_seconds: int = 900
    alert_interval_seconds: int = 60
    last_sync_at: str | None = None
    last_sync_ok: bool | None = None
    last_sync_detail: str = ""
    last_alert_at: str | None = None
    last_alert_ok: bool | None = None
    last_alert_detail: str = ""
    next_sync_hint: str = ""
    tick_count: int = 0
    errors: list[str] = field(default_factory=list)


_state = TtSchedulerState()
_stop = threading.Event()
_thread: threading.Thread | None = None
_lock = threading.Lock()


def get_scheduler_status() -> dict[str, Any]:
    with _lock:
        return {
            "enabled": _state.enabled,
            "running": _state.running,
            "mode": "in_process",
            "sync_interval_seconds": _state.sync_interval_seconds,
            "alert_interval_seconds": _state.alert_interval_seconds,
            "last_sync_at": _state.last_sync_at,
            "last_sync_ok": _state.last_sync_ok,
            "last_sync_detail": _state.last_sync_detail,
            "last_alert_at": _state.last_alert_at,
            "last_alert_ok": _state.last_alert_ok,
            "last_alert_detail": _state.last_alert_detail,
            "next_run_hint": _state.next_sync_hint
            or (
                f"In-process every {_state.sync_interval_seconds}s (sync) / "
                f"{_state.alert_interval_seconds}s (WA queue)"
                if _state.enabled
                else "Scheduler disabled — Sync Now / Process WA queue only"
            ),
            "tick_count": _state.tick_count,
            "recent_errors": list(_state.errors[-5:]),
        }


def _record_error(msg: str) -> None:
    with _lock:
        _state.errors.append(f"{datetime.now(UTC).isoformat()} {msg}")
        if len(_state.errors) > 20:
            _state.errors = _state.errors[-20:]


_FACTORY: Any = None


def session_factory() -> Any:
    """One engine per process, reused by every sync and alert cycle."""
    global _FACTORY
    if _FACTORY is None:
        from airfare_management.config import get_settings
        from airfare_management.infrastructure.database import create_session_factory

        _FACTORY = create_session_factory(get_settings())
    return _FACTORY


def run_scheduled_sync_once() -> dict[str, Any]:
    """One biometric sync cycle for all active connections (trigger=schedule)."""
    from airfare_management.application.time_tracking_service import sync_all_companies

    factory = session_factory()
    with factory() as session:
        results = sync_all_companies(session, trigger="schedule")
        try:
            session.commit()
        except Exception:  # noqa: BLE001
            session.rollback()
    ok = all(bool(r.get("ok")) for r in results) if results else True
    detail = f"companies={len(results)} ok={ok}"
    with _lock:
        _state.last_sync_at = datetime.now(UTC).isoformat()
        _state.last_sync_ok = ok
        _state.last_sync_detail = detail
    return {"ok": ok, "results": results, "detail": detail}


def run_alert_cycle_once() -> dict[str, Any]:
    """Evaluate today's WA ladder for companies with biometric/alert settings + drain queue."""
    from sqlalchemy import select

    from airfare_management.application.time_tracking_service import (
        evaluate_alerts,
        process_alert_queue,
    )
    from airfare_management.infrastructure.time_tracking_schema import (
        TtBiometricConnectionRow,
        TtCompanyAlertSettingsRow,
    )

    factory = session_factory()
    today = date.today()
    evaluated = 0
    with factory() as session:
        cids = set(
            session.scalars(
                select(TtBiometricConnectionRow.company_id).where(
                    TtBiometricConnectionRow.is_active == True  # noqa: E712
                )
            )
        )
        cids |= set(session.scalars(select(TtCompanyAlertSettingsRow.company_id)))
        for cid in cids:
            try:
                evaluate_alerts(session, company_id=str(cid), work_date=today)
                evaluated += 1
            except Exception as exc:  # noqa: BLE001
                LOGGER.exception("tt_alert_eval_failed company=%s", cid)
                _record_error(f"evaluate {cid}: {exc}")
        queue_stats = process_alert_queue(session)
        try:
            session.commit()
        except Exception:  # noqa: BLE001
            session.rollback()
    detail = f"evaluated={evaluated} queue={queue_stats}"
    with _lock:
        _state.last_alert_at = datetime.now(UTC).isoformat()
        _state.last_alert_ok = True
        _state.last_alert_detail = detail
    return {"ok": True, "evaluated": evaluated, "queue": queue_stats, "detail": detail}


def _loop(sync_every: int, alert_every: int) -> None:
    LOGGER.info(
        "tt_scheduler_started sync_every=%ss alert_every=%ss",
        sync_every,
        alert_every,
    )
    with _lock:
        _state.running = True
        _state.next_sync_hint = (
            f"In-process auto: sync every {sync_every}s · WA every {alert_every}s"
        )
    # Small delay so API finishes boot before first ODBC hit
    _stop.wait(15)
    last_sync = 0.0
    last_alert = 0.0
    while not _stop.is_set():
        now = time.monotonic()
        try:
            if now - last_sync >= sync_every:
                run_scheduled_sync_once()
                last_sync = time.monotonic()
            if now - last_alert >= alert_every:
                run_alert_cycle_once()
                last_alert = time.monotonic()
            # Per-company Auto biometric / Auto WhatsApp (UI Start — survives browser close).
            try:
                from airfare_management.application.tt_auto_jobs import run_due_auto_jobs

                run_due_auto_jobs()
            except Exception as auto_exc:  # noqa: BLE001
                LOGGER.exception("tt_auto_jobs_tick_failed")
                _record_error(f"auto_jobs: {auto_exc}"[:300])
            with _lock:
                _state.tick_count += 1
        except Exception as exc:  # noqa: BLE001
            LOGGER.exception("tt_scheduler_tick_failed")
            _record_error(str(exc)[:300])
        _stop.wait(5)
    with _lock:
        _state.running = False
    LOGGER.info("tt_scheduler_stopped")


def start_tt_scheduler(
    *,
    enabled: bool = True,
    sync_interval_seconds: int = 900,
    alert_interval_seconds: int = 60,
) -> dict[str, Any]:
    global _thread
    with _lock:
        _state.enabled = bool(enabled)
        _state.sync_interval_seconds = max(60, int(sync_interval_seconds))
        _state.alert_interval_seconds = max(30, int(alert_interval_seconds))
        if not enabled:
            _state.next_sync_hint = "Scheduler disabled"
            return get_scheduler_status()
        if _thread is not None and _thread.is_alive():
            return get_scheduler_status()
        _stop.clear()
        _thread = threading.Thread(
            target=_loop,
            args=(_state.sync_interval_seconds, _state.alert_interval_seconds),
            name="tt-auto-sync-wa",
            daemon=True,
        )
        _thread.start()
    return get_scheduler_status()


def stop_tt_scheduler() -> None:
    _stop.set()
    t = _thread
    if t is not None and t.is_alive():
        t.join(timeout=8)
