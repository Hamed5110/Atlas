<#
.SYNOPSIS
  Probe ATLAS MCP info + authenticated initialize on /mcp.
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)]
  [string] $AtlasUrl,
  [string] $ApiKey = $env:ATLAS_MCP_API_KEY
)

$ErrorActionPreference = "Stop"
if (-not $ApiKey) { throw "Pass -ApiKey or set ATLAS_MCP_API_KEY" }

$base = $AtlasUrl.TrimEnd("/") -replace '/mcp$', ''
$mcpUrl = "$base/mcp"
$headers = @{
  Authorization = "Bearer $ApiKey"
  "Content-Type" = "application/json"
  Accept = "application/json, text/event-stream"
}

Write-Host "INFO  $base/v1/mcp/info"
$info = Invoke-RestMethod -Uri "$base/v1/mcp/info" -TimeoutSec 15
$info | ConvertTo-Json -Depth 6

Write-Host ""
Write-Host "MCP   POST $mcpUrl (initialize)"
$body = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"atlas-mcp-verify","version":"1.0"}}}'
try {
  $r = Invoke-WebRequest -Uri $mcpUrl -Method POST -Headers $headers -Body $body -TimeoutSec 20 -UseBasicParsing
  Write-Host "HTTP $($r.StatusCode)"
  $snippet = $r.Content.Substring(0, [Math]::Min(400, $r.Content.Length))
  Write-Host $snippet
  if ($r.StatusCode -ge 200 -and $r.StatusCode -lt 300) {
    Write-Host "OK — MCP endpoint accepted initialize" -ForegroundColor Green
  }
} catch {
  $code = $_.Exception.Response.StatusCode.value__
  Write-Host "FAIL HTTP $code — $($_.Exception.Message)" -ForegroundColor Red
  exit 1
}
