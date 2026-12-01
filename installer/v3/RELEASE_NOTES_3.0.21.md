# ATLAS HCM 3.0.21 — Ship MCP runtime packages

## Problem

3.0.20 set `AIRFARE_MCP_*` correctly, but `/mcp` stayed **mounted:false** because
`mcp==2.3.0` (and deps: `mcp-types`, `httpx2`, `sse-starlette`, …) were in
`requirements-runtime.txt` but **missing from the hashed lock**, so the installer
never copied them into the embedded Python.

## Fix

- Regenerated `requirements-runtime.lock` via `uv pip compile … --generate-hashes`
  so `mcp` and transitive wheels are installed at build time.
- Live repair on 192.168.15.10: installed MCP wheels into runtime + set
  `AIRFARE_MCP_PUBLIC_BASE_URL=http://192.168.15.10:8443` + restarted API.

## Verify

```text
GET  /health              → 3.0.21 / ok
GET  /v1/mcp/info         → enabled=true, mounted=true, url=http://192.168.15.10:8443/mcp
POST /mcp  initialize     → 200 ATserverInfo ATLAS HCM
POST /mcp  tools/call atlas_health → api alive
```
