# Time Tracking WA alerts — true-mode V&V

**Verdict:** GREEN

| Check | Result | Detail |
|-------|--------|--------|
| RT-D01_fire_at | PASS | fire_at=2026-09-14T07:25:00 |
| RT-D02_before_buffer_no_wa | PASS | 07:20 < 07:25 |
| RT-D03_after_buffer_late | PASS | Late after fire_at |
| RT-D04_absent_after_fire | PASS | no punch after fire_at |
| RT-D05_escalation_from_fire | PASS | 1h after fire_at |
| RT-D06_matter_fields | PASS | ATLAS Attendance — Late / Not punched | Employee: 0001 — Test Employee | Date: 14/09/2026 | Shift: 001 Labour (07:00–16: |
| RT-L00_api | PASS | {"status":"ok","version":"1.0.0","port":"3389"} |
| RT-L01_login | PASS | HTTP 200 |
| RT-L02_get_settings | PASS | buffer=15 tz=Asia/Bahrain |
| RT-L03_put_buffer | PASS | HTTP 200 {'ok': True, 'alert_buffer_minutes': 15} |
| RT-L04_persist_buffer | PASS | buffer=15 |
| RT-L05_reject_buffer_gt_240 | PASS | HTTP 422 |
| RT-L06_rules_seeded | PASS | types=['escalation_2h', 'late', 'missing_out', 'not_reported_1h'] |
| RT-L07_recompute | PASS | HTTP 200 |
| RT-L08_ui | PASS | HTTP 200 |
