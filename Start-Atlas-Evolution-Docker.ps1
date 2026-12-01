# Start / repair ATLAS Evolution stack via Docker Compose (no host Node required).
# Used after Docker Desktop is installed by ATLAS Setup (/WAMODE=docker).
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File "C:\HCM Airfare\Start-Atlas-Evolution-Docker.ps1"

param(
    [string]$ComposeDir = "",
    [int]$HostPort = 0
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $ComposeDir) {
    foreach ($cand in @(
        (Join-Path $Root "docker\evolution"),
        (Join-Path $Root "bin\docker\evolution"),
        (Join-Path ${env:ProgramFiles} "ATLAS HCM\docker\evolution")
    )) {
        if (Test-Path (Join-Path $cand "docker-compose.yml")) { $ComposeDir = $cand; break }
    }
}
if (-not $ComposeDir -or -not (Test-Path (Join-Path $ComposeDir "docker-compose.yml"))) {
    throw "docker-compose.yml not found. Reinstall ATLAS with WhatsApp (Docker mode)."
}

$docker = $null
foreach ($cand in @(
    (Join-Path ${env:ProgramFiles} "Docker\Docker\resources\bin\docker.exe"),
    (Get-Command docker -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
)) {
    if ($cand -and (Test-Path $cand)) { $docker = $cand; break }
}
if (-not $docker) { throw "docker.exe not found. Install Docker Desktop, then re-run." }

$desktop = Join-Path ${env:ProgramFiles} "Docker\Docker\Docker Desktop.exe"
$ready = $false
for ($i = 1; $i -le 60; $i++) {
    & $docker info 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { $ready = $true; break }
    if ($i -eq 1 -and (Test-Path $desktop)) {
        Start-Process -FilePath $desktop -WindowStyle Hidden
    }
    Start-Sleep -Seconds 5
}
if (-not $ready) { throw "Docker engine not ready. Open Docker Desktop / finish WSL setup / reboot." }

if ($HostPort -le 0) {
    $envFile = Join-Path $ComposeDir ".env"
    if (Test-Path $envFile) {
        $line = Get-Content $envFile | Where-Object { $_ -match '^EVOLUTION_HOST_PORT=' } | Select-Object -First 1
        if ($line) { $HostPort = [int]($line -replace '.*=','') }
    }
    if ($HostPort -le 0) { $HostPort = 8080 }
}
$env:EVOLUTION_HOST_PORT = "$HostPort"

Push-Location $ComposeDir
try {
    & $docker compose -p atlas-evolution -f docker-compose.yml up -d --remove-orphans
    if ($LASTEXITCODE -ne 0) { throw "docker compose up failed (exit $LASTEXITCODE)" }
} finally {
    Pop-Location
}

$ok = $false
for ($i = 1; $i -le 45; $i++) {
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:$HostPort/" -UseBasicParsing -TimeoutSec 3
        if ($r.StatusCode -lt 500 -and $r.Content -match 'evolution') { $ok = $true; break }
    } catch { }
    Start-Sleep -Seconds 2
}
if (-not $ok) { throw "Evolution did not answer on http://127.0.0.1:$HostPort/" }
Write-Host "OK: Evolution Docker stack on http://127.0.0.1:$HostPort/" -ForegroundColor Green
exit 0
