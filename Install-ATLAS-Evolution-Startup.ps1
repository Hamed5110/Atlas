# Register reboot-surviving Evolution startup for adopt / C:\HCM Airfare deployments.
# Program Files installs use WinSW service AtlasWhatsApp instead.
#
# Usage (admin recommended):
#   powershell -ExecutionPolicy Bypass -File "C:\HCM Airfare\Install-ATLAS-Evolution-Startup.ps1"

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
& (Join-Path $Root "start-evolution.ps1") -RegisterStartup
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "OK: ATLAS Evolution 8080 will start at boot (+90s) and at logon." -ForegroundColor Green
exit 0
