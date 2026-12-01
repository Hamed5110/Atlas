# Time Tracking — Locked decisions (open questions)

Date: 2026-09-13  
Source: `daily_time_tracking` blueprint — defaults applied so build can proceed.

| # | Question | Locked decision |
|---|----------|-----------------|
| 1 | Reporting manager | Keep `reporting_officer_id` as employee **code** string; resolve to employee by `(company_id, code)`. Soft FK (no DB FK constraint yet) to avoid breaking free-text data. |
| 2 | WhatsApp field | Add `whatsapp_mobile` on employee (E.164 digits; Bahrain often `973…`). |
| 3 | Half-day threshold | **Minutes** of worked time below which status = Half Day (default 240). |
| 4 | Weekly off | **Company calendar** (`tt_calendar_exception`) + optional weekday mask on company prefs. |
| 5 | CDC | **Hybrid watermark + lookback** only (no CDC dependency). |
| 6 | Timezone | Per-company `timezone` preference; default `Asia/Bahrain`. |
| 7 | Production WA | **Evolution API only** (same channel as ATLAS WhatsApp BFF). |
| 8 | Edit punch roles | `SYSTEM_ADMIN`, `HR_MANAGER`, `admin`, `hr` only. |
| 9 | Lookback | Default **48 hours** each sync; Sync Now uses UI date range or 48h. |
| 10 | Multi-company biometric | **One connection record per company** (separate DB or same host/db with different credentials). |
| 11 | WhatsApp late timing | Fire at **shift start + grace + alert_buffer_minutes** (default **15**). Attendance Late still uses grace only. Evolution only. RM + HR. |

Credentials for biometric SQL are stored encrypted server-side only — never in frontend.
