# ATLAS remote MCP for Cursor + AutoGen (other machines)

Connect Cursor or a Microsoft **AutoGen** agent on a laptop/desktop to the running ATLAS API for **live support**, **operator tips**, and **diagnostics**.

Portable install: [`scripts/mcp-patch/`](../scripts/mcp-patch/README.md).

## Research summary

| Piece | Choice |
| --- | --- |
| Protocol | [Model Context Protocol](https://cursor.com/docs/mcp) |
| Architecture | Host (Cursor/AutoGen) → Client → Server (ATLAS `/mcp`) — [overview](https://www.youtube.com/watch?v=FMiVxQ7QwRU) |
| Transport | **Streamable HTTP** for remote (stdio/`uvx` is for local MCP processes only) |
| Auth | `Authorization: Bearer <AIRFARE_MCP_API_KEY>` |
| Endpoint | `http://<atlas-host>:3389/mcp` |
| AutoGen | `StreamableHttpServerParams` + `mcp_server_tools` → `AssistantAgent(tools=…)` |

## Server (ATLAS host)

```powershell
# Set LAN URL so other machines get the right tip from /v1/mcp/info
.\scripts\mcp-patch\Enable-ServerMcp.ps1 -PublicBaseUrl "http://192.168.1.20:3389"
# Restart API, then:
Invoke-RestMethod http://127.0.0.1:3389/v1/mcp/info
```

`.env` keys:

```env
AIRFARE_MCP_ENABLED=true
AIRFARE_MCP_API_KEY=generate-a-long-random-secret
AIRFARE_MCP_PUBLIC_BASE_URL=http://192.168.1.20:3389
```

## Cursor (other machine) — install patch

Copy `scripts/mcp-patch/` to the client PC (USB/share), then:

```powershell
.\Install-AtlasMcp.ps1 -AtlasUrl "http://192.168.1.20:3389" -ApiKey "<same secret>"
.\Verify-AtlasMcp.ps1 -AtlasUrl "http://192.168.1.20:3389" -ApiKey "<same secret>"
```

macOS/Linux: `./install-atlas-mcp.sh "http://192.168.1.20:3389" "<key>"`

Restart Cursor → Settings → MCP → enable **atlas-hcm**.

Equivalent `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "atlas-hcm": {
      "url": "http://192.168.1.20:3389/mcp",
      "headers": {
        "Authorization": "Bearer ${env:ATLAS_MCP_API_KEY}"
      }
    }
  }
}
```

## AutoGen integration (same API MCP)

```powershell
cd scripts/mcp-patch
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-autogen-mcp.txt
$env:ATLAS_MCP_URL = "http://192.168.1.20:3389/mcp"
$env:ATLAS_MCP_API_KEY = "<key>"
python examples/autogen_atlas_mcp_agent.py --list-tools
python examples/autogen_atlas_mcp_agent.py "Check ATLAS health and WhatsApp status"
```

Core wiring (video pattern adapted for **remote HTTP** instead of `uvx` stdio):

```python
from autogen_ext.tools.mcp import StreamableHttpServerParams, mcp_server_tools

params = StreamableHttpServerParams(
    url="http://HOST:3389/mcp",
    headers={"Authorization": "Bearer <AIRFARE_MCP_API_KEY>"},
)
tools = await mcp_server_tools(params)
# → pass tools into AssistantAgent(...)
```

## Tools (live support)

| Tool | Purpose |
| --- | --- |
| `atlas_health` | API / Evolution keepalive / LLM snapshot |
| `atlas_tips` | Curated + help-library tips by topic |
| `atlas_live_support` | In-app support agent (read-only) |
| `atlas_diagnose` | Support diagnostics findings |
| `atlas_whatsapp_status` | Evolution reachability + keepalive |
| `atlas_saa_baseline` | Smart AI Agent baseline proposals |

## Example asks

- “Use atlas_tips for whatsapp”
- “atlas_live_support: how do I issue an airfare ticket with WhatsApp?”
- “atlas_diagnose and summarize critical findings”
- “Is Evolution online? atlas_whatsapp_status”

## Security

- MCP key is **not** the login password; rotate it like an API secret.
- Prefer VPN/LAN; do not expose `/mcp` to the public internet without TLS + firewall.
- Production refuses empty `AIRFARE_MCP_API_KEY` when MCP is enabled.
- Tools are read-oriented; `atlas_live_support` does **not** apply repairs.
