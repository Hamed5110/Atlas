<#
.SYNOPSIS
  Install ATLAS remote MCP into Cursor on this machine (Windows).

.DESCRIPTION
  Writes/merges ~/.cursor/mcp.json with atlas-hcm Streamable HTTP endpoint,
  sets User env ATLAS_MCP_API_KEY, and probes /v1/mcp/info + optional /mcp.

.PARAMETER AtlasUrl
  Base API URL other machines use, e.g. http://192.168.1.20:3389 (no trailing /mcp).

.PARAMETER ApiKey
  Same secret as server AIRFARE_MCP_API_KEY. Prefer env ATLAS_MCP_API_KEY if omitted.

.PARAMETER ProjectRoot
  Optional workspace path — also writes .cursor/mcp.json there.

.EXAMPLE
  .\Install-AtlasMcp.ps1 -AtlasUrl http://192.168.1.20:3389 -ApiKey '***'
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)]
  [string] $AtlasUrl,

  [string] $ApiKey = $env:ATLAS_MCP_API_KEY,

  [string] $ProjectRoot = "",

  [switch] $SkipProbe
)

$ErrorActionPreference = "Stop"

function Write-Info([string] $msg) { Write-Host "[atlas-mcp] $msg" -ForegroundColor Cyan }
function Write-Ok([string] $msg) { Write-Host "[atlas-mcp] $msg" -ForegroundColor Green }
function Write-Warn([string] $msg) { Write-Host "[atlas-mcp] $msg" -ForegroundColor Yellow }

if (-not $ApiKey -or -not $ApiKey.Trim()) {
  throw "ApiKey required (pass -ApiKey or set ATLAS_MCP_API_KEY)."
}

$base = $AtlasUrl.TrimEnd("/")
if ($base -match '/mcp$') {
  $mcpUrl = $base
  $base = $base -replace '/mcp$', ''
} else {
  $mcpUrl = "$base/mcp"
}

Write-Info "MCP URL: $mcpUrl"

# --- Cursor user config ---
$cursorDir = Join-Path $env:USERPROFILE ".cursor"
New-Item -ItemType Directory -Force -Path $cursorDir | Out-Null
$mcpPath = Join-Path $cursorDir "mcp.json"

$atlasEntry = [ordered]@{
  url = $mcpUrl
  headers = @{
    Authorization = "Bearer $ApiKey"
  }
}

$doc = @{ mcpServers = @{} }
if (Test-Path $mcpPath) {
  try {
    $raw = Get-Content -Raw -Path $mcpPath
    if ($raw.Trim()) {
      $parsed = $raw | ConvertFrom-Json
      if ($parsed.mcpServers) {
        $doc.mcpServers = @{}
        foreach ($p in $parsed.mcpServers.PSObject.Properties) {
          $doc.mcpServers[$p.Name] = $p.Value
        }
      }
    }
    Write-Info "Merging existing $mcpPath"
  } catch {
    Write-Warn "Could not parse existing mcp.json — backing up and rewriting."
    Copy-Item $mcpPath "$mcpPath.bak-$(Get-Date -Format yyyyMMddHHmmss)" -Force
  }
}

$doc.mcpServers["atlas-hcm"] = $atlasEntry
($doc | ConvertTo-Json -Depth 8) | Set-Content -Path $mcpPath -Encoding UTF8
Write-Ok "Wrote $mcpPath"

# --- Optional project copy ---
if ($ProjectRoot -and (Test-Path $ProjectRoot)) {
  $projCursor = Join-Path $ProjectRoot ".cursor"
  New-Item -ItemType Directory -Force -Path $projCursor | Out-Null
  $projMcp = Join-Path $projCursor "mcp.json"
  ($doc | ConvertTo-Json -Depth 8) | Set-Content -Path $projMcp -Encoding UTF8
  Write-Ok "Wrote $projMcp"
}

# --- User env (Cursor expands ${env:ATLAS_MCP_API_KEY} if you switch template later) ---
[Environment]::SetEnvironmentVariable("ATLAS_MCP_API_KEY", $ApiKey, "User")
[Environment]::SetEnvironmentVariable("ATLAS_MCP_URL", $mcpUrl, "User")
$env:ATLAS_MCP_API_KEY = $ApiKey
$env:ATLAS_MCP_URL = $mcpUrl
Write-Ok "User env ATLAS_MCP_API_KEY + ATLAS_MCP_URL set (new terminals / Cursor restart pick this up)."

if (-not $SkipProbe) {
  $infoUrl = "$base/v1/mcp/info"
  try {
    $info = Invoke-RestMethod -Uri $infoUrl -TimeoutSec 10
    Write-Ok "GET /v1/mcp/info enabled=$($info.enabled) mounted=$($info.mounted) url=$($info.url)"
    if (-not $info.enabled) {
      Write-Warn "Server reports MCP disabled — set AIRFARE_MCP_ENABLED + AIRFARE_MCP_API_KEY on ATLAS host and restart."
    }
  } catch {
    Write-Warn "Probe failed: $($_.Exception.Message)"
    Write-Warn "Check LAN/VPN, firewall, and AIRFARE_MCP_PUBLIC_BASE_URL on the server."
  }
}

Write-Host ""
Write-Ok "Next: fully quit Cursor, reopen, Settings → MCP → enable atlas-hcm."
Write-Info "Try: atlas_health · atlas_tips topic=whatsapp · atlas_whatsapp_status"
