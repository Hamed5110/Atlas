# Red-team structure

**Verdict:** GREEN

| Check | Result | Detail |
|-------|--------|--------|
| `layout_files` | PASS | ok |
| `merge_dedupe_removed` | PASS | ok |
| `no_persistent_sqlite_second_db` | PASS | ok |
| `one_mssql_db_name` | PASS | targets=['HCM_Airfare_Management'] |
| `config_mssql_only` | PASS | 127.0.0.1/HCM_Airfare_Management?driver=ODBC+Driver+18+for+SQL+Server&Encrypt=ye |
