<#
.SYNOPSIS
  TrueMode smart installer: full rebuild + offline package with ALL core dependencies.

.DESCRIPTION
  1) Sync latest atlas-next UI into HCM web_dist (optional skip)
  2) build.ps1 — stage allowlisted app, embed Python+lock, probe, Inno EXE
  3) package-local.ps1 — EXE + offline prereqs\ (VC++, ODBC, Node, PostgreSQL, …)
  4) Rename/copy into release\ATLAS-HCM-TrueMode-<Version>\

.EXAMPLE
  .\Build-TrueMode.ps1 -Version 3.0.24
  .\Build-TrueMode.ps1 -Version 3.0.24 -IncludeOllama
  .\Build-TrueMode.ps1 -Version 3.0.24 -SkipFrontend   # use already-deployed web_dist
#>
[CmdletBinding()]
param(
    [string]$Version = "3.0.24",
    [string]$BackendRoot = "C:\HCM Airfare",
    [string]$FrontendRoot = "",
    [switch]$SkipFrontend,
    [switch]$SkipWhatsApp,
    [switch]$IncludeOllama,
    [switch]$IncludeDocker,
    [switch]$StageOnly
)

Set-StrictMode -Version 2
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$Root = $PSScriptRoot
$RepoRoot = (Resolve-Path (Join-Path $Root "..\..")).Path
if (-not $FrontendRoot) { $FrontendRoot = Join-Path $RepoRoot "atlas-next" }

Write-Host ""
Write-Host "╔══════════════════════════════════════════════════════════╗" -ForegroundColor Cyan
Write-Host "║  ATLAS HCM TrueMode installer  v$Version" -ForegroundColor Cyan
Write-Host "║  Smart · offline-first · all pinned dependencies         ║" -ForegroundColor Cyan
Write-Host "╚══════════════════════════════════════════════════════════╝" -ForegroundColor Cyan
Write-Host ""

# Ensure BUILD stamp / ATLAS_VERSION match installer version for fingerprint gate
$stampLine = "$Version $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
$stampPath = Join-Path $FrontendRoot "public\BUILD_STAMP.txt"
$verPath = Join-Path $FrontendRoot "public\ATLAS_VERSION.txt"
New-Item -ItemType Directory -Force (Split-Path $stampPath) | Out-Null
Set-Content -LiteralPath $stampPath -Value $stampLine -Encoding utf8
Set-Content -LiteralPath $verPath -Value $Version -Encoding utf8
Write-Host "==> Stamped frontend $stampLine"

$buildArgs = @{
    Version     = $Version
    BackendRoot = $BackendRoot
    FrontendRoot = $FrontendRoot
}
if ($SkipFrontend) { $buildArgs.SkipFrontend = $true }
if ($SkipWhatsApp) { $buildArgs.SkipWhatsApp = $true }
if ($StageOnly) { $buildArgs.StageOnly = $true }

Write-Host "==> build.ps1 (full stage + ISCC)"
& (Join-Path $Root "build.ps1") @buildArgs
if ($LASTEXITCODE -ne 0 -and $null -ne $LASTEXITCODE) {
    throw "build.ps1 failed with exit $LASTEXITCODE"
}
if ($StageOnly) {
    Write-Host "StageOnly — TrueMode package skipped." -ForegroundColor Yellow
    return
}

$exe = Join-Path $Root "build\output\ATLAS-HCM-Setup-$Version-x64.exe"
if (-not (Test-Path $exe)) { throw "Setup EXE missing: $exe" }

Write-Host "==> package-local.ps1 (offline prereqs)"
$pkgArgs = @{ Version = $Version; Destination = (Join-Path $RepoRoot "release") }
if ($IncludeOllama) { $pkgArgs.IncludeOllama = $true }
if ($IncludeDocker) { $pkgArgs.IncludeDocker = $true }
& (Join-Path $Root "package-local.ps1") @pkgArgs

$packaged = Join-Path $RepoRoot "release\ATLAS-HCM-$Version"
$trueMode = Join-Path $RepoRoot "release\ATLAS-HCM-TrueMode-$Version"
if (Test-Path $trueMode) { Remove-Item $trueMode -Recurse -Force }
if (-not (Test-Path $packaged)) { throw "package-local did not create $packaged" }
Copy-Item $packaged $trueMode -Recurse -Force

Copy-Item (Join-Path $Root "TRUEMODE.md") (Join-Path $trueMode "TRUEMODE.txt") -Force
$banner = @"
ATLAS HCM TrueMode $Version
===========================
This folder is a complete offline-capable install kit.
Keep prereqs\ next to the Setup EXE. Run as Administrator.

See INSTALL.txt and TRUEMODE.txt.
"@
[IO.File]::WriteAllText((Join-Path $trueMode "README-TRUEMODE.txt"), $banner.Replace("`n", "`r`n"), (New-Object System.Text.UTF8Encoding($false)))

# Refresh SHA256 for TrueMode folder
$lines = Get-ChildItem $trueMode -Recurse -File | Where-Object { $_.Name -ne "SHA256SUMS.txt" } | Sort-Object FullName | ForEach-Object {
    "{0}  {1}" -f (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant(), $_.FullName.Substring($trueMode.Length + 1)
}
[IO.File]::WriteAllText((Join-Path $trueMode "SHA256SUMS.txt"), (($lines -join "`r`n") + "`r`n"), (New-Object System.Text.UTF8Encoding($false)))

$size = [math]::Round(((Get-ChildItem $trueMode -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 1)
Write-Host ""
Write-Host ("TrueMode ready: {0} ({1} MB)" -f $trueMode, $size) -ForegroundColor Green
Write-Host ("Setup EXE:      {0}" -f (Join-Path $trueMode "ATLAS-HCM-Setup-$Version-x64.exe"))
