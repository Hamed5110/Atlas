# Time Tracking — Red Team Change Log

Date: 2026-09-13

| ID | Change | Why |
|----|--------|-----|
| CL-01 | Added `POST /v1/time-tracking/connection/test` + UI **Test Connection** | Prompt §5 — frontend-configurable MSSQL must validate without restart |
| CL-02 | Renamed probe helper to `probe_biometric_connection` | Pytest collected `test_*` as a fixture/test |
| CL-03 | Added Sync Log + Alert Log APIs and UI **Logs** tab | Prompt §1 screens |
| CL-04 | Evolution-only self-heal (`heal_evolution_before_send`) + KB at `data/tt_evolution_failure_kb.json` | Prompt §4 learn-from-failures |
| CL-05 | Queue processor calls heal before send; skips when Evolution down (no false sent) | Duplicate/false-success bug |
| CL-06 | `POST /v1/time-tracking/whatsapp/heal` + UI Heal Evolution | Operator recovery without IT |
| CL-07 | Password redaction in connection probe errors | Security — never echo SQL password |
| CL-08 | Red team suite `tests/unit/test_time_tracking_redteam.py` (32 cases) + existing attendance (8) | Prompt §2/§8 ≥30 cases |
| CL-09 | Docs: UAT, locked decisions (Evolution only), this change/bug/acceptance set | Deliverables |

Sources consulted (2026): Playwright vs Selenium decision frameworks; k6 for API load; Evolution connectionState/connect + QR ~60s TTL docs.
