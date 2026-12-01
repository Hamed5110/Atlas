# ATLAS HCM 3.0.20 — Fix S06 E304 (MCP key / migrations)

## Root cause (other-machine upgrade from 3.0.18 → 3.0.19)

Setup failed at **S06 / E304** after a successful COPY_ONLY backup:

`AIRFARE_MCP_API_KEY must be set when MCP is enabled in production`

`write-config` rewrote `.env` without an MCP key while `Settings.mcp_enabled` defaults to `true`. Alembic `env.py` called `get_settings()`, so provision crashed before migrations could run.

Research alignment: Alembic docs + FastAPI deployment guides — migration `env.py` should take the DB URL from the environment, not load the full production Settings model.

## Fixes in 3.0.20

1. **write-config** always emits `AIRFARE_MCP_API_KEY` (preserved on upgrade), `AIRFARE_MCP_ENABLED`, and `AIRFARE_MCP_PUBLIC_BASE_URL`.
2. **migrations/env.py** reads `AIRFARE_DATABASE_URL` only; Settings is a last-resort fallback.
3. **Settings** soft-disables MCP when enabled without a key (no hard ValidationError).
4. **`.env` ACL**: grant `NT SERVICE\AtlasHcmApi:(M)` after write (WinError 5 / service read).

## Install on the other machine

1. Run `ATLAS-HCM-Setup-3.0.20-x64.exe` (Repair / Upgrade — data folder kept).
2. Confirm S06 completes; API answers on the configured port.
3. MCP key is in `D:\ATLAS-HCM-Data\config\.env` as `AIRFARE_MCP_API_KEY`.

## Build

```powershell
cd C:\Airfare_Allowance\installer\v3
.\build.ps1 -Version 3.0.20 -SkipFrontend
```
