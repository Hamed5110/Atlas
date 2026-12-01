# Time Tracking — True-mode Red Team V&V (live)

**Date:** 2026-09-14  
**Mode:** True-live against `http://127.0.0.1:3389`  
**Script:** `C:\HCM Airfare\scripts\tt_true_mode_live_vv.py`  
**JSON:** `docs/TIME_TRACKING_TRUE_MODE_VV.json`  
**Unit suite:** `pytest tests/unit/test_time_tracking_redteam.py --noconftest` → **40 passed**

## Verdict: **GREEN**

| Check | Result | Evidence |
|-------|--------|----------|
| API health | PASS | `:3389` ok |
| Admin login identity | PASS | HTTP 200 |
| Company identity | PASS | `DEFAULT` / `11111111-…` |
| Biometric connection config | PASS | Host `192.168.15.10`, DB **`etimetracklite1`**, user `sa`, password set |
| Test Connection | AMBER/FAIL (flaky) | Intermittent TCP timeout `08001` from agent path |
| **Sync Now** | **PASS** | `fetched=771`, `inserted=744`, `rejected=27` |
| Sync runs / health | PASS | `status=success`, failures=0, watermark=`423823` |
| Attendance punches | **PASS** | `with_first_in=37` of 50 sample rows |

## Root causes fixed (why times were not coming)

1. **Full-table sync hang** — `iAttendanceId > 0 OR lookback` pulled ~400k rows and froze the API worker.  
   → Bounded `TOP 5000`, first sync = today/yesterday via `dEventDate`.
2. **Worker pool lock** — hung Sync / duplicate uvicorn + stuck V&V scripts blocked other API calls.  
3. **Employee mapping** — device `iUserID` `1` now maps to code `0001`.  
4. **Naive vs aware datetime** — recompute no longer TypeErrors after sync.

## Operator

Hard-refresh Attendance → **Refresh**. You should see First In / Last Out for matched employees. Open **Logs** if needed. Prefer VLAN PC for stable Test Connection; Sync succeeded in this true-mode run.
