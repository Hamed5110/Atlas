# Full Application MSSQL True-Mode V&V

**Verdict:** GREEN
**Checks:** 60 · PASS 60 · FAIL 0

| Check | Result | Detail |
|-------|--------|--------|
| `DB01_mssql_only` | PASS | mssql+pyodbc://sa:***@127.0.0.1/HCM_Airfare_Management?driver=ODBC+Driver+18+for+SQ |
| `DB02_dialect` | PASS | mssql |
| `DB03_tables` | PASS | count=52 |
| `DB04_db_name` | PASS | HCM_Airfare_Management |
| `DB05_fk_count` | PASS | fk=48 |
| `DB06_orphans` | PASS | orphans={'employees.company': 0, 'tickets.employee': 0, 'loans.employee': 0, 'tt_days.employee': 0} |
| `DB07_fk_index_coverage` | PASS | fks_without_supporting_index_col=0 |
| `P01_this_week` | PASS | 2026-09-14->2026-09-16 |
| `P02_last_month` | PASS | 2026-08-01->2026-08-31 |
| `API00_live` | PASS | HTTP 200 |
| `AUTH01_invalid` | PASS | HTTP 401 |
| `AUTH02_valid` | PASS | HTTP 200 |
| `AUTH03_me` | PASS | HTTP 200 |
| `AUTH04_bad_token` | PASS | HTTP 401 |
| `API01_companies` | PASS | HTTP 200 |
| `API02_company_id` | PASS | 0001 |
| `SCR_dashboard` | PASS | HTTP 200 /v1/dashboard |
| `SCR_employees` | PASS | HTTP 200 /v1/employees?limit=20 |
| `SCR_opening_balances` | PASS | HTTP 200 /v1/opening-balances |
| `SCR_loans` | PASS | HTTP 200 /v1/loans |
| `SCR_ess` | PASS | HTTP 200 /v1/ess/requests |
| `SCR_rates` | PASS | HTTP 200 /v1/entitlement-rates |
| `SCR_tickets` | PASS | HTTP 200 /v1/tickets |
| `SCR_lookups` | PASS | HTTP 200 /v1/lookup-types |
| `SCR_users` | PASS | HTTP 200 /v1/users |
| `SCR_audit` | PASS | HTTP 200 /v1/audit |
| `SCR_settings` | PASS | HTTP 200 /v1/settings |
| `SCR_preferences` | PASS | HTTP 200 /v1/preferences/effective |
| `SCR_documents` | PASS | HTTP 200 /v1/documents |
| `SCR_report_templates` | PASS | HTTP 200 /v1/report-templates |
| `SCR_backups` | PASS | HTTP 200 /v1/admin/backups |
| `SCR_tt_health` | PASS | HTTP 200 /v1/time-tracking/health?company_id=0001 |
| `SCR_tt_days` | PASS | HTTP 200 /v1/time-tracking/days?company_id=0001&date_from=2026-09-19&date_to=2026-09-19&limit=50 |
| `SCR_tt_shifts` | PASS | HTTP 200 /v1/time-tracking/shifts?company_id=0001 |
| `SCR_tt_alert_settings` | PASS | HTTP 200 /v1/time-tracking/alert-settings?company_id=0001 |
| `RPT_hcm-attendance` | PASS | HTTP 200 count=1296 |
| `RPT_tt-latecomers` | PASS | HTTP 200 count=4 |
| `RPT_tt-absences` | PASS | HTTP 200 count=446 |
| `RPT_tt-missing-punch` | PASS | HTTP 200 count=201 |
| `RPT_tt-employee-summary` | PASS | HTTP 200 count=216 |
| `RPT_tt-department-summary` | PASS | HTTP 200 count=9 |
| `PER_today` | PASS | HTTP 200 count=216 |
| `PER_this_week` | PASS | HTTP 200 count=216 |
| `PER_this_month` | PASS | HTTP 200 count=216 |
| `PER_last_week` | PASS | HTTP 200 count=216 |
| `PER_last_month` | PASS | HTTP 200 count=0 |
| `EXP_xlsx` | PASS | HTTP 200 bytes=5552 |
| `EXP_pdf` | PASS | HTTP 200 bytes=52239 |
| `ISO_company` | PASS | only_1_company_skip_cross_check |
| `ADM_backups` | PASS | HTTP 200 |
| `MRG_gone` | PASS | HTTP 404 |
| `MRG_ui_gone` | PASS | HTTP 404 |
| `UI_login` | PASS | HTTP 200 |
| `UI_dashboard` | PASS | HTTP 200 |
| `UI_employees` | PASS | HTTP 200 |
| `UI_time-tracking` | PASS | HTTP 200 |
| `UI_reports` | PASS | HTTP 200 |
| `UI_settings` | PASS | HTTP 200 |
| `UI_backups` | PASS | HTTP 200 |
| `ERR_bad_erase_confirm` | PASS | HTTP 422 body={"detail":[{"type":"literal_error","loc":["body","confirm"],"msg":"Input should be 'ERASE_ALL_DATA'","input":"NOPE","ctx |
