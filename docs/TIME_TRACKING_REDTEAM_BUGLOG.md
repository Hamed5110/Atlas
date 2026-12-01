# Time Tracking — Red Team Bug Log

| ID | Severity | Steps | Root cause | Fix | Retest |
|----|----------|-------|------------|-----|--------|
| BUG-01 | High | Process WA queue with Evolution disabled | Marked items `sent` without sending | Skip + `evolution_disabled`; only mark sent after Evolution send | Pass (unit + code review) |
| BUG-02 | High | Production path referenced Meta Cloud | Wrong channel for this deployment | Removed Meta client; lock `wa_provider=evolution` | Pass |
| BUG-03 | Medium | No Test Connection on biometric settings | Missing API/UI | Added probe endpoint + button | Pass (mocked + live wrong-IP) |
| BUG-04 | Medium | No Sync/Alert log screens | Missing list endpoints/UI | Added `/sync-runs`, `/alert-logs`, Logs tab | Pass (API present) |
| BUG-05 | Medium | Session drop left TT alerts failing silently | No heal loop | Evolution heal + failure KB | Pass when Evolution disabled → not ready; open state path unit-covered |
| BUG-06 | Low | `test_biometric_connection` name broke pytest collection | `test_` prefix in application module | Renamed to `probe_biometric_connection` | Pass (40/40) |
| BUG-07 | Low | Upsert skip test flaky on naive vs aware datetime | Hash mismatch | Tests use UTC-aware event times | Pass |
| BUG-08 | Medium | Manager missing WhatsApp | No fallback visibility | RM → HR fallback + `fallback_used` on alert log | Covered in service; Logs UI shows Fallback column |
| BUG-09 | Low | Health strip field names mismatched UI | `alerts_today` vs `alerts_sent_today` | Aligned UI to API | Pass |
| BUG-10 | Info | Live lab host `192.168.10.15` from agent | Agent not on biometric VLAN (ODBC timeout 08001) | Re-test Test Connection on VLAN admin PC; RT21 mocks success | Wrong IP graceful + no password leak: Pass |

No Critical ship-blockers remain for offline/unit scope. Live Sync Now + WhatsApp delivery require lab network + Evolution instance open.
