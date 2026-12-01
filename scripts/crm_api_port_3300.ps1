# CRM_API — restore Windows listen :3300 -> Evolution :8080
# Safe for Airfare: does NOT restart Evolution or touch instances.
# SECURITY: binds 0.0.0.0 for lab portproxy only — pair with FortiGate srcaddr allowlist
# and prefer TLS in front of public Centrahub. Do not open the internet without IP restrict.
# Do not rotate live Evolution keys from this script.
# Run elevated if portproxy/firewall commands fail:
#   powershell -ExecutionPolicy Bypass -File "C:\Airfare_Allowance\scripts\crm_api_port_3300.ps1"

$ErrorActionPreference = "Stop"
$ListenPort = 3300
$ConnectPort = 8080
$ConnectHost = "127.0.0.1"
$FirewallName = "CRM_API Evolution WhatsApp 3300"

$svc = Get-Service iphlpsvc -ErrorAction SilentlyContinue
if ($svc -and $svc.Status -ne "Running") {
    Start-Service iphlpsvc
}

netsh interface portproxy delete v4tov4 listenport=$ListenPort listenaddress=0.0.0.0 2>$null | Out-Null
netsh interface portproxy add v4tov4 listenport=$ListenPort listenaddress=0.0.0.0 connectport=$ConnectPort connectaddress=$ConnectHost

Get-NetFirewallRule -DisplayName $FirewallName -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName $FirewallName -Direction Inbound -Action Allow -Protocol TCP -LocalPort $ListenPort -Profile Any | Out-Null

Write-Host "portproxy: 0.0.0.0:$ListenPort -> ${ConnectHost}:$ConnectPort"
netsh interface portproxy show all

try {
    $r = Invoke-RestMethod -Uri "http://127.0.0.1:$ListenPort/" -TimeoutSec 5
    Write-Host "LOCAL_OK Evolution version=$($r.version)"
} catch {
    Write-Host "LOCAL_FAIL: $($_.Exception.Message)"
    Write-Host "Ensure Evolution is running on :$ConnectPort first."
    exit 1
}

Write-Host ""
Write-Host "NEXT (human): Router port-forward TCP $ListenPort -> this PC LAN IP :$ListenPort"
Write-Host "Then Centrahub Base URL = http://95.84.65.62:$ListenPort"
Write-Host "Client ID = CENTRAHUB | Client Secret = CENTRAHUB instance apikey (not global)"
