# ATLAS Time Tracking Guide (SAP operational parity)

Time Tracking covers biometric clock-in/out, daily evaluation, absences, punch
corrections, WhatsApp digests, and the **Workplace** daily process (like SAP Time
Manager’s Workplace). Primary capture is the biometric terminal (SAP Clock-In
Clock-Out style)—not an employee web timesheet.

## Easy daily process (Workplace tab)

Open **Time Tracking → Workplace** and follow the six steps:

1. **Setup** — shifts assigned, calendar holidays, biometric connection healthy.
2. **Sync** — fetch punches from the device SQL (also auto every 15 minutes).
3. **Evaluate** — recompute today’s attendance statuses and evaluation messages.
4. **Exceptions** — open inbox (missing punch, unauthorized absent, late, early out).
5. **Correct** — submit punch corrections; approve to apply (audit kept).
6. **Notify** — Send WhatsApp Late / Absent / On-time digests (only new since last send).

Detail tabs remain: Attendance, Shifts, Biometric, WhatsApp alerts, Calendar, Logs.

## Status rules (SAP-aligned)

| Condition | Status |
|-----------|--------|
| Holiday / shift weekly off | Holiday / Weekly Off |
| Approved absence register **or** paid airfare leave | **On Leave** |
| No punch, before late cutoff (today) | Absent (Pending) |
| No punch, after late cutoff / past day | Absent |
| Clock-in after late rule | Late |
| Within late rule + both punches | Present |
| Worked below half-day minutes | Half Day |
| IN without OUT (or unpaired OUT) | Missing Punch |
| No shift assignment | No Shift |

- **Late rule:** minutes after shift start (company setting; default 15). Late minutes count from shift start.
- **Early-out grace:** minutes before shift end that do not count as early out (SAP end tolerance; default 15).
- WhatsApp digests skip Holiday, Weekly Off, No Shift, and On Leave.

## Absences (SAP 2001 lite)

Workplace → **Mark absence**. Types: annual, sick, unpaid, airfare leave, other.
Approved ranges set attendance to **On Leave** and suppress unauthorized-absent alerts.
Paid airfare leave tickets are included automatically.

## Corrections (manual time events)

Workplace → Corrections: request **add / edit / delete** punch with a reason.
Approve applies the change with punch audit, then recompute. Reject leaves data unchanged.
Admins can still use direct punch edit APIs when needed.

## Exceptions inbox

After Evaluate, open messages appear for: unauthorized absent, missing in/out, late,
early out, unpaired, no shift. Mark **Done** when handled (like SAP TMW message
processing).

## Shifts

Shifts use 24-hour In/Out selects (15-minute steps). Assign with filters: name, department,
emp department, sub section. Route shifts are single-day overlays on regular shifts.

## WhatsApp

Alerts tab: HR, Escalation, **extra fixed numbers**, late rule, early-out grace, WA buffer.
**Send WhatsApp** builds Late / Absent / Normal digests to HR, escalation, extras, and
reporting managers. After the first send, only **new** employees are included (`only_new`).

## Period board

Workplace → **This week** shows a 7-day status matrix (Sunday start) with OT and absent-day
totals—an operational glance like a SAP time-sheet period view (read-only).

## Not in this product (SAP SF payroll depth)

Time Valuation wage types, TOIL / working-time accounts, Dynamic Shift Assignment by first
clock-in, and employee mobile web clock as the primary source are out of scope. ATLAS focuses
on plant biometric attendance, exceptions, and manager/HR WhatsApp control.
