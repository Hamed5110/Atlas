"""WhatsApp webhook / connection events and disconnect outbox (admin monitor).

Events and outbox rows are persisted to MSSQL (``wa_event_log`` / ``wa_outbox``) once
``configure_store`` is called at app start; the deques are a hot cache of recent rows.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from airfare_management.infrastructure.ops_store_schema import WaEventLogRow, WaOutboxRow

LOGGER = logging.getLogger("airfare.whatsapp.events")

EVENT_RETENTION_DAYS = 90

_LOCK = threading.Lock()
_EVENTS: deque[dict[str, Any]] = deque(maxlen=50)
_INSTANCE_META: dict[str, dict[str, Any]] = {}
_SESSIONS: Callable[[], Session] | None = None


def _persist(write: Callable[[Session], None]) -> None:
    sessions = _SESSIONS
    if sessions is None:
        return
    try:
        with sessions() as session:
            write(session)
            session.commit()
    except Exception:  # noqa: BLE001 — monitor persistence must never break a send
        LOGGER.warning("wa_store_write_failed", exc_info=True)


def store_configured() -> bool:
    return _SESSIONS is not None


def session_factory() -> Callable[[], Session] | None:
    """The MSSQL session factory bound at app start (None in tests without a database)."""
    return _SESSIONS


def configure_store(sessions: Callable[[], Session] | None) -> None:
    """Bind MSSQL persistence and hydrate the caches from recent rows."""
    global _SESSIONS
    _SESSIONS = sessions
    if sessions is None:
        return
    try:
        with sessions() as session:
            cutoff = datetime.now(UTC) - timedelta(days=EVENT_RETENTION_DAYS)
            session.execute(delete(WaEventLogRow).where(WaEventLogRow.occurred_at < cutoff))
            session.commit()
            events = session.scalars(
                select(WaEventLogRow).order_by(WaEventLogRow.occurred_at.desc()).limit(_EVENTS.maxlen)
            ).all()
            outbox = session.scalars(
                select(WaOutboxRow).order_by(WaOutboxRow.created_at.desc()).limit(_OUTBOX.maxlen)
            ).all()
    except Exception:  # noqa: BLE001
        LOGGER.warning("wa_store_hydrate_failed", exc_info=True)
        return
    with _LOCK:
        _EVENTS.clear()
        _EVENTS.extend(
            {
                "ts": _as_utc(e.occurred_at).timestamp(),
                "event_type": e.event_type,
                "instance": e.instance,
                "summary": e.summary,
                "detail": e.detail or {},
            }
            for e in events
        )
        _OUTBOX.clear()
        for o in outbox:
            row = {
                "id": o.id,
                "ts": _as_utc(o.created_at).timestamp(),
                "instance": o.instance,
                "kind": o.kind,
                "payload": o.payload or {},
                "reason": o.reason,
                "status": o.status,
            }
            if o.error:
                row["error"] = o.error
            _OUTBOX.append(row)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def push_event(
    *,
    event_type: str,
    instance: str,
    summary: str,
    detail: dict[str, Any] | None = None,
) -> None:
    row = {
        "ts": time.time(),
        "event_type": event_type,
        "instance": instance,
        "summary": summary,
        "detail": detail or {},
    }
    with _LOCK:
        _EVENTS.appendleft(row)
    _persist(
        lambda s: s.add(
            WaEventLogRow(
                occurred_at=datetime.fromtimestamp(row["ts"], UTC),
                event_type=event_type[:50],
                instance=(instance or "")[:100],
                summary=(summary or "")[:500],
                detail=row["detail"],
            )
        )
    )


def list_events(limit: int = 50) -> list[dict[str, Any]]:
    with _LOCK:
        return list(_EVENTS)[: max(1, min(limit, 50))]


def set_instance_meta(instance_name: str, **fields: Any) -> None:
    # Callers often pass **{"name": ...}; param must not be named "name" or Python raises
    # TypeError before we can pop it.
    fields.pop("name", None)
    with _LOCK:
        cur = _INSTANCE_META.get(instance_name, {})
        cur.update(fields)
        cur["name"] = instance_name
        _INSTANCE_META[instance_name] = cur


def get_instance_meta(name: str) -> dict[str, Any] | None:
    with _LOCK:
        return dict(_INSTANCE_META[name]) if name in _INSTANCE_META else None


def list_instance_meta() -> list[dict[str, Any]]:
    with _LOCK:
        return [dict(v) for v in _INSTANCE_META.values()]


# Disconnect recovery outbox (E2E-08) — queue outbound payloads while session closed.
_OUTBOX: deque[dict[str, Any]] = deque(maxlen=200)


def enqueue_outbox(
    *,
    instance: str,
    kind: str,
    payload: dict[str, Any],
    reason: str = "disconnected",
) -> dict[str, Any]:
    row = {
        "id": f"ob-{int(time.time() * 1000)}-{uuid4().hex[:8]}",
        "ts": time.time(),
        "instance": instance,
        "kind": kind,
        "payload": payload,
        "reason": reason,
        "status": "queued",
    }
    with _LOCK:
        _OUTBOX.appendleft(row)
    _persist(
        lambda s: s.add(
            WaOutboxRow(
                id=row["id"],
                created_at=datetime.fromtimestamp(row["ts"], UTC),
                instance=(instance or "")[:100],
                kind=kind[:50],
                payload=payload,
                reason=(reason or "")[:100],
                status="queued",
            )
        )
    )
    push_event(
        event_type="OUTBOX_QUEUED",
        instance=instance,
        summary=f"{kind} queued ({reason})",
        detail={"id": row["id"]},
    )
    return row


def list_outbox(limit: int = 50) -> list[dict[str, Any]]:
    with _LOCK:
        return [dict(x) for x in list(_OUTBOX)[: max(1, min(limit, 200))]]


def _set_status(ids: list[str], status: str, error: str | None = None) -> None:
    def write(session: Session) -> None:
        for row in session.scalars(select(WaOutboxRow).where(WaOutboxRow.id.in_(ids))):
            row.status = status
            if error:
                row.error = error[:500]

    if ids:
        _persist(write)


def drain_outbox(instance: str) -> list[dict[str, Any]]:
    """Mark queued items for an instance as ready after reconnect (caller re-sends)."""
    ready: list[dict[str, Any]] = []
    with _LOCK:
        for row in _OUTBOX:
            if row.get("instance") == instance and row.get("status") == "queued":
                row["status"] = "ready"
                ready.append(dict(row))
    if ready:
        _set_status([r["id"] for r in ready], "ready")
        push_event(
            event_type="OUTBOX_DRAIN",
            instance=instance,
            summary=f"{len(ready)} queued message(s) ready after reconnect",
        )
    return ready


def mark_outbox(outbox_id: str, status: str, *, error: str | None = None) -> None:
    """Update a drained outbox row after send attempt."""
    with _LOCK:
        for row in _OUTBOX:
            if row.get("id") == outbox_id:
                row["status"] = status
                if error:
                    row["error"] = error
                break
    _set_status([outbox_id], status, error)
