# Time Tracking Reports Catalog — process & peer comparison

**Date:** 2026-09-16  
**Runtime:** FastAPI `:3389` · Reports menu · MSSQL `tt_attendance_days`

## Peer comparison (online research)

| Capability | PravahERP | Cloud Time Manager | SaachiHRMS / SmartFace / Heyshift | ATLAS (this release) |
|---|---|---|---|---|
| Daily register | Yes | Yes | Yes | `hcm-attendance` |
| Latecomers | Yes | Yes | Yes | `tt-latecomers` |
| Absenteeism | Yes | Yes | Yes | `tt-absences` |
| Missing punch | — | Exceptions | Yes | `tt-missing-punch` |
| Employee weekly/monthly summary | Yes | Hours + OT | Monthly summary | `tt-employee-summary` |
| Department % | Yes | Filter by dept | Dept summaries | `tt-department-summary` |
| Period presets | Daily/weekly/monthly | Same + bi-weekly | Date range | today → last_month + custom |
| Export PDF/XLSX | Yes | Yes | Yes | Yes |

Sources: [PravahERP attendance reports](https://www.pravaherp.com/payroll/attendance-reports), [Cloud Time Manager reports](https://cloudtimemanager.com/products/reports-analytics/), [SaachiHRMS](https://saachihrms.com/features/attendance-tracking), [SmartFace](https://smartfaceattendance.in/features/reports-analytics), [Heyshift](https://heyshift.io/features/attendance-reports-analytics).

## Algorithms

1. **Period** (`resolve_report_period`): ISO week Mon–Sun; calendar month; custom swaps inverted ranges.
2. **Date-wise** (register / late / absent / missing): join `tt_attendance_days` + `employees` + `tt_shifts`; filter by status/late/missing rules.
3. **Employee summary**: per-employee counters → Present / Late / Absent / Missing / Late Min / Worked Hours / Attendance %.
4. **Department summary**: roll employee summary by department.

## API

`GET /v1/reports/detail/{kind}?company_id=&period=&date_from=&date_to=&department=`  
kinds: `hcm-attendance|tt-latecomers|tt-absences|tt-missing-punch|tt-employee-summary|tt-department-summary`  
Exports: `/v1/reports/export/{kind}.pdf|.xlsx` with the same filters.

## True-mode

`python scripts/tt_reports_catalog_true_mode_vv.py` → `docs/TIME_TRACKING_REPORTS_CATALOG_TRUE_MODE.md`
