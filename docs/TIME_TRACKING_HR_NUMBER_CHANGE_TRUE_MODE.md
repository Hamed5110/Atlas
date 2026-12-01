# HR WhatsApp number change — true-mode V&V

**Verdict:** GREEN

| Check | Result | Detail |
|-------|--------|--------|
| A01_login | PASS | HTTP 200 |
| A02_company | PASS | 11111111-1111-1111-1111-111111111111 |
| A03_seed_stale_hr | PASS | HTTP 200 body={"ok":true,"alert_buffer_minutes":15,"hr_whatsapp":"97334130996","escalation_whatsapp":"","recipient_sync":{"queue_updat |
| A04_db_is_stale | PASS | db_hr=97334130996 |
| A05_test_send_http | PASS | HTTP 200 ok=True settings_saved=True results=[{'to': '97339999635', 'role': 'hr', 'ok': True, 'fallback_used': False, 'rows': 40, 'file_name': 'test_late_2026-0 |
| A06_sent_to_form_hr | PASS | expected=97339999635 got=97339999635 (must NOT be stale 97334130996) |
| A07_settings_saved_flag | PASS | settings_saved=True hr_whatsapp=97339999635 |
| A08_response_hr_matches | PASS | hr_whatsapp=97339999635 |
| A09_db_updated | PASS | db_hr=97339999635 |
| A10_reseed_stale | PASS | HTTP 200 |
| A11_query_override_send | PASS | HTTP 200 to=97339999635 ok=True |
| A12_ui_deployed | PASS | chunks_with_save_then_send=1 |
| A13_restore_target_hr | PASS | 97339999635 |
