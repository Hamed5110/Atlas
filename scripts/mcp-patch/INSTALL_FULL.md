# ATLAS Full Installer — MCP + data-safe cleanup

One entry point for **other machines** and the **ATLAS host**:

```powershell
.\Install-ATLAS-Full.ps1 -Mode Full -AtlasUrl http://<LAN>:3389 -ApiKey '<key>'
```

## Modes

| Mode | What it does |
| --- | --- |
| `Client` | Cursor `mcp.json` + verify (other PCs) |
| `Server` | Enable MCP in `.env` + cleanup classify + verify |
| `Full` | Server + Client + cleanup |

Cleanup is **dry-run by default**. Add `-ApplyCleanup` to quarantine junk.

---

## DATA SAFE — hard rules

| Never touch | Why |
| --- | --- |
| `.env` / secrets | Credentials |
| `var/**` especially attachments | Business documents / PDFs |
| `data/**` | Local datasets |
| `src/**`, `migrations/**`, `sql/**` | Application + schema |
| Live UI `src\airfare_management\interface\web_dist_next` | Production static UI |
| MSSQL `.mdf` / `.ldf` | Database |
| Active `.venv`, `node_modules`, `atlas-next` | Runtime / source |

**Algorithm never hard-deletes live trees.** Junk is **moved** to `C:\Airfare_Allowance\unwanted\` (quarantine). Restore = move back.

---

## Old-file removal algorithm

```
for each workspace root (HCM Airfare, Airfare_Allowance):
  walk directories (top-down)

  SKIP walk into: .git, .venv, node_modules, var, data, evolution-api, unwanted, …

  if name in PROTECTED or path matches NEVER_TOUCH_GLOBS:
      keep forever

  if directory matches junk_dir_names OR junk_dir_prefixes (.hotpatch-backup-, .tmp_):
      if age_days >= min_age_days[junk_dir]:
          mark QUARANTINE
      else:
          mark SKIP_TOO_NEW   # brand-new caches stay

  if file matches junk_file_globs (*.pyc, *.tmp, …) OR junk_name_prefixes (.tmp_):
      age gate → QUARANTINE or SKIP_TOO_NEW

for each stale_duplicates rule:
  if stale_path exists AND keep_if_exists exists AND paths differ:
      mark QUARANTINE   # e.g. root web_dist_next when interface\web_dist_next is live

APPLY (only with --apply / -ApplyCleanup):
  move candidates → unwanted/<role>/<relative path>
  write README_EMERGENCY_RESTORE.txt
  remove empty dirs left behind

PURGE (optional, separate script, explicit):
  only under unwanted/
  only older than N days (default 90)
  requires -Apply -ConfirmPurge
```

### Classification layers

1. **Protected** — never quarantine  
2. **Never-touch globs** — belt-and-suspenders path deny  
3. **Skip dirs** — do not descend (performance + safety)  
4. **Junk dirs / files** — candidate list  
5. **Age gate** — refuse brand-new junk  
6. **Stale duplicates** — wrong-path copies when live path exists  
7. **Quarantine** — recoverable remove from workspace  
8. **Purge** — permanent delete of *old quarantine only* (human confirm)

Config: `C:\HCM Airfare\scripts\local_workspace_sanitize.json`  
Engine: `C:\HCM Airfare\scripts\local_workspace_sanitize.py`

---

## Commands

```powershell
# Preview junk (safe)
cd C:\Airfare_Allowance\scripts\mcp-patch
.\Install-ATLAS-Full.ps1 -Mode Server -AtlasUrl http://192.168.1.20:3389

# Quarantine after reviewing the report under unwanted\installer-logs\
.\Install-ATLAS-Full.ps1 -Mode Server -AtlasUrl http://192.168.1.20:3389 -ApplyCleanup

# Other PC — Cursor MCP only
.\Install-ATLAS-Full.ps1 -Mode Client -AtlasUrl http://192.168.1.20:3389 -ApiKey '<key>' -SkipCleanup

# Manual sanitize
cd "C:\HCM Airfare"
.\.venv\Scripts\python.exe scripts\local_workspace_sanitize.py --dry-run --verbose
.\.venv\Scripts\python.exe scripts\local_workspace_sanitize.py --apply --sanitize-only

# Permanent delete of OLD quarantine only (90+ days)
.\Purge-Quarantine.ps1 -OlderThanDays 90
.\Purge-Quarantine.ps1 -OlderThanDays 90 -Apply -ConfirmPurge
```

## AutoGen (same MCP)

See `README.md` and `examples/autogen_atlas_mcp_agent.py` — Streamable HTTP to `/mcp`.

## Logs & recovery

| Item | Location |
| --- | --- |
| Installer log | `unwanted\installer-logs\Install-ATLAS-Full-*.log` |
| Sanitize JSON | `unwanted\installer-logs\sanitize-report-*.json` |
| Quarantine | `unwanted\<role>\<original relative path>` |
| Restore | Move file/folder back to original path under HCM / Airfare_Allowance |

## Security

- Do not commit real `AIRFARE_MCP_API_KEY`.
- Prefer LAN/VPN; do not expose `/mcp` publicly without TLS.
- Uninstall/cleanup **never** drops the database (same policy as installer v3).
