# Repair Evolution API npm dependencies (official tree uses npm ci + prisma generate).
# Research: Evolution Docker / docs use npm ci; local_install runs npm install + db:generate.
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File "C:\HCM Airfare\Repair-Evolution-Dependencies.ps1"
#   powershell -ExecutionPolicy Bypass -File ".\Repair-Evolution-Dependencies.ps1" -ForceReinstall

param(
    [switch]$ForceReinstall,
    [switch]$SkipPrisma
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = $ScriptDir
if (-not (Test-Path -LiteralPath (Join-Path $Root "evolution-api\src\package.json"))) {
    $binParent = Split-Path -Parent $ScriptDir
    $installParent = Split-Path -Parent $binParent
    foreach ($cand in @($binParent, $installParent)) {
        if ($cand -and (Test-Path -LiteralPath (Join-Path $cand "evolution-api\src\package.json"))) {
            $Root = $cand
            break
        }
    }
}

$EvoSrc = Join-Path $Root "evolution-api\src"
$LogDir = Join-Path $Root "logs"
if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }
$Log = Join-Path $LogDir "evolution-deps-repair.log"

function Write-RepairLog([string]$Message) {
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Add-Content -Path $Log -Value $line -Encoding UTF8
    Write-Host $line
}

if (-not (Test-Path -LiteralPath (Join-Path $EvoSrc "package.json"))) {
    Write-RepairLog "FAIL: evolution-api\src\package.json missing at $EvoSrc"
    Write-RepairLog "Copy the Evolution tree from the ATLAS release (evolution-api) or reinstall with WhatsApp component."
    exit 2
}

$npm = Get-Command npm -ErrorAction SilentlyContinue
if (-not $npm) {
    Write-RepairLog "FAIL: npm not on PATH. Install Node.js LTS, then re-run."
    exit 2
}
$npmCmd = Join-Path (Split-Path -Parent $npm.Source) "npm.cmd"
if (-not (Test-Path $npmCmd)) { $npmCmd = "npm.cmd" }

$nodeModules = Join-Path $EvoSrc "node_modules"
$baileys = Join-Path $nodeModules "baileys"
$tsx = Join-Path $nodeModules "tsx"
$prisma = Join-Path $nodeModules "@prisma\client"
$needInstall = $ForceReinstall -or -not (Test-Path $nodeModules) -or -not (Test-Path $baileys) -or -not (Test-Path $tsx)

Write-RepairLog "Evolution src: $EvoSrc"
Write-RepairLog "node: $(node -v)  npm: $(& $npmCmd -v)"
Write-RepairLog "node_modules=$([bool](Test-Path $nodeModules)) baileys=$([bool](Test-Path $baileys)) tsx=$([bool](Test-Path $tsx)) prisma=$([bool](Test-Path $prisma))"

Push-Location $EvoSrc
try {
    if ($needInstall) {
        if ($ForceReinstall -and (Test-Path $nodeModules)) {
            Write-RepairLog "Removing node_modules for ForceReinstall..."
            Remove-Item -LiteralPath $nodeModules -Recurse -Force -ErrorAction SilentlyContinue
        }
        $lock = Join-Path $EvoSrc "package-lock.json"
        if (Test-Path $lock) {
            Write-RepairLog "Running npm ci (lockfile present)..."
            & $npmCmd ci --no-fund --no-audit 2>&1 | Tee-Object -FilePath $Log -Append
            if ($LASTEXITCODE -ne 0) {
                Write-RepairLog "npm ci failed (exit $LASTEXITCODE) - falling back to npm install..."
                & $npmCmd install --no-fund --no-audit 2>&1 | Tee-Object -FilePath $Log -Append
            }
        } else {
            Write-RepairLog "Running npm install (no package-lock.json)..."
            & $npmCmd install --no-fund --no-audit 2>&1 | Tee-Object -FilePath $Log -Append
        }
        if ($LASTEXITCODE -ne 0) {
            Write-RepairLog "FAIL: npm install exit $LASTEXITCODE - see $Log"
            exit 1
        }
    } else {
        Write-RepairLog "Dependencies look present - skip npm install (use -ForceReinstall to redo)."
    }

    if (-not $SkipPrisma) {
        Write-RepairLog "Running npm run db:generate..."
        & $npmCmd run db:generate 2>&1 | Tee-Object -FilePath $Log -Append
        if ($LASTEXITCODE -ne 0) {
            Write-RepairLog "WARN: db:generate exit $LASTEXITCODE (Evolution may still start if client already generated)."
        }
    }
} finally {
    Pop-Location
}

$okBaileys = Test-Path (Join-Path $EvoSrc "node_modules\baileys")
$okTsx = Test-Path (Join-Path $EvoSrc "node_modules\tsx")
if (-not ($okBaileys -and $okTsx)) {
    Write-RepairLog "FAIL: after repair still missing baileys=$okBaileys tsx=$okTsx"
    exit 1
}

Write-RepairLog "OK: Evolution dependencies ready. Next: start-evolution.ps1"
exit 0
