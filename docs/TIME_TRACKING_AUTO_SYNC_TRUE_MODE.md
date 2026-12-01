# Auto sync + WA — true-mode V&V

**Verdict:** GREEN

| Check | Result | Detail |
|-------|--------|--------|
| L00_api | PASS | {"status":"ok","version":"1.0.0","port":"3389"} |
| L01_login | PASS | HTTP 200 |
| L02_scheduler_running | PASS | enabled=True running=True mode=in_process sync=300s alert=60s |
| L03_health_hint | PASS | hint=In-process auto: sync every 300s · WA every 60s last_sched=None |
| L04_tick | PASS | HTTP 200 sync_ok=True alerts=True |
| L05_schedule_trigger_logged | PASS | new_schedule_rows=1 sample={'id': '3974dbde-b164-4571-8936-c37c1c5c0baa', 'started_at': '2026-09-14T11:03:31.446774+00:00', 'finished_at': ' |
| L06_process_wa_button_api | PASS | HTTP 200 {'sent': 0, 'failed': 0, 'skipped': 0, 'pending': 0, 'heal': {'ready': True, 'instance': 'atlas-smoke-test'}} |
| L07_ui | PASS | HTTP 200 |
