# Ensure Evolution API (WhatsApp) is healthy on port 8080.
# Used by start-service.ps1 / restart-service.ps1 / scheduled task "ATLAS Evolution 8080".
# Evolution needs its own PostgreSQL; this script brings that up first when possible.
#
# Research (Evolution Docker ENTRYPOINT + docs.evolutionfoundation.com.br):
#   prefer `npm run start:prod` when dist/ exists; otherwise `npm start` (tsx).
#   SERVER_URL in evolution .env should match the URL ATLAS uses (local or remote).
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File "C:\HCM Airfare\start-evolution.ps1"
#   powershell -ExecutionPolicy Bypass -File "C:\HCM Airfare\start-evolution.ps1" -ForceRestart
#   powershell -ExecutionPolicy Bypass -File "C:\HCM Airfare\start-evolution.ps1" -RegisterStartup

param(
    [switch]$ForceRestart,
    [switch]$RegisterStartup
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
# Adopt tree: script lives next to evolution-api. Installer: bin\companion\*.ps1.
$Root = $ScriptDir
if (-not (Test-Path -LiteralPath (Join-Path $Root "evolution-api\src"))) {
    $binParent = Split-Path -Parent $ScriptDir
    $installParent = Split-Path -Parent $binParent
    foreach ($cand in @($binParent, $installParent, (Split-Path -Parent $installParent))) {
        if ($cand -and (Test-Path -LiteralPath (Join-Path $cand "evolution-api\src"))) {
            $Root = $cand
            break
        }
    }
}
$EvoSrc = Join-Path $Root "evolution-api\src"
$EvoRoot = Join-Path $Root "evolution-api"
$LogDir = Join-Path $Root "logs"
$StdoutLog = Join-Path $LogDir "evolution-out.log"
$StderrLog = Join-Path $LogDir "evolution-err.log"
$StartupLog = Join-Path $LogDir "service-startup.log"
$StatusJson = Join-Path $LogDir "evolution-status.json"
$Port = 8080
$PgPort = 5432
$HealthUrl = "http://127.0.0.1:$Port"
$TaskName = "ATLAS Evolution 8080"

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

function Write-EvoLog {
    param([string]$Message)
    $line = "[{0}] EVOLUTION: {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Add-Content -Path $StartupLog -Value $line -Encoding ASCII
    Write-Host $line
}

function Write-EvoStatus {
    param(
        [string]$State,
        [int]$ExitCode,
        [string]$Detail = "",
        [string]$StartMode = ""
    )
    $obj = [ordered]@{
        ts         = (Get-Date).ToUniversalTime().ToString("o")
        state      = $State
        exit_code  = $ExitCode
        detail     = $Detail
        start_mode = $StartMode
        port       = $Port
        health_url = $HealthUrl
        evo_src    = $EvoSrc
    }
    ($obj | ConvertTo-Json -Compress) | Set-Content -Path $StatusJson -Encoding UTF8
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

function Test-EvolutionHttp {
    try {
        $req = [System.Net.HttpWebRequest]::Create($HealthUrl)
        $req.Method = "GET"
        $req.Timeout = 4000
        $resp = $req.GetResponse()
        $code = [int]$resp.StatusCode
        $resp.Close()
        return ($code -ge 200 -and $code -lt 500)
    } catch [System.Net.WebException] {
        if ($_.Exception.Response) {
            $code = [int]$_.Exception.Response.StatusCode
            return ($code -ge 200 -and $code -lt 500)
        }
        return $false
    } catch {
        return $false
    }
}

function Ensure-WhatsAppPostgres {
    if (Test-TcpPort -Server "127.0.0.1" -Port $PgPort) {
        Write-EvoLog ("PostgreSQL already listening on port {0}." -f $PgPort)
        return $true
    }
    Write-EvoLog ("PostgreSQL not listening on port {0} - starting Windows service if present." -f $PgPort)
    $services = @(Get-Service -ErrorAction SilentlyContinue | Where-Object {
        $_.Name -match '^(postgresql|postgres)' -or $_.DisplayName -match 'PostgreSQL'
    })
    foreach ($svc in $services) {
        if ($svc.Status -ne "Running") {
            Write-EvoLog ("Starting service {0}..." -f $svc.Name)
            try { Start-Service -Name $svc.Name -ErrorAction Stop } catch {
                Write-EvoLog ("Could not start {0}: {1}" -f $svc.Name, $_.Exception.Message)
            }
        }
    }
    # Longer wait after reboot (postgres can take 60–90s on cold start).
    for ($i = 1; $i -le 45; $i++) {
        if (Test-TcpPort -Server "127.0.0.1" -Port $PgPort) {
            Write-EvoLog ("PostgreSQL is ready on port {0}." -f $PgPort)
            return $true
        }
        Start-Sleep -Seconds 2
    }
    Write-EvoLog ("WARN: PostgreSQL still not listening on port {0}. Evolution may fail to start." -f $PgPort)
    return $false
}

function Stop-EvolutionListeners {
    $listeners = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
    foreach ($listener in $listeners) {
        $procId = $listener.OwningProcess
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction SilentlyContinue
        Write-EvoLog ("Stopping PID {0} ({1})" -f $procId, $proc.Name)
        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 2
}

function Register-EvolutionStartupTask {
    $scriptPath = Join-Path $ScriptDir "start-evolution.ps1"
    if (-not (Test-Path -LiteralPath $scriptPath)) {
        $scriptPath = Join-Path $Root "start-evolution.ps1"
    }
    $arg = "-NoProfile -ExecutionPolicy Bypass -File `"$scriptPath`""
    $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arg -WorkingDirectory $Root
    $tStart = New-ScheduledTaskTrigger -AtStartup
    # Delay so PostgreSQL service can bind before Evolution (P1001 / connection refused).
    $tStart.Delay = "PT90S"
    $tLogon = New-ScheduledTaskTrigger -AtLogOn
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    try {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    } catch { }
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($tStart, $tLogon) `
        -Principal $principal -Settings $settings -Force | Out-Null
    Write-EvoLog ("Registered scheduled task '{0}' (AtStartup +90s, AtLogOn)." -f $TaskName)
}

function Resolve-NpmCmd {
    $npm = Get-Command npm -ErrorAction SilentlyContinue
    if (-not $npm) { return $null }
    $npmCmd = Join-Path (Split-Path -Parent $npm.Source) "npm.cmd"
    if (Test-Path -LiteralPath $npmCmd) { return $npmCmd }
    return "npm.cmd"
}

function Resolve-StartMode {
    param([string]$WorkDir)
    $distMain = Join-Path $WorkDir "dist\main.js"
    if (Test-Path -LiteralPath $distMain) {
        return @{ Mode = "start:prod"; Args = @("run", "start:prod") }
    }
    # Some trees keep dist under evolution-api/dist while cwd is src.
    $altDist = Join-Path $EvoRoot "dist\main.js"
    if ((Test-Path -LiteralPath $altDist) -and (Test-Path -LiteralPath (Join-Path $EvoRoot "package.json"))) {
        return @{ Mode = "start:prod-root"; Args = @("run", "start:prod"); WorkDir = $EvoRoot }
    }
    return @{ Mode = "start"; Args = @("start"); WorkDir = $WorkDir }
}

if ($RegisterStartup) {
    Register-EvolutionStartupTask
    Write-EvoStatus -State "startup_registered" -ExitCode 0 -Detail $TaskName
    exit 0
}

# Best-effort: keep reboot persistence registered (adopt / C:\HCM Airfare path).
try {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $existing) {
        Register-EvolutionStartupTask
    }
} catch {
    Write-EvoLog ("Could not ensure startup task (non-fatal): {0}" -f $_.Exception.Message)
}

if (-not (Test-Path -LiteralPath $EvoSrc)) {
    Write-EvoLog ("FAIL: Evolution source missing at {0}" -f $EvoSrc)
    Write-EvoStatus -State "missing_source" -ExitCode 2 -Detail $EvoSrc
    exit 2
}

$nodeModules = Join-Path $EvoSrc "node_modules"
$baileysMod = Join-Path $nodeModules "baileys"
$tsxMod = Join-Path $nodeModules "tsx"
$depsOk = (Test-Path -LiteralPath $nodeModules) -and (Test-Path -LiteralPath $baileysMod) -and (Test-Path -LiteralPath $tsxMod)
if (-not $depsOk) {
    Write-EvoLog "Evolution npm deps incomplete - running Repair-Evolution-Dependencies.ps1"
    $repair = Join-Path $ScriptDir "Repair-Evolution-Dependencies.ps1"
    if (-not (Test-Path -LiteralPath $repair)) {
        $repair = Join-Path $Root "Repair-Evolution-Dependencies.ps1"
    }
    if (Test-Path -LiteralPath $repair) {
        try {
            & $repair
            Write-EvoLog ("Dependency repair exit {0}" -f $LASTEXITCODE)
        } catch {
            Write-EvoLog ("Dependency repair failed: {0}" -f $_.Exception.Message)
        }
    } else {
        Write-EvoLog "Repair-Evolution-Dependencies.ps1 missing - cannot auto-install npm modules"
    }
    $depsOk = (Test-Path -LiteralPath $nodeModules) -and (Test-Path -LiteralPath $baileysMod) -and (Test-Path -LiteralPath $tsxMod)
}
if (-not $depsOk) {
    Write-EvoLog "FAIL: Evolution node_modules incomplete - run Repair-Evolution-Dependencies.ps1"
    Write-EvoStatus -State "missing_modules" -ExitCode 2 -Detail "baileys/tsx/node_modules"
    exit 2
}

$npmCmd = Resolve-NpmCmd
if (-not $npmCmd) {
    Write-EvoLog "FAIL: npm not found on PATH"
    Write-EvoStatus -State "missing_npm" -ExitCode 2
    exit 2
}

[void](Ensure-WhatsAppPostgres)

$healthy = Test-EvolutionHttp
if ($ForceRestart -or (-not $healthy)) {
    if (-not $healthy) {
        Write-EvoLog ("Evolution not responding on port {0} - recycling." -f $Port)
    } else {
        Write-EvoLog "ForceRestart requested."
    }
    Stop-EvolutionListeners

    $start = Resolve-StartMode -WorkDir $EvoSrc
    $workDir = if ($start.WorkDir) { $start.WorkDir } else { $EvoSrc }
    $argList = @("/c", "`"$npmCmd`"") + $start.Args
    # Rebuild ArgumentList as a single cmd /c string for Start-Process reliability.
    $npmArgs = ($start.Args -join " ")
    Write-EvoLog ("Starting Evolution ({0}) in {1}" -f $start.Mode, $workDir)
    Start-Process -FilePath "cmd.exe" `
        -ArgumentList "/c", "`"$npmCmd`" $npmArgs" `
        -WorkingDirectory $workDir `
        -WindowStyle Hidden `
        -RedirectStandardOutput $StdoutLog `
        -RedirectStandardError $StderrLog

    $ok = $false
    for ($i = 1; $i -le 60; $i++) {
        Start-Sleep -Seconds 2
        if (Test-EvolutionHttp) {
            $ok = $true
            break
        }
    }
    if ($ok) {
        Write-EvoLog ("Evolution is reachable on port {0}" -f $Port)
        Write-EvoStatus -State "healthy" -ExitCode 0 -StartMode $start.Mode
        exit 0
    }
    Write-EvoLog "FAIL: Evolution started but HTTP not ready - check logs\evolution-err.log"
    Write-EvoStatus -State "start_timeout" -ExitCode 1 -StartMode $start.Mode -Detail "HTTP not ready"
    exit 1
}

Write-EvoLog ("Evolution already healthy on port {0}" -f $Port)
Write-EvoStatus -State "healthy" -ExitCode 0 -Detail "already_up"
exit 0
