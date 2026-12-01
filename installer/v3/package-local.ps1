<#
.SYNOPSIS
  Assembles a ready-to-copy setup folder from the built EXE:

    release\ATLAS-HCM-<Version>\
      ATLAS-HCM-Setup-<Version>-x64.exe, SHA256SUMS.txt
      prereqs\            offline prerequisites (Setup uses them before downloading)
      answers.example.json  secrets template for silent installs
      INSTALL.txt

.EXAMPLE
  .\package-local.ps1 -Version 3.0.0
  .\package-local.ps1 -Version 3.0.0 -IncludeOllama     # adds the 1.6 GB Ollama archive
  .\package-local.ps1 -Version 3.0.8 -IncludeDocker     # adds Docker Desktop installer (~500 MB+)
#>
[CmdletBinding()]
param(
    [string]$Version = "3.0.24",
    [string]$Destination,
    [switch]$IncludeOllama,
    [switch]$IncludeDocker
)

Set-StrictMode -Version 2
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Destination) { $Destination = Join-Path $Root "..\..\release" }
$Cache = Join-Path $Root "build\cache"
$Exe = Join-Path $Root "build\output\ATLAS-HCM-Setup-$Version-x64.exe"
if (-not (Test-Path $Exe)) { throw "Build the installer first: .\build.ps1 -Version $Version" }
$Deps = Get-Content (Join-Path $Root "deps.json") -Raw | ConvertFrom-Json
$Out = Join-Path ([IO.Path]::GetFullPath($Destination)) "ATLAS-HCM-$Version"
$Prereqs = Join-Path $Out "prereqs"
New-Item -ItemType Directory -Force $Prereqs | Out-Null
$Utf8 = New-Object System.Text.UTF8Encoding($false)

Write-Host "==> Setup EXE"
Copy-Item $Exe $Out -Force

Write-Host "==> Offline prerequisites (hash-pinned where the URL is versioned, always signature-checked)"
foreach ($d in $Deps.runtime) {
    if ($d.id -eq "ollama" -and -not $IncludeOllama) { Write-Host "    skip  $($d.file) (use -IncludeOllama; AI models need internet anyway)"; continue }
    if ($d.id -eq "docker" -and -not $IncludeDocker) { Write-Host "    skip  $($d.file) (use -IncludeDocker; Setup can download Docker Desktop when online)"; continue }
    $cached = Join-Path $Cache $d.file
    if (-not (Test-Path $cached)) {
        New-Item -ItemType Directory -Force $Cache | Out-Null
        Write-Host "    get   $($d.url)"
        if ($d.id -eq "sqlexpress") {
            # The URL is Microsoft's bootstrapper; download-only mode writes the offline media and installs nothing.
            $boot = Join-Path $Cache "sqlexpress-bootstrapper.exe"
            $media = Join-Path $Cache "sqlexpr-media"
            Invoke-WebRequest -Uri $d.url -OutFile $boot -UseBasicParsing
            $p = Start-Process $boot -ArgumentList "/ACTION=Download", "/MEDIAPATH=`"$media`"", "/MEDIATYPE=Core", "/QUIET" -Wait -PassThru
            $found = Get-ChildItem $media -Recurse -Filter $d.file -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($p.ExitCode -ne 0 -or -not $found) { throw "SQL Server Express media download failed (exit $($p.ExitCode))" }
            Move-Item $found.FullName $cached
        } else {
            Invoke-WebRequest -Uri $d.url -OutFile $cached -UseBasicParsing
        }
    }
    if ($d.sha256) {
        $hash = (Get-FileHash $cached -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($hash -ne $d.sha256) { Remove-Item $cached -Force; throw "SHA-256 mismatch for $($d.file)" }
    }
    if ($d.signer) {
        $sig = Get-AuthenticodeSignature $cached
        if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notmatch [regex]::Escape("O=$($d.signer)")) {
            throw "$($d.file) is not validly signed by $($d.signer)"
        }
    }
    if ($d.PSObject.Properties["inner_file"] -and $d.inner_file) {
        $probeDir = Join-Path $env:TEMP ("atlas-pkg-" + [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Force $probeDir | Out-Null
        try {
            & tar.exe -xf $cached -C $probeDir $d.inner_file
            if ($LASTEXITCODE -ne 0) { throw "Cannot extract $($d.inner_file) from $($d.file)" }
            $sig = Get-AuthenticodeSignature (Join-Path $probeDir $d.inner_file)
            if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notmatch [regex]::Escape("O=$($d.inner_signer)")) {
                throw "$($d.inner_file) inside $($d.file) is not validly signed by $($d.inner_signer)"
            }
        } finally { Remove-Item $probeDir -Recurse -Force -ErrorAction SilentlyContinue }
    }
    Copy-Item $cached $Prereqs -Force
    Write-Host ("    ok    {0} ({1:N0} MB)" -f $d.file, ((Get-Item $cached).Length / 1MB))
}

Write-Host "==> answers.example.json and INSTALL.txt"
$answers = @'
{
  "_comment": "Only secrets go in this file. Every other setting is a command-line switch (see INSTALL.txt). Setup deletes this file after reading it.",
  "sql": { "user": "atlas_app", "password": "CHANGE-ME" },
  "admin": { "username": "admin", "password": "CHANGE-ME-at-least-12-chars-1" },
  "whatsapp": { "pg_superpassword": "CHANGE-ME" }
}
'@
[IO.File]::WriteAllText((Join-Path $Out "answers.example.json"), $answers, $Utf8)

$install = @"
ATLAS HCM $Version - installation
===================================

Run ATLAS-HCM-Setup-$Version-x64.exe as administrator on the target server.
Keep the "prereqs" folder next to the EXE: Setup uses those files first and
downloads only what is missing (internet is still needed for AI models).

What a "Full installation" puts on a blank computer
  - SQL Server 2025 Express (only if the computer has no SQL Server; untick it on the
    Database page to use a SQL Server on another computer instead)
  - ATLAS HCM application and API (Windows service AtlasHcmApi)
  - WhatsApp (default /WAMODE=native): Node.js + PostgreSQL + AtlasWhatsApp
    (Evolution API from github.com/evolution-foundation/evolution-api; local cache, no Redis required).
    Optional Docker: /WAMODE=docker (+ package -IncludeDocker for offline Docker Desktop EXE)
  - Local AI: Ollama (service AtlasOllama); models download after install
    (Ollama archive when packaged with -IncludeOllama)
  - Companion scripts under Program Files\ATLAS HCM\bin\companion
    (Start-Atlas-Evolution-Docker.ps1, start-evolution.ps1, …)
  - ODBC Driver 18, Visual C++ runtime, Microsoft Edge (for PDF letters) when missing

After reboot / Evolution offline
  - Docker mode: start Docker Desktop (or Start-Atlas-Evolution-Docker.ps1)
  - Native mode: Windows service AtlasWhatsApp / start-evolution.ps1
  - Remote Evolution: AIRFARE_EVOLUTION_BASE_URL + Evolution SERVER_URL aligned

What Setup detects by itself
  - New server:            full wizard (database, port, administrator, components)
  - Older ATLAS version:   backs up the database (COPY_ONLY), upgrades files, migrates
  - Same version:          re-checks and repairs; data is kept
  - Old C:\HCM Airfare:    takes it over (keeps settings, secret key and files,
                           replaces the scheduled task with a Windows service;
                           C:\HCM Airfare is not deleted)

Useful switches
  /DRYRUN                  run every check, change nothing (result in %TEMP%\ATLAS-HCM-Setup)
  /REPAIR                  re-check everything and fix what it can

Silent install (new server)
  1. Copy answers.example.json to answers.json and fill in the passwords
     (the "sql" block is only needed with /SQLAUTH=sql).
  2. Blank computer, everything included (installs SQL Server Express too):
       ATLAS-HCM-Setup-$Version-x64.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART ^
         /ANSWERS="C:\Temp\answers.json" /APIPORT=3389 /COMPONENTS="core,whatsapp,ai" ^
         /LOG="C:\Temp\atlas-setup.log"
     Existing SQL Server elsewhere:
       ... /SQLINSTALL=0 /SQLSERVER=10.0.0.5 /SQLPORT=1433 /SQLAUTH=sql /SQLUSER=atlas_app
     Other switches: /SQLINSTALL=auto|1|0 /SQLINSTANCE= /DBNAME= /DATADIR= /BIND=0.0.0.0|127.0.0.1
                     /FIREWALL=0|1 /ADMINUSER= /WAPORT=8080 /PGPORT=5432 /WAMODE=native|docker
                     /AICHAT= /AIEMBED=
  Exit code 0 = success; 100 + step number = that step failed (for example 106 = database).

Where things are
  Program:   C:\Program Files\ATLAS HCM
  Data:      D:\ATLAS-HCM-Data (or C:\ProgramData\ATLAS HCM) - settings, documents, backups, logs
  Log:       <Data>\logs\install_repair.log (and install_repair.jsonl)
  Services:  AtlasHcmApi, AtlasWhatsApp, AtlasOllama
  Start menu: ATLAS HCM, Repair ATLAS HCM, ATLAS HCM logs

Uninstall keeps the data folder and the SQL Server database (SQL Server Express,
Node.js and PostgreSQL stay installed; remove them in Apps & features if wanted).

Verify the download
  certutil -hashfile ATLAS-HCM-Setup-$Version-x64.exe SHA256   (compare with SHA256SUMS.txt)
"@
[IO.File]::WriteAllText((Join-Path $Out "INSTALL.txt"), $install.Replace("`n", "`r`n").Replace("`r`r`n", "`r`n"), $Utf8)

Write-Host "==> SHA256SUMS.txt"
$lines = Get-ChildItem $Out -Recurse -File | Where-Object { $_.Name -ne "SHA256SUMS.txt" } | Sort-Object FullName | ForEach-Object {
    "{0}  {1}" -f (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant(), $_.FullName.Substring($Out.Length + 1)
}
[IO.File]::WriteAllText((Join-Path $Out "SHA256SUMS.txt"), (($lines -join "`r`n") + "`r`n"), $Utf8)

$size = (Get-ChildItem $Out -Recurse -File | Measure-Object Length -Sum).Sum / 1MB
Write-Host ("Local setup ready: {0} ({1:N0} MB)" -f $Out, $size) -ForegroundColor Green
