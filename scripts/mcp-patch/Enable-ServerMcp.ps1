<#
.SYNOPSIS
  Enable MCP on the ATLAS API host (.env) for other-machine clients.

.PARAMETER PublicBaseUrl
  LAN/VPN URL clients use, e.g. http://192.168.1.20:3389

.PARAMETER EnvFile
  Path to ATLAS .env (default: C:\HCM Airfare\.env)

.PARAMETER GenerateKey
  Create a new random AIRFARE_MCP_API_KEY if missing.
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)]
  [string] $PublicBaseUrl,

  [string] $EnvFile = "C:\HCM Airfare\.env",

  [switch] $GenerateKey
)

$ErrorActionPreference = "Stop"
if (-not (Test-Path $EnvFile)) { throw "Env file not found: $EnvFile" }

$base = $PublicBaseUrl.TrimEnd("/") -replace '/mcp$', ''
$lines = Get-Content $EnvFile
$map = @{}
foreach ($line in $lines) {
  if ($line -match '^\s*#' -or $line -notmatch '=') { continue }
  $k, $v = $line.Split('=', 2)
  $map[$k.Trim()] = $v
}

$key = ($map['AIRFARE_MCP_API_KEY'] | ForEach-Object { $_ })
if (-not $key -or $GenerateKey) {
  $bytes = New-Object byte[] 24
  [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  $key = -join ($bytes | ForEach-Object { $_.ToString('x2') })
  Write-Host "Generated new AIRFARE_MCP_API_KEY" -ForegroundColor Yellow
}

function Set-EnvLine([string[]]$src, [string]$name, [string]$value) {
  $found = $false
  $out = foreach ($line in $src) {
    if ($line -match "^(\s*#\s*)?$([regex]::Escape($name))\s*=") {
      $found = $true
      "$name=$value"
    } else { $line }
  }
  if (-not $found) { $out += "$name=$value" }
  return ,$out
}

$lines = Set-EnvLine $lines 'AIRFARE_MCP_ENABLED' 'true'
$lines = Set-EnvLine $lines 'AIRFARE_MCP_API_KEY' $key
$lines = Set-EnvLine $lines 'AIRFARE_MCP_PUBLIC_BASE_URL' $base
Set-Content -Path $EnvFile -Value $lines -Encoding UTF8

Write-Host "Updated $EnvFile" -ForegroundColor Green
Write-Host "  AIRFARE_MCP_ENABLED=true"
Write-Host "  AIRFARE_MCP_PUBLIC_BASE_URL=$base"
Write-Host "  AIRFARE_MCP_API_KEY=(set — copy to client Install-AtlasMcp.ps1 -ApiKey)"
Write-Host ""
Write-Host "Restart the API, then on other machines:"
Write-Host "  .\Install-AtlasMcp.ps1 -AtlasUrl `"$base`" -ApiKey `"<key>`""
