# Apply Centrahub inbound webhook to CENTRAHUB only (never Airfare).
# SECURITY: prefer HTTPS webhook + TLS BaseUrl; do not rotate instance keys here.
# Usage:
#   powershell -ExecutionPolicy Bypass -File "C:\Airfare_Allowance\scripts\crm_api_set_centrahub_webhook.ps1" -WebhookUrl "https://YOUR-CENTRAHUB-INBOUND-URL"
# Safe: uses CENTRAHUB instance key; does not modify atlas-smoke-test.

param(
    [Parameter(Mandatory = $true)]
    [string]$WebhookUrl,
    [string]$BaseUrl = "http://95.84.65.62:3300",
    [string]$Instance = "CENTRAHUB"
)

$ErrorActionPreference = "Stop"
$tokPath = Join-Path $env:TEMP "centrahub_instance_apikey.txt"
if (-not (Test-Path $tokPath)) {
    throw "Missing $tokPath — open Evolution Manager CENTRAHUB API Key and save it there first."
}
$tok = (Get-Content $tokPath -Raw).Trim()
$headers = @{ apikey = $tok; "Content-Type" = "application/json" }

# Evolution v2 webhook events for inbound + status
$bodyObj = @{
    webhook = @{
        enabled = $true
        url     = $WebhookUrl
        byEvents = $false
        base64   = $false
        events   = @(
            "MESSAGES_UPSERT"
            "MESSAGES_UPDATE"
        )
    }
}
$body = $bodyObj | ConvertTo-Json -Depth 6

Write-Host "Setting webhook on $Instance only -> $WebhookUrl"
$resp = Invoke-RestMethod -Uri "$BaseUrl/webhook/set/$Instance" -Headers $headers -Method POST -Body $body -TimeoutSec 30
$resp | ConvertTo-Json -Depth 6

Write-Host ""
Write-Host "Done. Verify Airfare webhook was NOT changed (atlas-smoke-test untouched)."
Write-Host "Final V&V: message TO CENTRAHUB number appears in Centrahub; reply FROM Centrahub arrives."
