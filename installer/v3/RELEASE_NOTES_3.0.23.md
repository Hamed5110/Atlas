# ATLAS HCM 3.0.23 — verified full rebuild

Clean rebuild of every fix from 3.0.20–3.0.22 so the Setup EXE cannot ship
a stale payload (frontend rebuilt in-pipeline; post-stage fingerprint gate).

## Included

1. **S06 E304** — migrations URL-only; MCP soft-disable; write-config MCP key
2. **MCP runtime** — `mcp` + deps in hashed lock / embedded site-packages
3. **Evolution port** — preserve `AIRFARE_EVOLUTION_BASE_URL` unless `port_changed`;
   PrefillWaPort from `.env` / Evolution `SERVER_PORT`
4. **Allocation Edit** — pin issued Settlement / Entitlement; legacy `LOAN` → loan KPIs

## Fingerprint gate (must all pass after staging)

- `config_writer.py` contains `port_changed`
- `migrations/env.py` contains `_migration_database_url`
- `config.py` soft-disables MCP without key
- `web_dist_next` BUILD_STAMP = 3.0.23 and JS contains `Issued settlement pot`
- `site-packages/mcp` present
- Inno sources `Pages.iss` / `Steps.iss` contain `PrefillWaPort` / `port_changed`
