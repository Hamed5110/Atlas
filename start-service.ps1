$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root

$LogDir = Join-Path $Root "logs"
$StartupLog = Join-Path $LogDir "service-startup.log"
$StdoutLog = Join-Path $LogDir "service-api-out.log"
$StderrLog = Join-Path $LogDir "service-api-err.log"
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$EnvFile = Join-Path $Root ".env"
# Canonical product port (ADR 003 / PORT_3389_ONLY). No sidecar / 3390 fallback.
$CanonicalPort = 3389
# Module-level `app = create_app()` in api/main.py — do NOT use --factory here.
$UvicornApp = "airfare_management.api.main:app"

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

function Write-ServiceLog {
    param([string]$Message)
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Add-Content -Path $StartupLog -Value $line -Encoding ASCII
}

function Read-DotEnv {
    param([string]$Path)
    $settings = @{}
    if (Test-Path -LiteralPath $Path) {
        Get-Content -LiteralPath $Path | ForEach-Object {
            if ($_ -match "^\s*([^#=]+)=(.*)$") {
                $settings[$Matches[1].Trim()] = $Matches[2].Trim()
            }
        }
    }
    return $settings
}

function Test-TcpPort {
    param([string]$Server, [int]$Port, [int]$TimeoutMs = 1500)
    try {
        $client = New-Object Net.Sockets.TcpClient
        $async = $client.BeginConnect($Server, $Port, $null, $null)
        $ready = $async.AsyncWaitHandle.WaitOne($TimeoutMs, $false)
        if ($ready) { $client.EndConnect($async) }
        $client.Close()
        return $ready
    } catch {
        return $false
    }
}

function Test-ApiLive {
    param([string]$BaseUrl)
    try {
        Invoke-RestMethod -Uri "$BaseUrl/health/live" -TimeoutSec 3 | Out-Null
        return $true
    } catch {
        return $false
    }
}

function Invoke-Native {
    param([string]$FilePath, [string[]]$Arguments)
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $FilePath @Arguments 2>&1 | Out-String
        return @{ Output = $output; ExitCode = $LASTEXITCODE }
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

function Get-ListenPids {
    param([int]$Port)
    return @(
        Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty OwningProcess -Unique |
            Where-Object { $_ -gt 4 }
    )
}

function Stop-ProcessTree {
    param([int]$ProcessId)
    if ($ProcessId -le 4) { return }
    # Children first (uvicorn --reload worker / orphaned python), then target, then python parent.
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
    <#
    .SYNOPSIS
        Free a TCP listen port on Windows by killing the listener tree.
    .NOTES
        Uvicorn (esp. --reload) leaves parent/child python processes; killing only
        the worker lets the parent respawn. See rolisz.ro FastAPI-on-Windows notes
        and Markaicode "port already in use" guidance: taskkill /T on the tree.
    #>
    param(
        [int]$Port,
        [int]$MaxRounds = 4,
        [scriptblock]$Log = { param($m) }
    )
    for ($round = 1; $round -le $MaxRounds; $round++) {
        $pids = Get-ListenPids -Port $Port
        if ($pids.Count -eq 0) { return $true }
        foreach ($procId in $pids) {
            $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction SilentlyContinue
            & $Log "Stopping listen PID $procId ($($proc.Name)) round $round"
            Stop-ProcessTree -ProcessId $procId
        }
        Start-Sleep -Seconds 2
    }
    return ((Get-ListenPids -Port $Port).Count -eq 0)
}

$startupMutex = New-Object System.Threading.Mutex($false, "Global\HcmAirfareServiceStartup")
$mutexHeld = $false
try {
    Write-ServiceLog "HCM Airfare service startup requested."

    if (-not $startupMutex.WaitOne([TimeSpan]::FromMinutes(3))) {
        Write-ServiceLog "Another startup instance is already running; exiting."
        exit 0
    }
    $mutexHeld = $true

    if (-not (Test-Path -LiteralPath $Python)) {
        throw "Missing virtual environment python at $Python. Create .venv and install deps (see README / start-api.ps1)."
    }
    if (-not (Test-Path -LiteralPath $EnvFile)) {
        throw "Missing .env file at $EnvFile."
    }

    $envSettings = Read-DotEnv -Path $EnvFile

    # Hermetic environment: the service tree must own its AIRFARE_* config.
    # pydantic-settings gives process env priority over .env, so a leaked
    # AIRFARE_DATABASE_URL (e.g. sqlite from a pytest session) would hijack
    # Alembic/uvicorn. Scrub every ambient AIRFARE_* var, then pin .env values.
    foreach ($entry in [Environment]::GetEnvironmentVariables("Process").GetEnumerator()) {
        if ($entry.Key -like "AIRFARE_*") {
            Remove-Item -Path "Env:$($entry.Key)" -ErrorAction SilentlyContinue
        }
    }
    foreach ($key in $envSettings.Keys) {
        if ($key -like "AIRFARE_*") {
            Set-Item -Path "Env:$key" -Value $envSettings[$key]
        }
    }
    Write-ServiceLog "Environment sanitized: $($envSettings.Count) .env values pinned, ambient AIRFARE_* scrubbed."

    $hostAddr = if ($envSettings["AIRFARE_HOST"]) { $envSettings["AIRFARE_HOST"] } else { "0.0.0.0" }
    $port = if ($envSettings["AIRFARE_PORT"]) { [int]$envSettings["AIRFARE_PORT"] } else { $CanonicalPort }
    if ($port -ne $CanonicalPort) {
        throw "PORT policy (3389 only): AIRFARE_PORT=$port is refused. Set AIRFARE_PORT=$CanonicalPort (ADR 003 / PORT_3389_ONLY)."
    }
    $baseUrl = "http://127.0.0.1:$port"

    $dbHost = "127.0.0.1"
    $dbPort = 1433
    $dbUrl = [string]$envSettings["AIRFARE_DATABASE_URL"]
    if ($dbUrl -match "@([^:/]+)(:(\d+))?") {
        $dbHost = $Matches[1]
        if ($Matches[3]) { $dbPort = [int]$Matches[3] }
    }

    Write-ServiceLog "Waiting for SQL Server $dbHost`:$dbPort."
    $sqlReady = $false
    for ($attempt = 1; $attempt -le 90; $attempt++) {
        if (Test-TcpPort -Server $dbHost -Port $dbPort) {
            $sqlReady = $true
            break
        }
        Start-Sleep -Seconds 2
    }
    if (-not $sqlReady) {
        throw "SQL Server $dbHost`:$dbPort was not reachable after startup wait."
    }
    Write-ServiceLog "SQL Server is reachable."

    # WhatsApp depends on Evolution (:8080). After reboot the Node process is often
    # hung or missing - recycle/start it before bringing up the API.
    # Also register "ATLAS Evolution 8080" so adopt trees survive reboot without WinSW.
    $evoScript = Join-Path $Root "start-evolution.ps1"
    if (Test-Path -LiteralPath $evoScript) {
        Write-ServiceLog "Ensuring Evolution WhatsApp API (:8080)."
        try {
            & $evoScript
            Write-ServiceLog "Evolution ensure finished (exit $LASTEXITCODE)."
        } catch {
            Write-ServiceLog "Evolution ensure failed (continuing API start): $($_.Exception.Message)"
        }
    } else {
        Write-ServiceLog "start-evolution.ps1 not found - WhatsApp may be offline until Evolution is started manually."
    }

    # Local AI (Ollama :11434) — optional companion for Help / Insights on adopt trees.
    $ollamaWanted = $true
    $ollamaFlag = [string]$envSettings["AIRFARE_AI_OLLAMA_ENABLED"]
    if ($ollamaFlag -and ($ollamaFlag.ToLower() -eq "false" -or $ollamaFlag -eq "0")) {
        $ollamaWanted = $false
    }
    if ($ollamaWanted) {
        if (Test-TcpPort -Server "127.0.0.1" -Port 11434) {
            Write-ServiceLog "Local AI (Ollama) already listening on :11434."
        } else {
            $ollamaExe = $null
            foreach ($cand in @(
                (Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"),
                (Join-Path $env:ProgramFiles "Ollama\ollama.exe"),
                (Join-Path $Root "ollama\ollama.exe")
            )) {
                if ($cand -and (Test-Path -LiteralPath $cand)) { $ollamaExe = $cand; break }
            }
            if ($ollamaExe) {
                Write-ServiceLog "Starting Local AI (Ollama) from $ollamaExe."
                try {
                    $env:OLLAMA_HOST = "127.0.0.1:11434"
                    Start-Process -FilePath $ollamaExe -ArgumentList "serve" -WindowStyle Hidden
                    for ($oi = 1; $oi -le 15; $oi++) {
                        if (Test-TcpPort -Server "127.0.0.1" -Port 11434) { break }
                        Start-Sleep -Seconds 1
                    }
                    if (Test-TcpPort -Server "127.0.0.1" -Port 11434) {
                        Write-ServiceLog "Local AI (Ollama) is reachable on :11434."
                    } else {
                        Write-ServiceLog "WARN: Ollama started but :11434 not ready yet."
                    }
                } catch {
                    Write-ServiceLog "Ollama start failed (continuing): $($_.Exception.Message)"
                }
            } else {
                Write-ServiceLog "Ollama binary not found - Local AI stays off until installed (Setup-LocalOllama.ps1)."
            }
        }
    }

    if (Test-ApiLive -BaseUrl $baseUrl) {
        # Prefer a clean restart when an unexpected process owns the port.
        $listeners = @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
        $ownedByVenv = $false
        foreach ($listener in $listeners) {
            $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)" -ErrorAction SilentlyContinue
            if ($proc -and $proc.ExecutablePath -and ($proc.ExecutablePath -like "*\.venv\Scripts\python.exe*" -or $proc.CommandLine -like "*\.venv\Scripts\python.exe*")) {
                $ownedByVenv = $true
            }
            if ($proc -and $proc.CommandLine -and ($proc.CommandLine -match "airfare_management\.api\.main")) {
                $ownedByVenv = $true
            }
        }
        # Probe PDF layout from source on disk. Missing V3 marker => recycle.
        $env:PYTHONPATH = Join-Path $Root "src"
        $probeScript = Join-Path $Root "scripts\probe_pdf_layout_v3.py"
        $probeOut = & $Python $probeScript 2>&1 | Out-String
        $probeText = $probeOut.Trim()
        Write-ServiceLog "PDF layout probe: $probeText"
        $marker = Join-Path $Root "var\api_pdf_layout.txt"
        $liveOk = $false
        if (Test-Path -LiteralPath $marker) {
            $mark = Get-Content -LiteralPath $marker -Raw -ErrorAction SilentlyContinue
            if ($mark -match "V3-ONELINE-DATE") { $liveOk = $true }
        }
        if ($ownedByVenv -and $liveOk) {
            Write-ServiceLog "HCM Airfare API is already live on port $port (V3 marker present)."
            exit 0
        }
        Write-ServiceLog "API live but needs recycle (ownedByVenv=$ownedByVenv liveOk=$liveOk) - clearing :$port tree."
        $cleared = Clear-PortListeners -Port $port -Log { param($m) Write-ServiceLog $m }
        if (-not $cleared) {
            throw "Port $port still locked after recycle kill. Refuse dual-bind / 3390 sidecar (PORT_3389_ONLY). Free the port manually, then retry."
        }
    }

    $leftover = Get-ListenPids -Port $port
    if ($leftover.Count -gt 0) {
        Write-ServiceLog "Clearing leftover listeners on port $port before bind."
        $cleared = Clear-PortListeners -Port $port -Log { param($m) Write-ServiceLog $m }
        if (-not $cleared) {
            throw "Port $port still locked before uvicorn start. Refuse dual-bind / 3390 sidecar (PORT_3389_ONLY)."
        }
    }

    $env:PYTHONPATH = Join-Path $Root "src"

    Write-ServiceLog "Applying Alembic migrations."
    $migrate = Invoke-Native -FilePath $Python -Arguments @("-m", "alembic", "upgrade", "head")
    if ($migrate.ExitCode -ne 0) {
        Write-ServiceLog "Alembic migration failed: $($migrate.Output)"
        throw "Alembic migration failed. See service-startup.log."
    }

    Write-ServiceLog "Ensuring reporting SQL."
    $reporting = Invoke-Native -FilePath $Python -Arguments @("scripts\apply_reporting_sql.py")
    if ($reporting.ExitCode -ne 0) {
        Write-ServiceLog "Reporting SQL apply failed (continuing): $($reporting.Output)"
    }

    Write-ServiceLog "Ensuring entitlement SQL."
    $entitlement = Invoke-Native -FilePath $Python -Arguments @("scripts\apply_entitlement_sql.py")
    if ($entitlement.ExitCode -ne 0) {
        Write-ServiceLog "Entitlement SQL apply failed (continuing): $($entitlement.Output)"
    }

    # Fail loud: never bind 3390 / alternate port.
    if ((Get-ListenPids -Port $port).Count -gt 0) {
        throw "Port $port still locked immediately before uvicorn. Refuse dual-bind / 3390 sidecar (PORT_3389_ONLY)."
    }

    Write-ServiceLog "Starting uvicorn $UvicornApp on $hostAddr`:$port (venv python)."
    Start-Process -FilePath $Python `
        -ArgumentList "-m", "uvicorn", $UvicornApp, "--host", $hostAddr, "--port", "$port" `
        -WorkingDirectory $Root `
        -WindowStyle Hidden `
        -RedirectStandardOutput $StdoutLog `
        -RedirectStandardError $StderrLog

    for ($attempt = 1; $attempt -le 60; $attempt++) {
        if (Test-ApiLive -BaseUrl $baseUrl) {
            $varDir = Join-Path $Root "var"
            if (-not (Test-Path $varDir)) { New-Item -ItemType Directory -Path $varDir -Force | Out-Null }
            Set-Content -LiteralPath (Join-Path $varDir "api_pdf_layout.txt") -Value "V3-ONELINE-DATE port=$port" -Encoding ASCII
            Set-Content -LiteralPath (Join-Path $varDir "api_port.txt") -Value "$port" -Encoding ASCII
            Write-ServiceLog "HCM Airfare API is live on port $port (V3 marker written)."
            exit 0
        }
        Start-Sleep -Seconds 2
    }

    throw "HCM Airfare API did not become live on port $port after launch. See $StderrLog"
} catch {
    Write-ServiceLog "ERROR: $($_.Exception.Message)"
    exit 1
} finally {
    if ($mutexHeld) {
        $startupMutex.ReleaseMutex()
    }
    $startupMutex.Dispose()
}
