"""Celery worker composition for asynchronous operational jobs."""

from datetime import UTC, datetime

from celery import Celery  # type: ignore[import-untyped]

from airfare_management.config import get_settings

settings = get_settings()
celery_app = Celery(
    "airfare_management",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=("json",),
    enable_utc=True,
    timezone="UTC",
    task_track_started=True,
)


def _bind_stores() -> None:
    """The worker keeps the repair KB and WhatsApp events in MSSQL, exactly like the API."""
    from airfare_management.application import time_tracking_ops
    from airfare_management.application.tt_scheduler import session_factory
    from airfare_management.whatsapp import events as wa_events

    if not time_tracking_ops.kb_store_configured():
        time_tracking_ops.configure_kb_store(session_factory())
    if not wa_events.store_configured():
        wa_events.configure_store(session_factory())


@celery_app.task(name="airfare.system_health")  # type: ignore[untyped-decorator]
def system_health() -> dict[str, str]:
    """Return a timestamped worker health result."""
    return {"status": "ok", "checked_at": datetime.now(UTC).isoformat()}

@celery_app.task(name="airfare.time_tracking_sync")  # type: ignore[untyped-decorator]
def time_tracking_sync() -> dict:
    """Pull biometric punches for all active company connections (every 5 min)."""
    from airfare_management.application.tt_scheduler import run_scheduled_sync_once

    _bind_stores()
    return run_scheduled_sync_once()


@celery_app.task(name="airfare.time_tracking_alerts")  # type: ignore[untyped-decorator]
def time_tracking_alerts() -> dict:
    """Evaluate WA ladder + drain Evolution queue (every 1 min when Celery beat is up)."""
    from airfare_management.application.tt_scheduler import run_alert_cycle_once

    _bind_stores()
    return run_alert_cycle_once()


celery_app.conf.beat_schedule = {
    **(getattr(celery_app.conf, "beat_schedule", {}) or {}),
    "time-tracking-sync-every-5-min": {
        "task": "airfare.time_tracking_sync",
        "schedule": 300.0,
    },
    "time-tracking-alerts-every-1-min": {
        "task": "airfare.time_tracking_alerts",
        "schedule": 60.0,
    },
}
