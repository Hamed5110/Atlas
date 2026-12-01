# ATLAS MCP + Full Installer (other machines)

**Full installer (recommended):** [`INSTALL_FULL.md`](./INSTALL_FULL.md) · `Install-ATLAS-Full.ps1`

Connect **Cursor** or **Microsoft AutoGen** to the ATLAS API MCP endpoint, with **data-safe** cleanup of old/unwanted files (quarantine, not wipe).

Research: MCP host/client/server + AutoGen tools ([overview](https://www.youtube.com/watch?v=FMiVxQ7QwRU)) — stdio for local MCP processes; **Streamable HTTP** for remote ATLAS `/mcp`.

## Quick start

```powershell
# Other PC — Cursor only
.\Install-ATLAS-Full.ps1 -Mode Client -AtlasUrl "http://192.168.1.20:3389" -ApiKey "<key>" -SkipCleanup

# ATLAS host — enable MCP + preview junk cleanup (DATA SAFE dry-run)
.\Install-ATLAS-Full.ps1 -Mode Server -AtlasUrl "http://192.168.1.20:3389"

# After reviewing report — quarantine junk into unwanted\
.\Install-ATLAS-Full.ps1 -Mode Server -AtlasUrl "http://192.168.1.20:3389" -ApplyCleanup
```

## Package contents

| File | Purpose |
| --- | --- |
| `Install-ATLAS-Full.ps1` | **Master installer** (MCP + cleanup + verify) |
| `INSTALL_FULL.md` | Full details, algorithm, safety rules |
| `Install-AtlasMcp.ps1` | Cursor mcp.json only |
| `install-atlas-mcp.sh` | Cursor (macOS/Linux) |
| `Enable-ServerMcp.ps1` | Server `.env` MCP flags |
| `Verify-AtlasMcp.ps1` | Probe `/v1/mcp/info` + initialize |
| `Purge-Quarantine.ps1` | Optional hard-delete of **old quarantine only** |
| `examples/autogen_atlas_mcp_agent.py` | AutoGen ↔ ATLAS MCP |
| `requirements-autogen-mcp.txt` | AutoGen deps |

## DATA SAFE cleanup (summary)

- **Never** touches `.env`, `var/`, attachments, MSSQL, `src/`, live UI dist.
- Junk → moved to `C:\Airfare_Allowance\unwanted\` (recoverable).
- Default = dry-run; `-ApplyCleanup` to quarantine; purge needs `-ConfirmPurge`.

See [INSTALL_FULL.md](./INSTALL_FULL.md) for the full classification algorithm.

## AutoGen

```powershell
pip install -r requirements-autogen-mcp.txt
$env:ATLAS_MCP_URL = "http://192.168.1.20:3389/mcp"
$env:ATLAS_MCP_API_KEY = "<key>"
python examples/autogen_atlas_mcp_agent.py --list-tools
```

## Security

- Rotate `AIRFARE_MCP_API_KEY` like an API secret.
- Prefer LAN/VPN; do not expose `/mcp` publicly without TLS.
