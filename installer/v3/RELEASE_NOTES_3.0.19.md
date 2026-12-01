# ATLAS HCM 3.0.19 — MCP patch, WA pack Merged, data-safe cleanup

## Why

Other machines need a **full installer** that upgrades in place (keep data), ships
remote **MCP** tooling, and a **data-safe** algorithm for removing old/unwanted
program junk without touching business data.

## Version & detection algorithm

```
DetectInstallState:
  if previous > this     → blocked (refuse downgrade)
  if same / broken       → repair  (keep DataDir + .env)
  if previous < this     → upgrade (COPY_ONLY DB backup → replace {app})
  if legacy C:\HCM…      → adopt   (reuse DB/settings; do not delete legacy tree)
  else                   → clean
```

Same AppId → run EXE over the previous install. **Do not uninstall first.**

## Upgrade file algorithm (S04)

1. **COPY_ONLY** MSSQL backup (label `pre-3.0.19-<runId>`).
2. **cleanup-orphans** — delete only files under `{app}\runtime|app|bin` that are
   absent from the new `install-manifest.json`. Refuses DataDir / attachments.
3. Overlay new payload (`ignoreversion`).
4. Keep DataDir `config\.env` (ports, JWT, Evolution URL, MCP key).

## Data-safe junk algorithm (companion)

Shipped under `{app}\bin\companion\`:

| Layer | Action |
| --- | --- |
| never_touch | `.env`, `var/**`, attachments, `**/*.bak`, `src/**`, live UI |
| junk | caches, `__pycache__`, `.hotpatch-backup-*`, `.tmp_*`, stale root `web_dist_next` |
| age gate | skip brand-new junk dirs |
| apply | **quarantine** → `unwanted\` (move), not hard-delete |
| purge | optional, quarantine only, ≥90 days, `-ConfirmPurge` |

## Product changes in 3.0.19

- App / installer / UI stamp **3.0.19**.
- WhatsApp pack: per-document ticks + **All documents (merged)** → `Merged-*.pdf`.
- Attachment rows: View / Change / Remove; filename preview.
- Remote MCP Streamable HTTP `/mcp` + AutoGen client example.
- Full ops installer: `Install-ATLAS-Full.ps1` (Client / Server / Full).

## Install / upgrade

1. Build: `installer\v3\build.ps1 -Version 3.0.19`
2. Run `ATLAS-HCM-Setup-3.0.19-x64.exe` on the target machine.
3. After upgrade: `{app}\bin\companion\README-MCP-SANITIZE.txt`
4. Other PC Cursor:  
   `mcp-patch\Install-ATLAS-Full.ps1 -Mode Client -AtlasUrl http://<host>:3389 -ApiKey <key>`

## Ports (unchanged)

| Port | Role |
| --- | --- |
| **3389** | HCM API + UI + `/mcp` |
| **8080** | Evolution WhatsApp HTTP (configurable) |
