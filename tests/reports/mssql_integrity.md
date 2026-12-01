# MSSQL Integrity

**Verdict:** GREEN

| Check | Result | Detail |
|-------|--------|--------|
| `mssql_only` | PASS | 127.0.0.1/HCM_Airfare_Management?driver=ODBC+Driver+18+for+SQL+Server&Encrypt=yes&TrustSer |
| `dialect` | PASS | mssql |
| `tables` | PASS | count=65 |
| `db_name` | PASS | HCM_Airfare_Management |
| `fk_count` | PASS | fk=54 |
| `orphans` | PASS | orphans={'employees.company': 0, 'tickets.employee': 0, 'loans.employee': 0, 'tt_days.employee': 0} |
| `fk_index_coverage` | PASS | missing=0 |
