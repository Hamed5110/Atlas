<#
.SYNOPSIS
  Permanently delete OLD items from unwanted/ quarantine only (explicit, age-gated).

.DESCRIPTION
  DATA SAFE defaults:
    - Never touches live workspace, .env, var/, attachments, MSSQL
    - Only operates under quarantine root (unwanted/)
    - Requires -ConfirmPurge
    - Only deletes entries older than -OlderThanDays (default 90)
    - Dry-run unless -ConfirmPurge is set together with -Apply

.EXAMPLE
  .\Purge-Quarantine.ps1 -OlderThanDays 90
  .\Purge-Quarantine.ps1 -OlderThanDays 90 -Apply -ConfirmPurge
#>
[CmdletBinding()]
param(
  [int] $OlderThanDays = 90,

  [string] $QuarantineRoot = "C:\Airfare_Allowance\unwanted",

  [switch] $Apply,

  [switch] $ConfirmPurge
)

$ErrorActionPreference = "Stop"
if (-not (Test-Path $QuarantineRoot)) {
  Write-Host "No quarantine folder: $QuarantineRoot"
  exit 0
}

$cutoff = (Get-Date).AddDays(-1 * [Math]::Abs($OlderThanDays))
$candidates = Get-ChildItem -Path $QuarantineRoot -Force |
  Where-Object { $_.Name -ne "README_EMERGENCY_RESTORE.txt" -and $_.Name -ne "installer-logs" } |
  Where-Object { $_.LastWriteTime -lt $cutoff }

$total = ($candidates | Measure-Object -Property Length -Sum -EA SilentlyContinue).Sum
if (-not $total) {
  $total = 0
  foreach ($c in $candidates) {
    if ($c.PSIsContainer) {
      $total += (Get-ChildItem $c.FullName -Recurse -File -EA SilentlyContinue | Measure-Object Length -Sum).Sum
    } else {
      $total += $c.Length
    }
  }
}

Write-Host "Quarantine: $QuarantineRoot"
Write-Host "Older than: $OlderThanDays days (before $cutoff)"
Write-Host ("Candidates: {0}  ~{1:N1} MB" -f $candidates.Count, ($total / 1MB))
$candidates | Select-Object -First 30 Name, LastWriteTime, Mode | Format-Table -AutoSize

if (-not $Apply) {
  Write-Host "Dry-run only. To permanently delete: -Apply -ConfirmPurge" -ForegroundColor Yellow
  exit 0
}
if (-not $ConfirmPurge) {
  Write-Host "Refusing permanent delete without -ConfirmPurge" -ForegroundColor Red
  exit 2
}

foreach ($c in $candidates) {
  if ($c.PSIsContainer) {
    Remove-Item -LiteralPath $c.FullName -Recurse -Force
  } else {
    Remove-Item -LiteralPath $c.FullName -Force
  }
  Write-Host "Purged $($c.FullName)"
}
Write-Host "Done." -ForegroundColor Green
