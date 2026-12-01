# Auto sync + WhatsApp queue — process & file arrangement

**Date:** 2026-09-14  
**Problem:** Sync log showed only `manual` — Celery beat was never started (no Redis worker in `start-service.ps1`).

## Online research → ATLAS arrangement

| Source | Practice | ATLAS |
|--------|----------|-------|
| Celery Beat docs | Separate beat process + Redis broker | Kept as optional (`airfare.time_tracking_sync` / `_alerts`) |
| FastAPI + Celery guides | Worker + Beat + API as 3 processes | Windows host historically ran **API only** |
| Sense / Synktime | Periodic attendance + alert send | In-process daemon when Celery absent |
| SaaS ops | Manual “drain queue” + auto worker | **Process WA queue** button + auto every 60s |

## Algorithm

```
API lifespan → start_tt_scheduler (if AIRFARE_TT_AUTO_SYNC_ENABLED, default true)
  every sync_interval (300s):
    sync_all_companies(trigger="schedule")  # writes tt_sync_run.trigger=schedule
    process_alert_queue
  every alert_interval (60s):
    evaluate_alerts(today) for companies with connection/settings
    process_alert_queue  # Evolution send
```

Manual:
- **Sync Now** → `trigger=manual`
- **Process WA queue** → `POST /v1/time-tracking/alerts/process-queue`
- **Run auto tick now** → `POST /v1/time-tracking/scheduler/tick`

## Files

| Path | Role |
|------|------|
| `application/tt_scheduler.py` | In-process thread + tick helpers |
| `infrastructure/tasks.py` | Celery beat entries (optional Redis path) |
| `api/main.py` lifespan | Starts/stops scheduler |
| `api/routers/time_tracking.py` | `/scheduler`, `/scheduler/tick`, health fields |
| `config.py` | `tt_auto_sync_*` / `tt_auto_alert_seconds` |
| `atlas-next/.../time-tracking/page.tsx` | Status strip + buttons |
| `scripts/tt_autosync_wa_true_mode_vv.py` | True-mode V&V |

## Operator check

1. Hard-refresh Time Tracking → status **Auto sync: ON**.  
2. Logs → **Run auto tick now** → new row with trigger **`schedule`**.  
3. WhatsApp alerts → **Process WA queue** (also auto every ~60s).
