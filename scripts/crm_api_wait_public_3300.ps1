# Poll until public Evolution :3300 is reachable, then print Centrahub paste map.
# Safe: read-only probes; does not modify Evolution/Airfare.
# SECURITY: public :3300 over HTTP is lab-oriented — require TLS + FortiGate srcaddr
# allowlist before treating as production. Never rotate live keys from this script.
#   powershell -ExecutionPolicy Bypass -File "C:\Airfare_Allowance\scripts\crm_api_wait_public_3300.ps1"

param(
    [string]$PublicHost = "95.84.65.62",
    [int]$Port = 3300,
    [int]$TimeoutSec = 600,
    [int]$IntervalSec = 10
)

function Test-Tcp([string]$HostName, [int]$PortNum, [int]$Ms = 5000) {
    try {
        $c = New-Object System.Net.Sockets.TcpClient
        $iar = $c.BeginConnect($HostName, $PortNum, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne($Ms, $false)
        if (-not $ok) { $c.Close(); return $false }
        $c.EndConnect($iar)
        $c.Close()
        return $true
    } catch {
        return $false
    }
}

Write-Host "Waiting for http://${PublicHost}:${Port}/ (max ${TimeoutSec}s)..."
$deadline = (Get-Date).AddSeconds($TimeoutSec)
while ((Get-Date) -lt $deadline) {
    $local = Test-Tcp "127.0.0.1" $Port
    $pub = Test-Tcp $PublicHost $Port
    $ts = Get-Date -Format "HH:mm:ss"
    Write-Host "[$ts] local:$local public:$pub"
    if ($pub) {
        try {
            $r = Invoke-RestMethod -Uri "http://${PublicHost}:${Port}/" -TimeoutSec 8
            Write-Host "PUBLIC_OK version=$($r.version)"
        } catch {
            Write-Host "TCP open but HTTP fail: $($_.Exception.Message)"
            Start-Sleep -Seconds $IntervalSec
            continue
        }
        Write-Host ""
        Write-Host "Centrahub paste map:"
        Write-Host "  Base URL / API URL : http://${PublicHost}:${Port}"
        Write-Host "  Client ID          : CENTRAHUB"
        Write-Host "  Client Secret      : <CENTRAHUB instance apikey only>"
        Write-Host "Keep Airfare on http://127.0.0.1:8080"
        exit 0
    }
    Start-Sleep -Seconds $IntervalSec
}

Write-Host "TIMEOUT: public ${PublicHost}:${Port} still closed."
Write-Host "Apply scripts\crm_api_fortigate_vip_3300.txt on FortiGate, then re-run."
exit 2
