# HCM Attendance Date-Wise Report — true-mode V&V

**Verdict:** GREEN

| Check | Result | Detail |
|-------|--------|--------|
| R01_unit | PASS | ......                                                                   [100%] 6 passed in 0.73s  |
| R02_no_emp_dept | PASS | Name,Code,Date,Day,Shift,TimeIn,TimeOut,Late,Status,Reporting To,Department,Nationality |
| R03_self_repair | PASS | contract_ok |
| R04_ai_learn | PASS | knowledge=atlas-hcm-local-brain-v11 touched=0 |
| L01_login | PASS | HTTP 200 |
| B01_mssql_days | PASS | HTTP 200 count=50 sample_keys=['id', 'employee_id', 'employee_code', 'employee_name', 'department', 'nationality', 'reporting_to', 'work_date', 'day', 'shift_co |
| B02_no_emp_dept_payload | PASS | has reporting_to=True nationality=True |
| B02b_time_fields | PASS | time_in='' late_clock='00:00' |
| B03_report_pdf | PASS | HTTP 200 bytes=2357 cd=attachment; filename="hcm-attendance.pdf" |
| B04_pdf_filename | PASS | attachment; filename="hcm-attendance.pdf" |
| B05_report_xlsx | PASS | HTTP 200 bytes=19931 |
| F01_ui_shell | PASS | HTTP 200 |
| F02_ui_hcm_copy | PASS | deployed UI mentions HCM attendance / Reporting To |
| F03_ui_no_emp_dept_label | PASS | Emp Department absent from JS bundles |
