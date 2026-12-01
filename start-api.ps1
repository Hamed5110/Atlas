# Thin wrapper for docs/ADR that cite start-api.ps1.
# Canonical implementation: start-service.ps1 (venv python + airfare_management.api.main:app on :3389).
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
& (Join-Path $Root "start-service.ps1")
exit $LASTEXITCODE
