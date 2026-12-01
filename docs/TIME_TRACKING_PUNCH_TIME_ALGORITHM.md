# Biometric punch time — research, algorithm, ATLAS fix

**Date:** 2026-09-14  
**Issue:** Wrong First In / Last Out on Attendance grid  
**Site TZ (locked):** `Asia/Bahrain`

## Online research (HCM / biometric)

| Source | Practice |
|--------|----------|
| eSSL eBioServer Parallel Logs | Map **Employee Code** + **Log date & time** (mandatory). Device time = site local. |
| eTimeTrack Lite | “Consider Only First And Last Punch” (FILO) for attendance calculation. |
| Oracle PeopleSoft Time & Labor | Store base TZ; **rules run in local TZ**. |
| Odoo ZK biometric | Device carries its own TZ; punch → correct instant; display local. |
| Deltek Replicon | Display punches in employee local TZ. |
| Equily HCM guide | False UTC / ambiguous local → wrong calendar day & disputes. Use offset or explicit site TZ. |
| SQLServerCentral / pyodbc | DATE + TIME (or DATETIME on **1900-01-01**) must be **composed**; don’t treat time-only as a full UTC instant. |

## Bug in ATLAS (before fix)

1. `sEventTime` / combined stamp labeled `tzinfo=UTC` even though biometric logs are Bahrain wall-clock.  
2. UI used `new Date(iso).toLocaleTimeString()` → browser shifted times (often ±3h).  
3. Split `dEventDate` + `sEventTime` (1900 sentinel) not always composed correctly.

## Correct algorithm (implemented)

```
compose_punch_datetime(dEventDate, sEventTime, site_tz=Asia/Bahrain):
  if sEventTime is DATETIME and year > 1900:
      use date from dEventDate if present else sEventTime.date()
      + time-of-day from sEventTime
  else:  # time-only or 1900-01-01
      dEventDate + time-of-day(sEventTime)
  return naive local wall-clock  # never attach UTC

pair_punches (FILO):
  first_in = earliest IN
  last_out = latest OUT
  if no Direction: min/max of day

API/UI:
  serialize "YYYY-MM-DDTHH:MM:SS" without Z
  display with fmtPunchTime (no Date TZ conversion)
```

## Operator

1. Deploy/restart API + hard-refresh UI.  
2. **Sync Now** (or wait for beat) so days recompute with corrected compose.  
3. **Refresh** Attendance — times should match the biometric device / eTimeTrack.
