# Systematic V&V — Red-Team Report

**Verdict:** GREEN
**Started:** 2026-09-21T08:04:47.818802+00:00
**Finished:** 2026-09-21T08:04:50.611114+00:00

## Frameworks

- Verification vs Validation (IEEE 1012-2024 framing)
- ASVS 5.x API/auth/input (selected Level-1/2 probes)
- WSTG-ATHN / AUTHZ / INPV / APIT style attacks

PASS 34 · FAIL 0 · TOTAL 34

| Phase | Check | Result | Map | Detail |
|-------|-------|--------|-----|--------|
| VERIFICATION | `V-DB-mssql-only` | PASS | IEEE1012:product-integrity | 127.0.0.1/HCM_Airfare_Management?driver=ODBC+Driver+18+for+SQL+Server&Encrypt=yes&TrustSer |
| VERIFICATION | `V-tool-mssql-integrity` | PASS | IEEE1012:testing | rc=0 orphans: orphans={'employees.company': 0, 'tickets.employee': 0, 'loans.employee': 0, 'tt_days.employee': 0} [PASS] |
| VERIFICATION | `V-tool-redteam-structure` | PASS | IEEE1012:testing | rc=0 e: targets=['HCM_Airfare_Management'] [PASS] config_mssql_only: 127.0.0.1/HCM_Airfare_Management?driver=ODBC+Driver |
| VALIDATION | `VAL-ops-health` | PASS | IEEE1012:ops-env | HTTP 200 |
| REDTEAM | `RT-auth-invalid-password` | PASS | WSTG-ATHN / ASVS-auth | HTTP 401 |
| VALIDATION | `VAL-auth-bootstrap` | PASS | WSTG-ATHN | HTTP 200 |
| VALIDATION | `VAL-auth-me` | PASS | ASVS-session | HTTP 200 |
| REDTEAM | `RT-auth-junk-jwt` | PASS | WSTG-SESS / ASVS-session | HTTP 401 |
| VALIDATION | `VAL-tenant-company` | PASS | ops-env | 0001 |
| REDTEAM | `RT-input-bad-erase-confirm` | PASS | WSTG-INPV / ASVS-input | HTTP 422 {"detail":[{"type":"literal_error","loc":["body","confirm"],"msg":"Input should be 'ERASE_ALL_DATA'" |
| REDTEAM | `RT-authz-admin-no-token` | PASS | WSTG-AUTHZ / WSTG-APIT | HTTP 401 |
| VALIDATION | `VAL-admin-backups` | PASS | IEEE1012:intended-use | HTTP 200 |
| VALIDATION | `VAL-reports-tt-week` | PASS | IEEE1012:intended-use | HTTP 200 count=216 |
| VALIDATION | `VAL-commission-meta` | PASS | IEEE1012:intended-use | HTTP 200 |
| VALIDATION | `VAL-commission-list` | PASS | IEEE1012:intended-use | HTTP 200 |
| VALIDATION | `VAL-commission-report-detail` | PASS | IEEE1012:intended-use | HTTP 200 count=9 |
| REDTEAM | `RT-commission-no-token` | PASS | WSTG-AUTHZ / ASVS-auth | HTTP 401 |
| REDTEAM | `RT-commission-invalid-month` | PASS | WSTG-INPV / ASVS-input | HTTP 422 |
| REDTEAM | `RT-commission-negative-amount` | PASS | WSTG-INPV / ASVS-input | HTTP 422 |
| REDTEAM | `RT-commission-ghost-id` | PASS | WSTG-APIT | HTTP 404 |
| REDTEAM | `RT-commission-bulk-delete-injection` | PASS | WSTG-INPV / ASVS-input | HTTP 200 {"deleted":0,"missing":["'; DROP TABLE commission_lines;--"]} |
| VALIDATION | `VAL-commission-vouchers-list` | PASS | IEEE1012:intended-use | HTTP 200 |
| REDTEAM | `RT-commission-voucher-no-token` | PASS | WSTG-AUTHZ / ASVS-auth | HTTP 401 |
| REDTEAM | `RT-commission-voucher-invalid-month` | PASS | WSTG-INPV / ASVS-input | HTTP 422 |
| REDTEAM | `RT-commission-voucher-negative-line` | PASS | WSTG-INPV / ASVS-input | HTTP 422 |
| REDTEAM | `RT-commission-voucher-ghost-id` | PASS | WSTG-APIT | HTTP 404 |
| VALIDATION | `VAL-commission-bi-report` | PASS | IEEE1012:intended-use | HTTP 200 count=7 |
| REDTEAM | `RT-commission-bi-invalid-month` | PASS | WSTG-INPV / ASVS-input | HTTP 422 |
| VALIDATION | `VAL-ui-login` | PASS | IEEE1012:ops-env | HTTP 200 |
| VALIDATION | `VAL-ui-dashboard` | PASS | IEEE1012:ops-env | HTTP 200 |
| VALIDATION | `VAL-ui-reports` | PASS | IEEE1012:ops-env | HTTP 200 |
| VALIDATION | `VAL-ui-backups` | PASS | IEEE1012:ops-env | HTTP 200 |
| REDTEAM | `RT-merge-endpoint-gone` | PASS | WSTG-APIT | HTTP 404 |
| REDTEAM | `RT-merge-ui-gone` | PASS | WSTG-CONF | HTTP 404 |
