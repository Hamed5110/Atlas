# WhatsApp PDF late alerts — true-mode V&V

**Verdict:** RED

| Check | Result | Detail |
|-------|--------|--------|
| R01_unit_pdf_gates | PASS | Permission denied: 'C:\\HCM Airfare\\.pytest_cache\\v\\cache\\nodeids'     config.cache.set("cache/nodeids", sorted(self.cached_nodeids))  -- Docs: https://docs |
| R02_late_xlsx_columns | PASS | Name,Code,Date,Day,TimeIn,Late,Status,Reporting To,Department,Nationality |
| R03_evaluate_delegates | PASS | evaluate -> pdf digests |
| R04_queue_media | PASS | queue uses media helper |
| R05_test_pdf | PASS | test-send PDF |
| R06_rm_group | PASS | RM grouping present |
| R07_hr_all | PASS | HR all path present |
| R08_resolved_pdf_not_text | PASS | resolved = PDF digests; no per-employee tt_resolved text |
| R09_suppress_legacy_resolved_queue | PASS | queue skips legacy resolved text |
| L01_login | FAIL | HTTP 401 |
