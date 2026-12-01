# HCM Attendance Date-Wise Report — process & file arrangement

**Date:** 2026-09-14  
**Database:** single MSSQL `HCM_Airfare_Management`  
**UI:** Time Tracking → Attendance → PDF / Excel  
**WA digests:** PDF only (no Emp Department)

## Research → design

| Source | Takeaway | ATLAS choice |
|--------|----------|--------------|
| Operator `late.xlsx` (Attendance_DateWise_Report) | Name, Code, Date, Day, TimeIn, Late, Reporting To, Department, Nationality | Keep; **drop Emp Department** (duplicate of Department) |
| PravahERP / ChecadorCumbres / Clockify | IN/OUT, late, status, department | Full register adds Shift, TimeOut, Status |
| Odoo / OCA `hr_attendance_report` | Date-wise IN/OUT/hours from one DB | MSSQL joins only — no second database |
| Evolution sendMedia | PDF document + caption | WA digests use late subset; XLSX blocked by gates |

## Column contracts

**Full HCM report (UI PDF/Excel):**  
`Name, Code, Date, Day, Shift, TimeIn, TimeOut, Late, Status, Reporting To, Department, Nationality`

**WA late digest PDF:**  
`Name, Code, Date, Day, TimeIn, Late, Status, Reporting To, Department, Nationality`

Forbidden: `Emp Department`.

## Algorithm

```
1. Query MSSQL:
     tt_attendance_days
     JOIN employees ON employee_id
     LEFT JOIN tt_shifts ON shift_id
2. Reporting To = employees.reporting_officer_id → manager.full_name
3. Late display = minutes → HH:MM
4. Sort Department → Code → Date
5. PDF letterhead for distribution / WhatsApp
6. XLSX for analysis download only (never WA)
7. Self-repair: repair_attendance_report_contract()
   → learn_failure(kb=attendance_report_columns)
   → product knowledge product:tt_hcm_attendance_report
```

## File map

| Path | Role |
|------|------|
| `application/tt_attendance_report.py` | Canonical columns + PDF builders + self-repair probe |
| `application/tt_alert_pdf.py` | Re-exports for WA digests |
| `api/routers/time_tracking.py` | `GET .../days`, `report.pdf`, `report.xlsx` |
| `application/time_tracking_ops.py` | `heal_attendance_report_contract` + KB seed |
| `ai_agent/product_knowledge.py` | `tt_hcm_attendance_report` (v11) |
| `atlas-next/.../time-tracking/page.tsx` | Grid + PDF/Excel download |

## True-mode V&V

```text
python scripts/tt_hcm_attendance_report_true_mode_vv.py
python scripts/tt_wa_pdf_alert_true_mode_vv.py
```

Expect GREEN: unit contract, MSSQL days, PDF bytes, FE download path, product knowledge learned.

## Audit fixes (2026-09-14)

| Bug | Fix |
|-----|-----|
| PDF/Excel ignored UI department/status filters | Query params wired FE → BE |
| N+1 manager lookups on `list_days` | Batch `employees.code IN (...)` |
| PDF TimeIn used ISO `[-8:]` (seconds) | Dedicated `time_in`/`time_out` HH:MM |
| Evolution `fileName` vs `filename` casing | Send both (issue #2459) |
| Wide landscape tables clipped | Equal `colWidths` + font 7 for ≥10 cols |
| Emp Department | Forbidden in column contracts + self-repair |
