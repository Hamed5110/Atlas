# Send test WhatsApp — true-mode V&V

**Verdict:** GREEN

| Check | Result | Detail |
|-------|--------|--------|
| D01_matter | PASS | ATLAS Attendance — Late / Not punched | Employee: 0001 — Sample | Date: 14/09/2026 | Shift: 001 Labour (07:00–16:00) | Policy: grace 10 min  |
| L01_login | PASS | HTTP 200 |
| L02_hr_configured | PASS | hr=973341… |
| L03_test_send | PASS | HTTP 200 results=[{'to': '97334130996', 'role': 'hr', 'ok': True, 'fallback_used': False}] preview=ATLAS TEST WhatsApp — attendance sample ( |
| L04_test_in_log | PASS | types_sample=['test_112244_hr'] |
| L05_ui | PASS | HTTP 200 |
