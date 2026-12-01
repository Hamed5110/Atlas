# Restart HCM Airfare API on :3389 (FastAPI/uvicorn + static UI from web_dist_next).
# UI is served by the same process - rebuild atlas-next separately if you need a new frontend.
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File "C:\HCM Airfare\restart-service.ps1"
#   powershell -ExecutionPolicy Bypass -File "C:\HCM Airfare\start-api.ps1"      # thin wrapper -> start-service.ps1
#   powershell -ExecutionPolicy Bypass -File "C:\HCM Airfare\start-service.ps1" # start only (no-op if already live)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Port = 3389
$BaseUrl = "http://127.0.0.1:$Port"
$LogDir = Join-Path $Root "logs"
$StartupLog = Join-Path $LogDir "service-startup.log"

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

function Write-RestartLog([string]$Message) {
    $line = "[{0}] RESTART: {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Add-Content -Path $StartupLog -Value $line -Encoding ASCII
    Write-Host $line
}

function Get-ListenPids {
    param([int]$ListenPort)
    return @(
        Get-NetTCPConnection -LocalPort $ListenPort -State Listen -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty OwningProcess -Unique |
            Where-Object { $_ -gt 4 }
    )
}

function Stop-ProcessTree {
    param([int]$ProcessId)
    if ($ProcessId -le 4) { return }
    Get-CimInstance Win32_Process -Filter "ParentProcessId=$ProcessId" -ErrorAction SilentlyContinue |
        ForEach-Object {
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
            cmd /c "taskkill /F /T /PID $($_.ProcessId) >nul 2>&1"
        }
    $info = Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId" -ErrorAction SilentlyContinue
    if ($info -and $info.ParentProcessId -gt 4) {
        $parent = Get-Process -Id $info.ParentProcessId -ErrorAction SilentlyContinue
        if ($parent -and ($parent.ProcessName -match '^(python|pythonw|uvicorn)$')) {
            Get-CimInstance Win32_Process -Filter "ParentProcessId=$($info.ParentProcessId)" -ErrorAction SilentlyContinue |
                ForEach-Object {
                    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
                    cmd /c "taskkill /F /T /PID $($_.ProcessId) >nul 2>&1"
                }
            Stop-Process -Id $parent.Id -Force -ErrorAction SilentlyContinue
            cmd /c "taskkill /F /T /PID $($parent.Id) >nul 2>&1"
        }
    }
    Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
    cmd /c "taskkill /F /T /PID $ProcessId >nul 2>&1"
}

function Clear-PortListeners {
    param([int]$ListenPort, [int]$MaxRounds = 4)
    for ($round = 1; $round -le $MaxRounds; $round++) {
        $pids = Get-ListenPids -ListenPort $ListenPort
        if ($pids.Count -eq 0) { return $true }
        foreach ($procId in $pids) {
            $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction SilentlyContinue
            Write-RestartLog "Stopping listen PID $procId ($($proc.Name)) $($proc.CommandLine) round $round"
            Stop-ProcessTree -ProcessId $procId
        }
        Start-Sleep -Seconds 2
    }
    return ((Get-ListenPids -ListenPort $ListenPort).Count -eq 0)
}

Write-Host "== HCM Airfare restart (:$Port) ==" -ForegroundColor Cyan
Write-RestartLog "Stopping ALL listeners on port $Port (venv + child system python trees)."

$cleared = Clear-PortListeners -ListenPort $Port
if (-not $cleared) {
    Write-RestartLog "ERROR: port $Port still locked after tree kill. Refuse dual-bind / 3390 sidecar (PORT_3389_ONLY)."
    exit 1
}
Write-RestartLog "Port $Port is free."

# Recycle Evolution first so WhatsApp does not stay "timed out" after reboot.
$evoScript = Join-Path $Root "start-evolution.ps1"
if (Test-Path -LiteralPath $evoScript) {
    Write-RestartLog "Ensuring Evolution WhatsApp API (:8080)."
    try {
        & $evoScript -ForceRestart
        Write-RestartLog "Evolution ensure exit $LASTEXITCODE"
    } catch {
        Write-RestartLog "Evolution ensure failed: $($_.Exception.Message)"
    }
}

Write-RestartLog "Invoking start-service.ps1 (uvicorn airfare_management.api.main:app on :$Port)"
& (Join-Path $Root "start-service.ps1")
$exit = $LASTEXITCODE
if ($exit -ne 0) {
    Write-RestartLog "start-service.ps1 exited $exit"
    exit $exit
}

try {
    $live = Invoke-RestMethod -Uri "$BaseUrl/health/live" -TimeoutSec 5
    Write-Host "OK: API live at $BaseUrl" -ForegroundColor Green
    Write-Host "UI:  $BaseUrl/login/" -ForegroundColor Green
    try {
        $evo = Invoke-WebRequest -Uri "http://127.0.0.1:8080" -TimeoutSec 5 -UseBasicParsing
        Write-Host "OK: Evolution HTTP $($evo.StatusCode) at http://127.0.0.1:8080" -ForegroundColor Green
    } catch {
        if ($_.Exception.Response) {
            Write-Host "OK: Evolution HTTP responding at http://127.0.0.1:8080" -ForegroundColor Green
        } else {
            Write-Host "WARN: Evolution not reachable - WhatsApp sends will queue/fail until start-evolution.ps1 succeeds" -ForegroundColor Yellow
        }
    }
    exit 0
} catch {
    Write-Host "WARN: start finished but /health/live not ready yet - check logs\service-api-err.log" -ForegroundColor Yellow
    exit 1
}
