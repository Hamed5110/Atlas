# Time Tracking Reports Catalog — true-mode V&V

**Verdict:** GREEN

Peers compared: PravahERP, Cloud Time Manager, SaachiHRMS, SmartFace, Heyshift.

| Check | Result | Detail |
|-------|--------|--------|
| U01_period_algo | PASS | 2026-09-14 -> 2026-09-16 |
| L01_login | PASS | HTTP 200 |
| R_hcm-attendance | PASS | HTTP 200 cols=12 count=648 |
| R_tt-latecomers | PASS | HTTP 200 cols=12 count=2 |
| R_tt-absences | PASS | HTTP 200 cols=12 count=180 |
| R_tt-missing-punch | PASS | HTTP 200 cols=12 count=175 |
| R_tt-employee-summary | PASS | HTTP 200 cols=11 count=216 |
| R_tt-department-summary | PASS | HTTP 200 cols=8 count=9 |
| P_today | PASS | HTTP 200 filters={'year': None, 'as_of_date': None, 'company_id': '11111111-1111-1111-1111-111111111111', 'department': None, 'date_from': None, 'date_to': None |
| P_this_week | PASS | HTTP 200 filters={'year': None, 'as_of_date': None, 'company_id': '11111111-1111-1111-1111-111111111111', 'department': None, 'date_from': None, 'date_to': None |
| P_this_month | PASS | HTTP 200 filters={'year': None, 'as_of_date': None, 'company_id': '11111111-1111-1111-1111-111111111111', 'department': None, 'date_from': None, 'date_to': None |
| P_last_week | PASS | HTTP 200 filters={'year': None, 'as_of_date': None, 'company_id': '11111111-1111-1111-1111-111111111111', 'department': None, 'date_from': None, 'date_to': None |
| P_last_month | PASS | HTTP 200 filters={'year': None, 'as_of_date': None, 'company_id': '11111111-1111-1111-1111-111111111111', 'department': None, 'date_from': None, 'date_to': None |
| X01_xlsx | PASS | HTTP 200 bytes=5432 |
| X02_pdf | PASS | HTTP 200 bytes=2996 |
| U02_reports_ui | PASS | HTTP 200 |
| U03_ui_period | PASS | period_hits=1 |
| U04_ui_latecomers | PASS | latecomers_hits=1 |
