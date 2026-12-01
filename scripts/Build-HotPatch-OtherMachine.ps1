<#
.SYNOPSIS
  Pack a portable hot-patch for another ATLAS/HCM machine (no WiX required).

.DESCRIPTION
  Mirrors the offline WSUS-style pattern: build once here, copy media, apply there.
  Includes PORTS inventory of every port Atlas/HCM has used historically.

.PARAMETER Version
  Patch folder label (default: alloc-return-back-full-v25).

.PARAMETER HcmRoot
  Target HCM install root on THIS build machine (default C:\HCM Airfare).

.PARAMETER SkipBuild
  Skip atlas-next npm build (use existing out/).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\scripts\Build-HotPatch-OtherMachine.ps1 -Version alloc-return-back-full-v25
#>
param(
  [string]$Version = "alloc-return-back-full-v25",
  [string]$HcmRoot = "C:\HCM Airfare",
  [string]$OutputRoot = "",
  [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($OutputRoot)) {
  $OutputRoot = Join-Path $RepoRoot "artifacts"
}
$PatchDir = Join-Path $OutputRoot "patch-$Version"
$Payload = Join-Path $PatchDir "payload"
$HcmSrc = Join-Path $HcmRoot "src\airfare_management"
$WebDist = Join-Path $HcmSrc "interface\web_dist_next"
$AtlasNext = Join-Path $RepoRoot "atlas-next"

function Step([string]$m) { Write-Host "== $m" -ForegroundColor Cyan }
function Ok([string]$m) { Write-Host "OK: $m" -ForegroundColor Green }

if (Test-Path $PatchDir) { Remove-Item $PatchDir -Recurse -Force }
New-Item -ItemType Directory -Path $Payload, (Join-Path $Payload "backend"), (Join-Path $Payload "frontend") -Force | Out-Null

# --- Frontend ---
if (-not $SkipBuild) {
  Step "Build atlas-next"
  Push-Location $AtlasNext
  try {
    npm run build
    if ($LASTEXITCODE -ne 0) { throw "npm run build failed" }
  } finally { Pop-Location }
}
$OutDir = Join-Path $AtlasNext "out"
if (-not (Test-Path (Join-Path $OutDir "index.html"))) {
  throw "Missing atlas-next/out/index.html — run without -SkipBuild"
}
Step "Stage frontend → payload + live web_dist_next"
robocopy $OutDir (Join-Path $Payload "frontend") /MIR /NFL /NDL /NJH /NJS | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy frontend failed: $LASTEXITCODE" }
$script:LASTEXITCODE = 0
if (-not (Test-Path $WebDist)) { New-Item -ItemType Directory -Path $WebDist -Force | Out-Null }
robocopy $OutDir $WebDist /MIR /NFL /NDL /NJH /NJS | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy web_dist_next failed: $LASTEXITCODE" }
$script:LASTEXITCODE = 0

# --- Backend Python deltas (hot files for this patch) ---
Step "Stage backend hot files"
$backendFiles = @(
  "config.py",
  "company_ids.py",
  "ai_agent\product_knowledge.py",
  "ai_agent\knowledge_brain.py",
  "ai_agent\smart_agent.py",
  "ai_agent\local_llm.py",
  "ai_agent\planner.py",
  "ai_agent\web_research.py",
  "application\hr_lifecycle.py",
  "application\documents.py",
  "application\document_merge.py",
  "application\nationality_catalog.py",
  "application\dashboard_insights.py",
  "application\airfare_payable.py",
  "application\reporting.py",
  "application\allocation_whatsapp.py",
  "infrastructure\documents.py",
  "whatsapp\port_ops.py",
  "api\main.py",
  "api\routers\whatsapp.py",
  "api\routers\reports.py",
  "api\routers\employees.py",
  "templates\documents\lifecycle\letterhead.html",
  "templates\documents\contract\focus_base.html",
  "templates\documents\base.html"
)
foreach ($rel in $backendFiles) {
  $src = Join-Path $HcmSrc $rel
  if (-not (Test-Path $src)) { throw "Missing backend file: $src" }
  $dst = Join-Path $Payload "backend\$rel"
  $dstDir = Split-Path $dst -Parent
  if (-not (Test-Path $dstDir)) { New-Item -ItemType Directory -Path $dstDir -Force | Out-Null }
  Copy-Item $src $dst -Force
}

# Also copy FE source deltas for machines that rebuild locally
$feSources = @(
  "lib\session-idle.ts",
  "lib\api.ts",
  "lib\auth.ts",
  "lib\format.ts",
  "lib\i18n\messages.ts",
  "lib\paths.ts",
  "app\globals.css",
  "app\(app)\layout.tsx",
  "app\(app)\allocation\page.tsx",
  "app\(app)\employees\page.tsx",
  "app\(app)\reports\page.tsx",
  "app\(app)\dashboard\page.tsx",
  "app\(app)\hr-forms\page.tsx",
  "components\allocation-print-sheet.tsx",
  "components\document-studio.tsx",
  "components\document-viewer.tsx",
  "components\whatsapp-connection-panel.tsx",
  "components\dashboard\work-inbox.tsx",
  "components\dashboard\pending-ticket-tracker.tsx",
  "components\dashboard\leave-tracker.tsx",
  "tests\return-back-purpose.test.mjs"
)
$FeSrcPayload = Join-Path $Payload "atlas-next-src"
foreach ($rel in $feSources) {
  $src = Join-Path $AtlasNext $rel
  if (-not (Test-Path $src)) { Write-Warning "Skip missing FE src $rel"; continue }
  $dst = Join-Path $FeSrcPayload $rel
  $dstDir = Split-Path $dst -Parent
  if (-not (Test-Path $dstDir)) { New-Item -ItemType Directory -Path $dstDir -Force | Out-Null }
  Copy-Item $src $dst -Force
}

# --- PORTS inventory (historical + current) ---
$portsMd = @"
# ATLAS / HCM — ports used before and now

Research note: keep an inventory of listen ports when shipping offline patches
(WSUS / ConfigMgr style — know what the other machine must open or free).

| Port | Service | Status | Notes |
|------|---------|--------|-------|
| **3389** | HCM FastAPI + atlas-next static UI | **CURRENT** | Default product UI/API. ``http://127.0.0.1:3389`` |
| 8443 | HCM API (some LAN installs) | **VARIANT** | Same app; check ``api_port.txt`` / service |
| 3355 | Legacy ATLAS Node / old web_dist | **RETIRED** | Do not serve HCM UI here. Kill if still listening. |
| 3390 | Sidecar probe when 3389 held | **EPHEMERAL** | Dev/true-mode only |
| **8080** | Evolution API (WhatsApp) | **OFFICIAL** | ``SERVER_PORT`` default — ``AIRFARE_EVOLUTION_BASE_URL`` |
| **8485** | Evolution (ATLAS WinSW native) | **COMMON** | Other-machine WinSW bind; port-check must recommend this when online |
| 11434 | Ollama local AI | **OPTIONAL** | ``AIRFARE_AI_OLLAMA_BASE_URL`` |
| 6379 | Redis (cache / Celery broker) | **OPTIONAL** | Default redis DB 0–2 |
| **5432** | PostgreSQL (Evolution DB) | **NEVER HTTP** | Not Evolution API — port desk bans this |
| 1433 | Microsoft SQL Server | **REQUIRED** | ``HCM_Airfare_Management`` |
| 8530 / 8531 | WSUS (reference only) | N/A | Offline-patch analogy only |

## Firewall checklist (other machine)

1. Allow inbound **TCP 3389** (or **8443**) for LAN users if needed.
2. Allow **TCP 1433** to MSSQL (usually local).
3. WhatsApp: **8080** or **8485** local only — never point ATLAS at **5432**.
4. If Local AI: **11434** (Ollama) local only.
5. Free **3355** — legacy; should stay dark for this product.

## Verify after apply

``````powershell
Get-NetTCPConnection -State Listen |
  Where-Object { `$_.LocalPort -in 3389,8443,3355,8080,8485,11434,6379,5432,1433,3390 } |
  Select-Object LocalAddress, LocalPort, OwningProcess |
  Format-Table -AutoSize
# Then: Admin UI → WhatsApp → Check ports — must show reachable + never recommend 5432
``````
"@
Set-Content -Path (Join-Path $PatchDir "PORTS.md") -Value $portsMd -Encoding UTF8

$readme = @"
# Hot patch $Version

## What this updates (full)

- **RETURN_BACK** one-way purpose — Leave end badges on Ticket Register / Travel Summary; ESS prefill order matches backend
- **WhatsApp issue notify** — attachment flags snapshotted before upload clears File state (Ticket/Leave pack correct)
- **Employee master** — company change clears Reporting-to; searchable Reporting-to from master WhatsApp
- **Security** — ``authedFetch`` refuses cross-origin absolute URLs; report Excel/PDF role-gated; ticket PDF + report export ``enforce_company_scope``
- **A4 print** + allocation attachment merge + WhatsApp port desk (never **5432**; **8485** when WinSW Evolution online)
- Work Inbox restored above Leave Tracker; idle login 20 min

## Ports

See **PORTS.md** — includes **8485** (other-machine Evolution) and ban on **5432**.

## Apply on the other machine

1. Copy folder ``patch-$Version`` (or the ``.zip``) to the other PC (USB / share).
2. Run **as Administrator**:

``````powershell
powershell -ExecutionPolicy Bypass -File .\Apply-HotPatch.ps1 -HcmRoot "C:\HCM Airfare"
``````

3. Open the HCM UI — hard refresh (Ctrl+F5). Confirm build stamp ≥ **3.0.18**.
4. Allocation → one-way **Return back ticket** → issue with Ticket/Leave docs → WhatsApp deferred notify must include both.
5. Reports → Ticket Register Leave end shows **Return back ticket** badge; manager role cannot export Excel/PDF.
6. Admin → WhatsApp → **Check ports** — never recommend 5432.

## Rollback

``Apply-HotPatch.ps1`` keeps ``.hotpatch-backup-<timestamp>`` under HCM root. Copy those files back and restart the API task.
"@
Set-Content -Path (Join-Path $PatchDir "README.md") -Value $readme -Encoding UTF8

# Apply script for the other machine
$apply = @'
<#
.SYNOPSIS
  Apply ATLAS/HCM hot patch on this machine. Shows historical + live ports.
#>
param(
  [string]$HcmRoot = "C:\HCM Airfare",
  [switch]$SkipRestart,
  [switch]$SkipTrain
)

$ErrorActionPreference = "Stop"
$PatchRoot = $PSScriptRoot
$Payload = Join-Path $PatchRoot "payload"
$HcmSrc = Join-Path $HcmRoot "src\airfare_management"
$WebDist = Join-Path $HcmSrc "interface\web_dist_next"
$Backup = Join-Path $HcmRoot (".hotpatch-backup-" + (Get-Date -Format "yyyyMMdd-HHmmss"))

function Show-Ports {
  Write-Host ""
  Write-Host "=== PORTS USED BEFORE (inventory) ===" -ForegroundColor Yellow
  $portsDoc = Join-Path $PatchRoot "PORTS.md"
  if (Test-Path $portsDoc) { Get-Content $portsDoc | Select-Object -First 40 | ForEach-Object { Write-Host $_ } }
  Write-Host ""
  Write-Host "=== PORTS LISTENING NOW ===" -ForegroundColor Cyan
  $want = 3389,8443,3355,8080,8485,11434,6379,5432,1433,3390
  Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $want -contains $_.LocalPort } |
    Select-Object LocalAddress, LocalPort, OwningProcess |
    Sort-Object LocalPort |
    Format-Table -AutoSize | Out-String | Write-Host
  Write-Host "CURRENT product: 3389/8443 | RETIRED UI: 3355 | WA: 8080 or 8485 (never 5432) | Ollama: 11434 | MSSQL: 1433" -ForegroundColor Green
}

function Test-WaPortCheck {
  param([string]$ApiBase = "http://127.0.0.1:3389")
  Write-Host ""
  Write-Host "=== WhatsApp port-check (V&V) ===" -ForegroundColor Cyan
  $py = Join-Path $HcmRoot ".venv\Scripts\python.exe"
  if (-not (Test-Path $py)) { Write-Warning "No venv python — skip WA port-check"; return }
  $env:PYTHONPATH = Join-Path $HcmRoot "src"
  & $py -c @"
from airfare_management.config import get_settings
from urllib.request import Request, urlopen
import json
s = get_settings()
base = '$ApiBase'.rstrip('/')
body = json.dumps({'username': s.bootstrap_admin_username, 'password': s.bootstrap_admin_password}).encode()
try:
    token = json.loads(urlopen(Request(base + '/v1/auth/login', data=body, headers={'Content-Type':'application/json'}, method='POST'), timeout=20).read())['access_token']
except Exception as exc:
    print('WA_CHECK_LOGIN_FAIL', exc)
    raise SystemExit(0)
h = {'Authorization': 'Bearer ' + token}
report = json.loads(urlopen(Request(base + '/v1/admin/wa/port-check', headers=h), timeout=30).read())
cur = report.get('current') or {}
rec = report.get('recommended_port')
print('WA_CHECK diagnosis=', report.get('diagnosis'))
print('WA_CHECK current_port=', cur.get('port'), 'reachable=', cur.get('reachable'), 'infra=', cur.get('infra'))
print('WA_CHECK recommended_port=', rec, 'url=', report.get('recommended_base_url'))
print('WA_CHECK mismatch=', report.get('mismatch'), 'wrong_infra=', report.get('wrong_infra_port'))
if rec == 5432 or cur.get('infra'):
    print('WA_CHECK_FAIL infra/5432 must never be recommended')
    raise SystemExit(2)
if report.get('wrong_infra_port'):
    print('WA_CHECK_FAIL configured URL is infra port — apply recommended')
    raise SystemExit(2)
print('WA_CHECK_OK')
"@
  if ($LASTEXITCODE -eq 2) { throw "WhatsApp port-check failed V&V — see output above." }
}

Show-Ports

if (-not (Test-Path $Payload)) { throw "Missing payload\ under $PatchRoot" }
if (-not (Test-Path $HcmSrc)) { throw "HCM source not found: $HcmSrc" }

New-Item -ItemType Directory -Path $Backup -Force | Out-Null
Write-Host "Backup → $Backup" -ForegroundColor Cyan

# Backup + copy backend
Get-ChildItem (Join-Path $Payload "backend") -Recurse -File | ForEach-Object {
  $rel = $_.FullName.Substring((Join-Path $Payload "backend").Length).TrimStart('\')
  $dst = Join-Path $HcmSrc $rel
  if (Test-Path $dst) {
    $bak = Join-Path $Backup "backend\$rel"
    $bakDir = Split-Path $bak -Parent
    if (-not (Test-Path $bakDir)) { New-Item -ItemType Directory -Path $bakDir -Force | Out-Null }
    Copy-Item $dst $bak -Force
  }
  $dstDir = Split-Path $dst -Parent
  if (-not (Test-Path $dstDir)) { New-Item -ItemType Directory -Path $dstDir -Force | Out-Null }
  Copy-Item $_.FullName $dst -Force
  Write-Host "  backend $rel"
}

# Frontend static
if (-not (Test-Path $WebDist)) { New-Item -ItemType Directory -Path $WebDist -Force | Out-Null }
$fe = Join-Path $Payload "frontend"
if (Test-Path (Join-Path $WebDist "index.html")) {
  robocopy $WebDist (Join-Path $Backup "web_dist_next") /MIR /NFL /NDL /NJH /NJS | Out-Null
}
robocopy $fe $WebDist /MIR /NFL /NDL /NJH /NJS | Out-Null
if ($LASTEXITCODE -ge 8) { throw "Frontend robocopy failed: $LASTEXITCODE" }
$script:LASTEXITCODE = 0
Write-Host "  frontend → web_dist_next" -ForegroundColor Green

if (-not $SkipRestart) {
  Write-Host "Restarting HCM API on :3389 ..." -ForegroundColor Cyan
  Get-NetTCPConnection -LocalPort 3389 -State Listen -ErrorAction SilentlyContinue |
    ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
  Start-Sleep -Seconds 2
  $task = Get-ScheduledTask -TaskName "HCM Airfare API 3389" -ErrorAction SilentlyContinue
  if ($task) {
    Start-ScheduledTask -TaskName "HCM Airfare API 3389"
  } else {
    $venvPy = Join-Path $HcmRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path $venvPy)) { throw "No scheduled task and no $venvPy — start uvicorn manually." }
    $env:PYTHONPATH = Join-Path $HcmRoot "src"
    Start-Process -FilePath $venvPy -ArgumentList "-m","uvicorn","airfare_management.api.main:app","--host","0.0.0.0","--port","3389" -WorkingDirectory $HcmRoot -WindowStyle Hidden
  }
  $up = $false
  for ($i = 1; $i -le 30; $i++) {
    try {
      $h = Invoke-WebRequest -Uri "http://127.0.0.1:3389/health" -UseBasicParsing -TimeoutSec 2
      if ($h.StatusCode -eq 200) { $up = $true; break }
    } catch { Start-Sleep -Seconds 2 }
  }
  if (-not $up) { Write-Warning "API health not OK yet — check logs; files are applied." }
  else {
    Write-Host "API healthy on :3389" -ForegroundColor Green
    Test-WaPortCheck -ApiBase "http://127.0.0.1:3389"
  }
}

if (-not $SkipTrain) {
  try {
    $cfg = Join-Path $HcmRoot "src"
    $env:PYTHONPATH = $cfg
    $py = Join-Path $HcmRoot ".venv\Scripts\python.exe"
    if (Test-Path $py) {
      & $py -c @"
from airfare_management.config import get_settings
from urllib.request import Request, urlopen
import json
s = get_settings()
body = json.dumps({'username': s.bootstrap_admin_username, 'password': s.bootstrap_admin_password}).encode()
token = json.loads(urlopen(Request('http://127.0.0.1:3389/v1/auth/login', data=body, headers={'Content-Type':'application/json'}, method='POST'), timeout=20).read())['access_token']
h = {'Authorization': 'Bearer '+token, 'Content-Type':'application/json'}
train = json.loads(urlopen(Request('http://127.0.0.1:3389/v1/ai/support/train', data=b'{}', headers=h, method='POST'), timeout=120).read())
print('train', train.get('knowledge_version'), 'upserts', train.get('product_knowledge_upserts'))
seed = json.loads(urlopen(Request('http://127.0.0.1:3389/v1/hr-lifecycle/forms/seed', data=b'{}', headers=h, method='POST'), timeout=60).read())
print('forms_seeded', seed.get('seeded'), 'total', len(seed.get('forms') or []))
"@
    }
  } catch {
    Write-Warning "Train/seed skipped: $($_.Exception.Message)"
  }
}

Show-Ports
Write-Host ""
Write-Host "DONE. Open HCM UI — Ctrl+F5. Allocation merged PDF + WhatsApp port desk." -ForegroundColor Green
Write-Host "Backup: $Backup"
'@
Set-Content -Path (Join-Path $PatchDir "Apply-HotPatch.ps1") -Value $apply -Encoding UTF8

# Manifest
$manifest = [ordered]@{
  version = $Version
  builtAtUtc = (Get-Date).ToUniversalTime().ToString("o")
  knowledgeVersion = "atlas-hcm-local-brain-v25"
  uiVersion = "3.0.18"
  sessionIdleMinutes = 20
  accessTokenMinutes = 20
  currentPort = 3389
  evolutionDefaultPort = 8080
  evolutionWinswPort = 8485
  portsDocument = "PORTS.md"
  includes = @(
    "RETURN_BACK one-way purpose + leave-end badges + ESS prefill parity",
    "WA notify attachment snapshot after Ticket/Leave upload",
    "Employee company change clears Reporting-to; master WhatsApp RM",
    "Security: authedFetch same-origin; report export roles; PDF/report company scope",
    "A4 print + allocation merge pack + WhatsApp port desk (never 5432)",
    "Work Inbox above Leave Tracker; idle login 20 minutes"
  )
}
$manifest | ConvertTo-Json -Depth 5 | Set-Content (Join-Path $PatchDir "manifest.json") -Encoding UTF8

# Zip for USB / share copy
$zipPath = Join-Path $OutputRoot "patch-$Version.zip"
if (Test-Path $zipPath) { Remove-Item $zipPath -Force }
Step "Zip $zipPath"
Compress-Archive -Path $PatchDir -DestinationPath $zipPath -CompressionLevel Optimal
Ok "Zip ready: $zipPath"

# Self-extracting .exe (double-click / Run as admin on the other machine)
$exePath = Join-Path $OutputRoot "ATLAS-HCM-HotPatch-$Version-x64.exe"
$csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (Test-Path $csc) {
  Step "Build self-extracting EXE $exePath"
  $sfxWork = Join-Path $env:TEMP ("atlas-sfx-build-" + $Version)
  if (Test-Path $sfxWork) { Remove-Item $sfxWork -Recurse -Force }
  New-Item -ItemType Directory -Path $sfxWork -Force | Out-Null
  Copy-Item $zipPath (Join-Path $sfxWork "payload.zip") -Force
  $sfxCs = @'
using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;
namespace AtlasHotPatch {
  internal static class Program {
    private const string DefaultHcm = @"C:\HCM Airfare";
    private static int Main(string[] args) {
      Console.WriteLine("ATLAS HCM Hot Patch");
      Console.WriteLine("Extracting payload...");
      string stage = Path.Combine(Path.GetTempPath(), "atlas-hotpatch-" + Guid.NewGuid().ToString("N").Substring(0, 8));
      Directory.CreateDirectory(stage);
      try {
        string zipPath = Path.Combine(stage, "payload.zip");
        using (Stream src = Assembly.GetExecutingAssembly().GetManifestResourceStream("PatchZip")) {
          if (src == null) { Console.Error.WriteLine("ERROR: embedded PatchZip missing."); return 2; }
          using (FileStream fs = File.Create(zipPath)) { src.CopyTo(fs); }
        }
        ZipFile.ExtractToDirectory(zipPath, stage);
        File.Delete(zipPath);
        string apply = null;
        foreach (string f in Directory.GetFiles(stage, "Apply-HotPatch.ps1", SearchOption.AllDirectories)) { apply = f; break; }
        if (apply == null) { Console.Error.WriteLine("ERROR: Apply-HotPatch.ps1 not found."); return 3; }
        string hcm = DefaultHcm;
        var extra = new StringBuilder();
        for (int i = 0; i < args.Length; i++) {
          if ((args[i] == "-HcmRoot" || args[i] == "/HcmRoot") && i + 1 < args.Length) hcm = args[++i];
          else extra.Append(' ').Append("\"" + args[i].Replace("\"", "\\\"") + "\"");
        }
        string ps1Args = "-ExecutionPolicy Bypass -NoProfile -File \"" + apply + "\" -HcmRoot \"" + hcm + "\"" + extra;
        Console.WriteLine("Applying to: " + hcm);
        var psi = new ProcessStartInfo { FileName = "powershell.exe", Arguments = ps1Args, UseShellExecute = false, WorkingDirectory = Path.GetDirectoryName(apply) };
        using (Process p = Process.Start(psi)) {
          if (p == null) { Console.Error.WriteLine("ERROR: failed to start PowerShell."); return 4; }
          p.WaitForExit();
          Console.WriteLine("Exit code: " + p.ExitCode);
          return p.ExitCode;
        }
      } catch (Exception ex) {
        Console.Error.WriteLine("ERROR: " + ex.Message);
        return 1;
      } finally {
        try { if (Directory.Exists(stage)) Directory.Delete(stage, true); } catch { }
      }
    }
  }
}
'@
  Set-Content -Path (Join-Path $sfxWork "Sfx.cs") -Value $sfxCs -Encoding UTF8
  Push-Location $sfxWork
  try {
    & $csc /nologo /target:exe /optimize+ /out:$exePath `
      /reference:System.IO.Compression.dll `
      /reference:System.IO.Compression.FileSystem.dll `
      /resource:payload.zip,PatchZip Sfx.cs
    if ($LASTEXITCODE -ne 0) { throw "csc failed: $LASTEXITCODE" }
  } finally { Pop-Location }
  Remove-Item $sfxWork -Recurse -Force -ErrorAction SilentlyContinue
  Ok "EXE ready: $exePath"
} else {
  Write-Warning "csc.exe not found — skipped .exe SFX (zip still available)."
}

Ok "Patch ready: $PatchDir"
Write-Host "Copy the .exe (or folder/.zip) to the other machine. Run .exe as Administrator." -ForegroundColor Yellow
Write-Host "Ports inventory: $(Join-Path $PatchDir 'PORTS.md')"
