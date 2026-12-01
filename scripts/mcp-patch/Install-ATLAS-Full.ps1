<#
.SYNOPSIS
  Full ATLAS MCP + data-safe cleanup installer for this machine or another PC.

.DESCRIPTION
  Phases (all logged):
    0 Preflight — paths, Python, API reachability
    1 Server MCP — Enable-ServerMcp.ps1 (optional)
    2 Client MCP — Install-AtlasMcp.ps1 (Cursor mcp.json)
    3 Cleanup dry-run — classify junk via local_workspace_sanitize.py (NEVER deletes data)
    4 Cleanup apply — quarantine junk into unwanted/ (move, not hard-delete)
    5 Verify — /health + /v1/mcp/info + optional MCP initialize

  DATA SAFE rules (hard):
    - Never touch .env, var/, data/, MSSQL files, src/, migrations/, live web_dist_next
    - Junk is QUARANTINED to unwanted/ (recoverable), not permanently deleted
    - Default cleanup is DryRun; -ApplyCleanup required to move files
    - Age gate skips brand-new junk dirs (< min_age_days)

.PARAMETER Mode
  Client | Server | Full (default Full)

.PARAMETER AtlasUrl
  Base URL e.g. http://192.168.1.20:3389

.PARAMETER ApiKey
  AIRFARE_MCP_API_KEY / ATLAS_MCP_API_KEY

.PARAMETER ApplyCleanup
  Actually quarantine junk (default: dry-run preview only)

.PARAMETER SkipCleanup
  Skip sanitize phases

.PARAMETER HcmRoot
  Path to C:\HCM Airfare

.EXAMPLE
  # Other machine — Cursor only
  .\Install-ATLAS-Full.ps1 -Mode Client -AtlasUrl http://192.168.1.20:3389 -ApiKey '***'

.EXAMPLE
  # Server — enable MCP + preview cleanup
  .\Install-ATLAS-Full.ps1 -Mode Server -AtlasUrl http://192.168.1.20:3389

.EXAMPLE
  # Full + apply quarantine of unwanted caches/hotpatches
  .\Install-ATLAS-Full.ps1 -Mode Full -AtlasUrl http://192.168.1.20:3389 -ApiKey '***' -ApplyCleanup
#>
[CmdletBinding()]
param(
  [ValidateSet("Client", "Server", "Full")]
  [string] $Mode = "Full",

  [string] $AtlasUrl = "http://127.0.0.1:3389",

  [string] $ApiKey = $env:ATLAS_MCP_API_KEY,

  [switch] $ApplyCleanup,

  [switch] $SkipCleanup,

  [switch] $SkipVerify,

  [string] $HcmRoot = "C:\HCM Airfare",

  [string] $UiRoot = "C:\Airfare_Allowance",

  [string] $LogDir = ""
)

$ErrorActionPreference = "Stop"
$PatchRoot = $PSScriptRoot
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
if (-not $LogDir) {
  $LogDir = Join-Path $UiRoot "unwanted\installer-logs"
}
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir "Install-ATLAS-Full-$stamp.log"
$ReportJson = Join-Path $LogDir "sanitize-report-$stamp.json"

function Write-Phase([string] $title) {
  $line = "`n==== $title ===="
  Write-Host $line -ForegroundColor Magenta
  Add-Content -Path $LogFile -Value $line
}
function Write-Log([string] $msg, [string] $level = "INFO") {
  $row = "[{0}] [{1}] {2}" -f (Get-Date -Format "s"), $level, $msg
  $color = switch ($level) { "OK" { "Green" } "WARN" { "Yellow" } "ERR" { "Red" } default { "Cyan" } }
  Write-Host $row -ForegroundColor $color
  Add-Content -Path $LogFile -Value $row
}

Write-Log "Install-ATLAS-Full start Mode=$Mode AtlasUrl=$AtlasUrl ApplyCleanup=$ApplyCleanup"
Write-Log "Log=$LogFile"

# ---------- 0 Preflight ----------
Write-Phase "0 Preflight"
$base = $AtlasUrl.TrimEnd("/") -replace '/mcp$', ''
$py = Join-Path $HcmRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
  $cmd = Get-Command python -EA SilentlyContinue
  if ($cmd) { $py = $cmd.Source } else { $py = $null }
}
if (-not $py) { Write-Log "Python not found — cleanup phase will be skipped" "WARN" }
else { Write-Log "Python=$py" "OK" }

if ($Mode -in @("Server", "Full") -and -not (Test-Path $HcmRoot)) {
  throw "HcmRoot missing: $HcmRoot (Server/Full needs ATLAS host tree)"
}

# ---------- 1 Server MCP ----------
if ($Mode -in @("Server", "Full")) {
  Write-Phase "1 Server MCP enable"
  $enable = Join-Path $PatchRoot "Enable-ServerMcp.ps1"
  if (-not (Test-Path $enable)) { $enable = Join-Path $HcmRoot "scripts\mcp-patch\Enable-ServerMcp.ps1" }
  if (Test-Path $enable) {
    & $enable -PublicBaseUrl $base -EnvFile (Join-Path $HcmRoot ".env")
    Write-Log "Enable-ServerMcp completed — restart API if it was already running" "OK"
  } else {
    Write-Log "Enable-ServerMcp.ps1 not found" "WARN"
  }
}

# ---------- 2 Client MCP ----------
if ($Mode -in @("Client", "Full")) {
  Write-Phase "2 Client Cursor MCP"
  if (-not $ApiKey -or -not $ApiKey.Trim()) {
    # Try read from server .env without printing full file
    $envPath = Join-Path $HcmRoot ".env"
    if (Test-Path $envPath) {
      $line = Select-String -Path $envPath -Pattern '^AIRFARE_MCP_API_KEY=(.+)$' | Select-Object -First 1
      if ($line) { $ApiKey = $line.Matches.Groups[1].Value.Trim() }
    }
  }
  if (-not $ApiKey) {
    Write-Log "ApiKey missing — skip Cursor install (pass -ApiKey)" "WARN"
  } else {
    $client = Join-Path $PatchRoot "Install-AtlasMcp.ps1"
    & $client -AtlasUrl $base -ApiKey $ApiKey -ProjectRoot $UiRoot
    Write-Log "Cursor mcp.json installed" "OK"
  }
}

# ---------- 3–4 Data-safe cleanup ----------
if (-not $SkipCleanup -and $py -and (Test-Path (Join-Path $HcmRoot "scripts\local_workspace_sanitize.py"))) {
  Write-Phase "3 Cleanup classify (dry-run)"
  $sanitize = Join-Path $HcmRoot "scripts\local_workspace_sanitize.py"
  $cfg = Join-Path $HcmRoot "scripts\local_workspace_sanitize.json"
  Push-Location $HcmRoot
  try {
    $env:PYTHONPATH = Join-Path $HcmRoot "src"
    & $py $sanitize --dry-run --config $cfg --json-out $ReportJson --verbose 2>&1 |
      ForEach-Object { Write-Log "$_" }
    Write-Log "Dry-run report: $ReportJson" "OK"

    if ($ApplyCleanup) {
      Write-Phase "4 Cleanup apply (QUARANTINE → unwanted/, not permanent delete)"
      Write-Log "DATA SAFE: moving junk only; .env/var/src/attachments never touched" "WARN"
      & $py $sanitize --apply --sanitize-only --config $cfg --json-out ($ReportJson -replace '\.json$', '-applied.json') --verbose 2>&1 |
        ForEach-Object { Write-Log "$_" }
      Write-Log "Quarantine applied. Restore from unwanted\ if needed." "OK"
    } else {
      Write-Phase "4 Cleanup apply SKIPPED (dry-run only)"
      Write-Log "Re-run with -ApplyCleanup to quarantine junk into unwanted\" "INFO"
    }
  } finally {
    Pop-Location
  }
} elseif (-not $SkipCleanup) {
  Write-Log "Sanitize script unavailable — cleanup skipped" "WARN"
}

# ---------- 5 Verify ----------
if (-not $SkipVerify) {
  Write-Phase "5 Verify"
  try {
    $health = Invoke-RestMethod -Uri "$base/health" -TimeoutSec 8
    Write-Log ("health={0}" -f ($health | ConvertTo-Json -Compress)) "OK"
  } catch {
    Write-Log "health failed: $($_.Exception.Message) — start/restart API if Server mode" "WARN"
  }
  try {
    $info = Invoke-RestMethod -Uri "$base/v1/mcp/info" -TimeoutSec 8
    Write-Log ("mcp enabled={0} url={1}" -f $info.enabled, $info.url) "OK"
  } catch {
    Write-Log "mcp/info failed: $($_.Exception.Message)" "WARN"
  }
  if ($ApiKey) {
    $verify = Join-Path $PatchRoot "Verify-AtlasMcp.ps1"
    if (Test-Path $verify) {
      try {
        & $verify -AtlasUrl $base -ApiKey $ApiKey
        Write-Log "Verify-AtlasMcp OK" "OK"
      } catch {
        Write-Log "Verify-AtlasMcp: $($_.Exception.Message)" "WARN"
      }
    }
  }
}

Write-Phase "DONE"
Write-Log "Finished. Log=$LogFile" "OK"
Write-Host @"

Next steps
  1. If Server: restart ATLAS API on 3389 so MCP settings load.
  2. Restart Cursor → MCP → enable atlas-hcm.
  3. Review dry-run report, then: -ApplyCleanup when ready.
  4. Quarantine restore: move items from unwanted\ back to original path.
  5. Optional hard-delete of OLD quarantine only: .\Purge-Quarantine.ps1 -OlderThanDays 90 -ConfirmPurge

"@
