# Time Tracking WhatsApp alerts — process & file arrangement

**Date:** 2026-09-14  
**Channel:** Evolution API only (locked)  
**Recipients:** Reporting manager (`reporting_officer_id` → employee `whatsapp_mobile`) + HR; RM missing → HR fallback

## Online research vs ATLAS

| Product / source | Practice | ATLAS |
|------------------|----------|-------|
| Sense late clock-in workflow | Wait **grace after shift start**, then notify employee + manager if no IN | `fire_at = start + grace + buffer` |
| Timeero / attendance policy | 5–15 min grace before tardiness | Shift `grace_minutes` marks Late |
| Oracle Time & Labor | Grace from shift; manager notification with scheduled vs reported times | Matter includes shift window + First IN / Last OUT |
| OrangeHRM exception rules | Configurable grace minutes before Late Arrival exception | Grace on shift; WA buffer separate |
| Mekari Talenta Smart Attendance | Notify employee’s manager on late / absent | RM + HR (`recipients=both`) |
| Synktime | WhatsApp late alerts EN/AR | Evolution **PDF attachment** + caption (EN); XLSX blocked by gates |
| Frappe HR | Late Entry Grace on Shift Type; auto attendance | Same grace semantics; WA is ATLAS addition |

**PDF digests (RM team vs HR all):** see `TIME_TRACKING_WA_PDF_ALERT_PROCESS.md` (late.xlsx column layout → PDF only).

## Algorithm

```
Attendance Late (status):
  first_in > shift_start + grace_minutes

WhatsApp first alert (late / no-show):
  fire_at = shift_start + grace_minutes + alert_buffer_minutes
  default alert_buffer_minutes = 15 (company setting, 0–240)

  enqueue when now_local >= fire_at AND shift assigned AND
    (status == Late with late_minutes > 0) OR (no First IN and Absent*)

Still not reported (1h):
  no First IN AND now_local >= fire_at + 60

Escalation (2h):
  no First IN AND now_local >= fire_at + 120 → escalation WhatsApp

Missing OUT:
  status Missing Punch AND now_local >= shift_end + 60

Timezone: company alert settings (default Asia/Bahrain) — wall-clock compare, not false UTC.
Requires effective-dated shift assignment for start-anchored rules.
```

Example: start 07:00, grace 10, buffer 15 → Late from **07:10**; WA at **07:25**.

## Message matter (WhatsApp)

Includes: alert title, employee code + name, date (dd/mm/yyyy), shift code/name/window, policy (grace + buffer), status, late/early minutes, First IN, Last OUT, company, recipient role, follow-up line.

## File arrangement

| Path | Role |
|------|------|
| `domain/time_attendance.py` | Pure timing + `build_tt_whatsapp_matter` |
| `application/time_tracking_service.py` | `evaluate_alerts`, `process_alert_queue`, RM resolve |
| `api/routers/time_tracking.py` | Alert settings CRUD (`alert_buffer_minutes`) |
| `infrastructure/time_tracking_schema.py` | `tt_company_alert_settings.alert_buffer_minutes` |
| `atlas-next/.../time-tracking/page.tsx` | Alerts tab UI |
| `scripts/tt_whatsapp_alert_true_mode_vv.py` | True-mode V&V |
| `docs/TIME_TRACKING_WA_ALERT_PROCESS.md` | This doc |

## Operator steps

1. Assign shifts (multi/edit).  
2. Set employee `reporting_officer_id` + manager `whatsapp_mobile`.  
3. Alerts tab: HR WA + **WA buffer after grace**.  
4. Sync / Recompute → evaluate enqueues → Process WA queue (or Celery beat).
