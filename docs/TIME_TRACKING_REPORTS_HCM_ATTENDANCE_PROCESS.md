# Reports → HCM Attendance + PDF no-overlap

## Bug fix (2026-09-14): “Could not load report”

**Cause:** Running API on `:3389` was a protected old process (PID Access Denied). It rejected `GET /v1/reports/detail/hcm-attendance` with **422** (`ReportName` literal without `hcm-attendance`). UI showed a generic empty state.

**Fix:** Reports → HCM Attendance now loads via live **Time Tracking** MSSQL APIs that already work on `:3389`:
- Grid: `GET /v1/time-tracking/days`
- PDF/Excel: `GET /v1/time-tracking/report.pdf` / `.xlsx`
- Error subtitle shows the real API message

Hard-refresh **Reports**. After an elevated recycle of `:3389`, `/reports/export/hcm-attendance.*` also works.

## What shipped

1. **Reports catalog tile:** `HCM Attendance` (`hcm-attendance`)
2. **Date From/To filters** on the report detail panel
3. **PDF overlap fix:** ReportLab `Paragraph` cells + proportional column widths (Name / Reporting To / Department wider); font **9pt** with wrap so larger text does not bleed into the next column
4. **Single MSSQL DB** via `tt_attendance_days` + `employees` + `tt_shifts`

## Research

- ReportLab plain strings in `Table` do **not** wrap → long names overlap neighbors ([SO 2121909](https://stackoverflow.com/questions/2121909/word-wrap-on-report-lab-pdf-table), ReportLab ch7).
- Fix: wrap every cell in `Paragraph(..., splitLongWords=1)` and set `colWidths` summing to frame width.

## Ops note

If `:3389` is held by a protected Python PID (Access Denied on taskkill), recycle from an elevated PowerShell:

```powershell
taskkill /F /T /PID <pid>
powershell -ExecutionPolicy Bypass -File "C:\HCM Airfare\restart-service.ps1"
```

Or verify on a fresh port with `scripts/_vv_hcm_reports_3390.py`.

## V&V

Fresh uvicorn true-mode (**GREEN**): detail 216 rows, PDF `%PDF` 47KB, XLSX 18KB.

Evidence: `TIME_TRACKING_REPORTS_HCM_ATTENDANCE_TRUE_MODE.md`

```text
python scripts/tt_reports_hcm_attendance_true_mode_vv.py
# or probe on free port:
python C:\Airfare_Allowance\scripts\_vv_hcm_reports_3390.py
```

**Note:** If `:3389` is held by a protected Python PID (Access Denied on `taskkill`), recycle from an **elevated** PowerShell, then run restart-service.ps1.