# Employee Daily Time Tracking — UAT & Go-Live

Date: 2026-09-13  
Module: ATLAS Time Tracking (`/v1/time-tracking/*`, atlas-next `/time-tracking`)

## Locked decisions

See [TIME_TRACKING_LOCKED_DECISIONS.md](./TIME_TRACKING_LOCKED_DECISIONS.md).

## WhatsApp channel

**Evolution API only** — queue processor uses `EvolutionClient` (`AIRFARE_EVOLUTION_*`). Provider is locked to `evolution` in settings/API; no Meta Cloud path.

## Go-live checklist

- [ ] Alembic `0016_time_tracking` applied (or tables present via `create_all`)
- [ ] Biometric SQL login is **read-only** (not `sa`) per company connection
- [ ] Connection password stored encrypted server-side only
- [ ] Employee `whatsapp_mobile` populated for reporting managers
- [ ] Company alert settings: HR WA, escalation WA, timezone, provider
- [ ] Evolution enabled (`AIRFARE_EVOLUTION_ENABLED`) with API key + default instance
- [ ] Celery Beat (or Windows task) runs `airfare.time_tracking_sync` every 5 minutes
- [ ] Health strip on Time Tracking screen shows last sync / queue depth

## Red Team V&V (smoke)

1. Password never returned from `GET /v1/time-tracking/connection`
2. Non-HR role cannot `PATCH` punches
3. Unknown biometric emp code → `tt_sync_reject` only
4. Duplicate `iAttendaceId` upsert does not double-insert
5. Alert de-dupe key prevents re-send on second sync
6. Queue does **not** mark sent when provider disabled

## UAT scenarios (18)

| # | Scenario | Pass? |
|---|----------|-------|
| 1 | New punch appears within 5 min scheduled sync | |
| 2 | Sync Now pulls immediately then recomputes | |
| 3 | Source edits OUT → lookback updates local + status | |
| 4 | Duplicate `iAttendaceId` does not double-insert | |
| 5 | Unknown `iUserID` rejected + logged | |
| 6 | Remote DB down → sync fail logged; UI still loads | |
| 7 | Overnight shift first IN / last OUT correct | |
| 8 | Late within grace → Present; beyond → Late + Alert #1 once | |
| 9 | No punch at T0+1h → Alert #2 + Absent (Pending) | |
| 10 | Punch after Alert #2 → Resolved; no Alert #3 | |
| 11 | Missing OUT → Alert #4; late OUT → Resolved | |
| 12 | Manager missing WA → HR fallback logged | |
| 13 | Batch digest lists multiple late staff (when batch on) | |
| 14 | Second sync same day does not re-send Late | |
| 15 | Manual punch edit with reason in audit; unauthorized blocked | |
| 16 | Overlapping shifts rejected on save | |
| 17 | Report totals match grid filters | |
| 18 | Consecutive sync failures trigger admin alert path | |

## Unit tests

```bash
cd "C:\HCM Airfare"
.\.venv\Scripts\python.exe -m pytest tests/unit/test_time_attendance.py -q
```

## Runbook — sync failure

1. Check `GET /v1/time-tracking/health?company_id=…`
2. Inspect latest `tt_sync_run` / `consecutive_failures` on connection
3. Verify network to biometric host and RO credentials
4. Use Sync Now after recovery; confirm watermark advances
5. Process WA queue: `POST /v1/time-tracking/alerts/process-queue`
