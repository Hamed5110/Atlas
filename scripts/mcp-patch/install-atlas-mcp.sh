#!/usr/bin/env bash
# Install ATLAS remote MCP into Cursor (~/.cursor/mcp.json) on macOS/Linux.
# Usage: ./install-atlas-mcp.sh "http://192.168.1.20:3389" "<AIRFARE_MCP_API_KEY>"
set -euo pipefail

ATLAS_URL="${1:-}"
API_KEY="${2:-${ATLAS_MCP_API_KEY:-}}"

if [[ -z "$ATLAS_URL" || -z "$API_KEY" ]]; then
  echo "Usage: $0 <AtlasBaseUrl> <ApiKey>" >&2
  exit 1
fi

BASE="${ATLAS_URL%/}"
BASE="${BASE%/mcp}"
MCP_URL="${BASE}/mcp"

export ATLAS_MCP_INSTALL_PATH="${HOME}/.cursor/mcp.json"
export ATLAS_MCP_INSTALL_URL="$MCP_URL"
export ATLAS_MCP_INSTALL_KEY="$API_KEY"

mkdir -p "${HOME}/.cursor"

python3 <<'PY'
import json, os, pathlib
path = pathlib.Path(os.environ["ATLAS_MCP_INSTALL_PATH"])
mcp_url = os.environ["ATLAS_MCP_INSTALL_URL"]
api_key = os.environ["ATLAS_MCP_INSTALL_KEY"]
doc = {"mcpServers": {}}
if path.exists() and path.read_text(encoding="utf-8").strip():
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc.setdefault("mcpServers", {})
    except Exception:
        bak = path.with_name(path.name + ".bak")
        path.replace(bak)
        doc = {"mcpServers": {}}
doc["mcpServers"]["atlas-hcm"] = {
    "url": mcp_url,
    "headers": {"Authorization": f"Bearer {api_key}"},
}
path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
print(f"Wrote {path}")
PY

ENV_FILE="${HOME}/.cursor/atlas-mcp.env"
{
  printf 'export ATLAS_MCP_API_KEY=%q\n' "$API_KEY"
  printf 'export ATLAS_MCP_URL=%q\n' "$MCP_URL"
} > "$ENV_FILE"
echo "Wrote $ENV_FILE — source it or add to ~/.bashrc / ~/.zshrc"

if command -v curl >/dev/null 2>&1; then
  echo "Probing ${BASE}/v1/mcp/info ..."
  curl -fsS "${BASE}/v1/mcp/info" | head -c 500 || echo "Probe failed (check LAN/VPN)."
  echo
fi

echo "Next: restart Cursor → Settings → MCP → enable atlas-hcm."
