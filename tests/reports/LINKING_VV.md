# Linking V&V

**Verdict:** GREEN

| Check | Result | Detail |
|-------|--------|--------|
| `slash-redirect-dashboard` | PASS | HTTP 307 loc=/dashboard/ |
| `slash-target-dashboard` | PASS | /dashboard/ |
| `slash-redirect-employees` | PASS | HTTP 307 loc=/employees/ |
| `slash-target-employees` | PASS | /employees/ |
| `slash-redirect-reports` | PASS | HTTP 307 loc=/reports/ |
| `slash-target-reports` | PASS | /reports/ |
| `slash-redirect-finance` | PASS | HTTP 307 loc=/finance/ |
| `slash-target-finance` | PASS | /finance/ |
| `auth` | PASS | HTTP 200 |
| `api-ledger` | PASS | HTTP 200 |
| `api-ledger-report` | PASS | HTTP 200 |
| `api-accounts` | PASS | HTTP 200 |
| `api-accounts` | PASS | HTTP 200 |
| `ui-login` | PASS | HTTP 200 |
| `ui-dashboard` | PASS | HTTP 200 |
| `ui-finance` | PASS | HTTP 200 |
| `ui-reports` | PASS | HTTP 200 |
| `ui-merge-files-gone` | PASS | HTTP 404 |
| `api-merge-dedupe-gone` | PASS | HTTP 404 |
