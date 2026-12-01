# ATLAS HCM — Smart Windows Installer (v3) Plan

Status: **implemented (phases 0–5); phase 6 needs a VM; phase 7 awaits approval**
Date: 29 Oct 2026 (plan) · 1 Nov 2026 (implementation)

### Decisions recorded (section 14)

| Question | Decision |
|---|---|
| Tool | Inno Setup **6.5+** (build machine has 6.7; `WizardStyle=modern dynamic`, download pages, `ExecAndCaptureOutput`) |
| Components | All three: core (required), WhatsApp gateway, local AI — chosen on the Components page |
| Default port | 3389 kept; the probe warns about Remote Desktop and offers "Suggest a free port" |
| Recovery model | SIMPLE for new databases |
| Settings file | `<DataDir>\config\.env` (not `atlas.env`) — the same file name the app already reads |
| WhatsApp store | Evolution API keeps its **own PostgreSQL** (`atlas_whatsapp`): Prisma supports only PostgreSQL/MySQL. Everything else ATLAS stores is in the one MSSQL database |
| Uninstall | **Never** deletes the data folder or the database (no "delete data" option) |

### What exists

| File | Purpose |
|---|---|
| `atlas-hcm.iss` | `[Setup]`, components, files, shortcuts, event functions, uninstall |
| `code/Common.iss` | `install_repair.log` / `.jsonl` writer, step wrapper, probe and setup-module runners |
| `code/Dependencies.iss` + generated `code/deps.iss` | detect, download (or `prereqs\`), SHA-256 + Authenticode check, silent install, exit-code map |
| `code/Detection.iss` | clean / upgrade / repair / adopt / blocked routing |
| `code/Pages.iss` | System check, Data folder, Database (probe-gated), Application port (probe-gated), Administrator, WhatsApp & AI |
| `code/Steps.iss` | S03–S15 pipeline, repair diagnose before/after, legacy rollback |
| `probe/AtlasProbe.cs` | port / suggest-port / sql / sql-instances / verify-signature / verify-manifest / pending-reboot |
| `service/*.xml.tpl` | WinSW templates: `AtlasHcmApi`, `AtlasWhatsApp`, `AtlasOllama` (virtual accounts) |
| `deps.json`, `payload-allowlist.json`, `build.ps1` | single source for dependencies, strict payload audit, build |
| SQL Server 2025 Express (`sqlexpress` in `deps.json`) | clean machines: Database page offers "Install SQL Server 2025 Express on this computer" (ticked when no local instance; `/SQLINSTALL=auto\|1\|0`). Default instance, TCP 1433, Windows auth, sysadmin = installing user + BUILTIN\Administrators. Offline `prereqs\SQLEXPR_x64_ENU.exe`, else Microsoft's bootstrapper downloads the media |
| `package-local.ps1` | copy-ready folder `release\ATLAS-HCM-<ver>\`: EXE, verified offline `prereqs\`, `answers.example.json`, `INSTALL.txt`, `SHA256SUMS.txt` (`-IncludeOllama` adds the 1.6 GB AI runtime) |
| `tests/AtlasProbe.Tests.ps1` | Pester (3.4-compatible) |
| `C:\HCM Airfare\src\airfare_management\setup\` | `write-config` (+ `--base-answers`), `backup`, `provision`, `grant-login`, `retire-bootstrap`, `health`, `diagnose`, `whatsapp`, `ai-models`, `serve` |
| `.github/workflows/build-installer-v3.yml` | CI build (core + AI; the gateway's `node_modules` is not in git) |

### Phase status (1 Nov 2026)

| Phase | State | Evidence |
|---|---|---|
| 0 Schema baseline | done | `0023_fresh_install_parity`; scratch DB matches production |
| 1 Runtime split | done | `requirements-runtime.lock` (hashes); the staged embedded runtime imports the full API (133 routes) |
| 2 Probe | done | Pester 21/21 |
| 3 Setup module | done | 30 unit tests; provision + grant-login idempotent on the LocalDB scratch DB (now `0024_wa_security_store`) |
| 4 Inno script | done | silent `/DRYRUN` on FocusServer: detected *adopt*, port 3389 accepted as the existing ATLAS API, exit 7, nothing changed |
| 5 Build | done | `build.ps1` → 48,466 files allowlisted, 5,058 in the manifest, `ATLAS-HCM-Setup-3.0.0-x64.exe` ≈ 155 MB; local setup folder ≈ 780 MB |
| 6 Test matrix | **open** | needs a VM / Windows Sandbox — never on FocusServer |
| 7 Retire WiX | **open** | after phase 6, with approval |

Other differences from the proposal below: the service runs
`python -m airfare_management.setup serve --env <DataDir>\config\.env` (drops ambient `AIRFARE_*`
values); .NET 4.7.2 is enough (in-box on Server 2019); Edge is installed only when neither Edge nor
Chrome exists (PDF letters use a headless browser); services run as virtual accounts
`NT SERVICE\AtlasHcmApi|AtlasWhatsApp|AtlasOllama`; with Windows authentication Setup grants that
account (or `DOMAIN\HOST$` for a remote SQL Server) `db_owner` on the ATLAS database only; upgrades
re-copy `runtime\` and `app\` wholesale after a COPY_ONLY backup; *adopt* re-enables the old
scheduled task automatically if a core step fails. `/DRYRUN` (or `ATLAS_SETUP_DRYRUN=1`) stops in
PrepareToInstall before any change.

Scope: replace the current WiX v7 bundle (`installer/bootstrapper/*`) with one compressed
`ATLAS-HCM-Setup-<version>-x64.exe` that installs the **live** system — FastAPI backend
(`C:\HCM Airfare`) + Next.js static UI (`atlas-next/out`) — on a clean or existing Windows server.

---

## 1. Why a new installer (what is wrong today)

| Finding | Evidence | Consequence |
|---|---|---|
| The release pipeline packages the **legacy Node app**, not the live one | `installer/stage/payload/server.js` (350 KB), `runtime\nodejs\...`; `Bundle.wxs` defaults `ATLASPORT=3356`, `ATLASDBNAME=Atlasairfare3356` | The shipped installer does not install the FastAPI + Next.js system that runs in production on port 3389 |
| Stray files are packaged | `installer/stage/payload` contains screenshots (`*.png`), `STEP7_*_REPORT.md`, `.github/workflows`, `.wix/extensions/*.dll`, an old `atlas-hcm-next` source tree | Violates "only this application's files" |
| Logic is spread over 4 layers | `Bundle.wxs` → `AtlasBootstrapperRunner.cs` (WinForms, 46 KB) → `deploy.ps1` (115 KB) → `Initialize-ATLAS-Database.ps1` | Hard to test, hard to repair, errors lose context between layers |
| `requirements.txt` mixes runtime and test packages | contains `pytest`, `playwright`, `PySide6` | Shipping it as-is adds ~700 MB of non-runtime code |
| Schema is created three different ways | Alembic (26 revisions), `sql/*.sql`, and `create_app()` `_ensure_*` / `checkfirst` calls in `api/main.py` | A fresh DB built by the installer may not match production unless one path is made authoritative |

What is worth keeping: the SQL TCP-port detection, SQL instance enumeration and login test in
`AtlasBootstrapperRunner.cs` (`DetectSqlTcpPort`, `GetInstalledSqlInstances`, `TestSqlLogin`,
`IsPortInUse`) — they move into the new probe helper (section 5.3).

---

## 2. Tooling decision (researched 29 Oct 2026)

| | **Inno Setup 7.1.1** (chosen) | WiX Toolset 7.0.1 (Burn) | Advanced Installer |
|---|---|---|---|
| Output | One EXE, LZMA2 solid compression | MSI + Burn EXE bundle | MSI/EXE/MSIX |
| Custom wizard with live port/SQL validation | Native Pascal Script pages, `NextButtonClick` gating | Needs a custom C# Bootstrapper Application (that is why `AtlasBootstrapperRunner.exe` exists) | GUI dialog editor + custom actions |
| Online prerequisite download | Built in: `CreateDownloadPage` / `DownloadTemporaryFile` with **SHA-256 verification**, proxy aware, redirects | Built in (`ExePackage` + `DownloadUrl` + hash) | Built in (predefined prerequisites) |
| Authoring model | Text script, code-reviewable, diffable | XML, steep MSI component model (current `.wxs` is 4.6 MB for 10k+ files) | Proprietary `.aip` project |
| Cost | Free license; commercial users are **asked** to buy a perpetual license (in-house use included) — [jrsoftware.org/isorder.php](https://jrsoftware.org/isorder.php) | Free source, but **Open Source Maintenance Fee required** for organisations ≥ US$10k revenue; v7 enforces EULA acceptance (`-acceptEula wix7`) — [docs.firegiant.com/wix/osmf](https://docs.firegiant.com/wix/osmf/) | Paid per-seat |
| Used by | VS Code, Git for Windows, Delphi | Microsoft, enterprise MSI shops | Enterprise ISVs |

**Decision: Inno Setup 7 (64-bit compiler edition).** It matches every requirement in one script
with one runtime (Pascal Script), produces a single solid-compressed EXE, and has first-class
SHA-256-verified downloads. The trade-off is no native MSI: if Group Policy MSI deployment is ever
required, Intune can still deploy the EXE as a Win32 app (`.intunewin`), and silent install is fully
supported (section 8).

Supporting choices:

| Concern | Choice | Reason |
|---|---|---|
| Python runtime | **python.org embeddable 3.12.10 amd64** + site-packages installed at **build** time | No Python needed on the target, no `pip` at install time, isolated from any other Python (PEP 773 guidance) |
| Windows service wrapper | **WinSW 2.12 x64** (pinned SHA-256) | Maintained, XML config, restart-on-failure, log rotation. NSSM has had no release since 2014 |
| Wizard-time helper | **AtlasProbe.exe** — C# compiled with the in-box .NET Framework 4.8 `csc.exe` | Runs on every Windows 10/11/Server 2019+ with no runtime install; can bind sockets, query `GetExtendedTcpTable`, use `System.Data.SqlClient`, and check Authenticode signatures — things Pascal Script cannot do cleanly |
| Install-time DB work | **`python -m airfare_management.setup`** (new module) using the shipped runtime, SQLAlchemy and pyodbc | Same code path and driver as the running app; full Python tracebacks for the log |

---

## 3. Payload — strict file scoping

The build produces `installer/v3/build/staging/` and **fails** if any file is outside the allowlist
(`payload-allowlist.json`). Expected install layout:

```
C:\Program Files\ATLAS HCM\                      (InstallDir, read-only for the service)
├─ runtime\python\                               embeddable CPython 3.12.10 + Lib\site-packages (runtime deps only)
├─ app\src\airfare_management\                   backend source (no tests, no desktop\, no __pycache__)
│  └─ interface\web_dist_next\                   Next.js static export (atlas-next/out)
├─ app\migrations\  app\alembic.ini  app\sql\     schema sources
├─ bin\AtlasHcmApi.exe (+ .xml)                  WinSW renamed + service config
├─ bin\AtlasProbe.exe                            port / SQL / signature probe
└─ install-manifest.json                         path, size, SHA-256 of every installed file

D:\ATLAS-HCM-Data\  (or C:\ProgramData\ATLAS HCM if no D:)   (DataDir, survives upgrade/uninstall)
├─ config\.env                                   ACL: SYSTEM + Administrators + service account (read) only
├─ attachments\  backups\  logs\
└─ logs\install_repair.log  install_repair.jsonl
```

Allowlist rules (enforced in `build.ps1`, step 7):

- **Included:** `*.py` under `airfare_management` except `desktop\` and `tests\`; `web_dist_next\**`;
  `migrations\versions\*.py`; `sql\*.sql`; runtime site-packages resolved from
  `requirements-runtime.lock`; WinSW; AtlasProbe.
- **Rejected (build fails):** `*.png` outside `web_dist_next`, `*.md`, `.env*` (except template),
  `.git*`, `node_modules`, `__pycache__`, `*.pyc`, `*.log`, `*.bak`, `tests\`, `server.js`,
  `PySide6`, `pytest`, `playwright`, `hypothesis`, `mypy`, `ruff`.
- **New file in backend repo:** `requirements-runtime.txt` → `requirements-runtime.lock`
  (`uv pip compile --generate-hashes --python-version 3.12`), installed with
  `pip install --only-binary=:all: --require-hashes --target ...`.

Expected size (estimate, to be confirmed by the first build): ~90–120 MB staged → **~30–40 MB setup.exe**.

---

## 4. Dependencies — smart check and online auto-install

Checked in `InitializeSetup` (before any page) and shown on the **System check** page. Every
download is HTTPS, verified, cached in `{tmp}`, and logged with URL, bytes, hash and exit code.

| # | Dependency | Detection | Source (official) | Silent command | Success exit codes |
|---|---|---|---|---|---|
| D1 | Windows 10 1809+ / Server 2019+, x64 | `GetWindowsVersionEx`, `IsX64Compatible` | — | block with message | — |
| D2 | .NET Framework 4.8 (for AtlasProbe) | `HKLM\SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full` `Release ≥ 528040` | Microsoft ndp48 web installer | `/q /norestart` | 0, 3010 |
| D3 | Visual C++ 2015–2022 x64 runtime (needed by greenlet / cryptography `.pyd`) | `HKLM\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64` `Installed=1`, `Bld ≥` pinned | `https://aka.ms/vc14/vc_redist.x64.exe` | `/install /quiet /norestart /log <path>` | 0, 1638, 3010 |
| D4 | Microsoft ODBC Driver 18 for SQL Server (≥ 18.4) | `HKLM\SOFTWARE\ODBC\ODBCINST.INI\ODBC Driver 18 for SQL Server` + `msodbcsql18.dll` version | Microsoft download page, x64 MSI (GA 18.7.1.1, Sep 2026) | `msiexec /i msodbcsql.msi /quiet /norestart IACCEPTMSODBCSQLLICENSETERMS=YES /l*v <path>` | 0, 3010 |
| D5 | SQL Server reachable (local or remote) | Probe on DB page (section 5.2) | optional: SQL Server 2022 Express bootstrapper | `/QS /ACTION=Install /FEATURES=SQLEngine /INSTANCENAME=ATLAS /TCPENABLED=1 /SECURITYMODE=SQL ...` | 0, 3010 |
| — | Redis | not required — `infrastructure/cache.py` falls back to in-process memory | not installed | — | — |

Verification rules:

- **Versioned URLs** (ODBC MSI, ndp48): pinned **SHA-256** in `deps.iss` (generated by `build.ps1`
  from `deps.json`, so updating a dependency is a one-line change).
- **Evergreen URLs** (`aka.ms/vc14/...` changes content on every VC++ release): SHA-256 cannot be
  pinned, so `AtlasProbe verify-signature <file>` runs `WinVerifyTrust` and requires a valid
  Authenticode chain with subject **Microsoft Corporation**. Anything else → error `E102`, file deleted.
- **Offline fallback:** if a `prereqs\` folder sits next to `setup.exe`, files there are used first
  (same hash/signature checks). This makes air-gapped installs possible without a second build.
- **Exit 3010 / pending reboot:** setup records `RebootRequired` in the log, finishes the app
  install, and asks to restart at the end (Inno `NeedRestart`). If a dependency **requires** reboot
  before continuing, setup registers itself in `RunOnce` with `/RESUME` and the saved answers file.
- **Exit 1618** (another MSI running): wait for the `_MSIExecute` mutex up to 5 min, then retry.

---

## 5. Smart wizard

### 5.1 Page flow

```
Welcome
 → System check        (OS, disk space, admin, pending reboot, dependency table: Present / Missing → will download)
 → Setup mode          (only if something is detected; pre-selected from detection, section 6)
 → Folders             (InstallDir; DataDir defaults to D:\ATLAS-HCM-Data when D: exists — C: is the system drive)
 → Database            (section 5.2)  — Next is disabled until the probe is green
 → Application         (section 5.3)  — Next is disabled until the probe is green
 → Administrator       (bootstrap admin username + password with strength meter; skipped on upgrade/repair)
 → Ready               (summary of every choice; passwords masked)
 → Installing          (step list S01–S12 with live status, section 7)
 → Finish              (Open ATLAS in browser · Open log folder · health result)
```

Visual design: Inno 7 `WizardStyle=modern dynamic` (follows Windows light/dark), 120 % sized
wizard, ATLAS brand header image, **port fields in large bold text with a status pill** next to each
(grey "Not tested" → green "Available" / red "In use by <process> (PID n)").

### 5.2 Database page — MSSQL port and connection

Fields: Server host (default `127.0.0.1`), Instance name (optional, drop-down filled from local
`Instance Names\SQL` registry), **MSSQL port** (default from the instance's `IPAll\TcpPort`, else
1433, `Detect` button), Authentication (**Windows — service account (recommended)** / SQL login),
Login, Password, Database name (default `HCM_Airfare_Management`), Encrypt (on) +
TrustServerCertificate (on for local, warning shown).

`Test connection` (and `Next`) runs `AtlasProbe sql --json` with a 15 s timeout and checks, in order:

| Check | Fails with | Message shown |
|---|---|---|
| Port is 1–65535 numeric | `E500` | "Enter a port between 1 and 65535" |
| TCP connect `host:port` within 3 s | `E301` | "Nothing is listening on host:port. Is SQL Server running and TCP/IP enabled?" + `Fix TCP/IP` button for local instances (enables `IPAll\TcpPort`, restarts the service — with confirmation) |
| TDS login | `E302` (18456) | "Login failed for <login>. Check user/password or switch to Windows authentication." |
| Version ≥ SQL Server 2016 (13.x) | `E306` | shows actual version |
| Permission: DB missing → `dbcreator` or `sysadmin`; DB exists → `db_owner` | `E303` | lists the missing role |
| DB exists and is **not** an ATLAS DB (non-empty, no `alembic_version` / `dbo.Employees`) | `E305` | "Database X contains other data. Choose another name." — **never seeds into a foreign DB** |
| DB exists and is ATLAS | info | "Existing ATLAS database found (schema revision r, n employees). It will be upgraded, not replaced." |

Connection string is built by the probe (never by string concatenation in Pascal) and the password
is passed through a temp file with an owner-only ACL, deleted immediately — never on a command line.

### 5.3 Application page — application port

Fields: **Application port** (default 3389), Bind address (`0.0.0.0` / `127.0.0.1`),
`Open firewall for LAN (Domain/Private profiles)` checkbox, `Suggest a free port` button.

`AtlasProbe port <n> --json` checks:

| Check | Fails with | Note |
|---|---|---|
| Range 1024–65535 | `E500` | |
| Not inside a Windows **excluded port range** (`netsh int ipv4 show excludedportrange protocol=tcp`) | `E502` | Hyper-V/WSL/Docker reserve random ranges — a common cause of "port free but bind fails" |
| Bind test on `0.0.0.0:n` and `[::]:n` (`TcpListener`, exclusive) | `E501` | |
| If busy: owning PID + process name via `GetExtendedTcpTable` | `E501` | If the owner is the existing ATLAS service (upgrade/repair) → **accepted** |
| Well-known conflict warning | warning only | 3389 = **Remote Desktop default**; 80/443 IIS; 1433 SQL; 8080 WhatsApp gateway |

Note: production uses 3389 today, which is the RDP port on a fresh Windows machine. It works on the
current server because RDP is not on 3389 there; on a new server the probe will flag it and offer
the next free port.

---

## 6. Self-detection — install state routing

Sources (read in `InitializeSetup`):

1. Inno uninstall key `HKLM\...\Uninstall\{ATLAS-HCM-AppId}_is1` (version, InstallLocation).
2. App state key `HKLM\SOFTWARE\ATLAS HCM` — `Version`, `InstallDir`, `DataDir`, `ApiPort`,
   `DbServer`, `DbPort`, `DbName`, `AuthMode`, `State` (`Installing` / `Installed` / `Failed`),
   `LastStep`, `LastError`, `LastRunId`.
3. Files: `install-manifest.json` vs disk (AtlasProbe `verify-manifest` — size + SHA-256).
4. Service `AtlasHcmApi`: exists / running / binary path.
5. **Legacy deployments:** scheduled task `HCM Airfare API 3389`, folder `C:\HCM Airfare`, old WiX
   product (UpgradeCode `9dfb0a1f-...`).

| Detected | Route | Default action |
|---|---|---|
| Nothing | **Clean install** | full wizard |
| Same version, `State=Installed`, manifest OK, service OK | **Maintenance** | Repair / Uninstall / Cancel |
| Older version | **Upgrade** | stop service → backup → replace files → migrate DB → start → health check |
| Newer version | **Blocked** | "A newer version is installed" (no downgrade) |
| `State=Installing` or `Failed`, or manifest mismatch, or service missing | **Repair** | repair resumes from `LastStep` (section 9) |
| Legacy scheduled-task deployment or old WiX product | **Adopt** | shows what was found; with consent imports port/DB settings, disables the scheduled task, uninstalls the old WiX product; **does not delete** `C:\HCM Airfare` |

---

## 7. Install steps (idempotent, each wrapped and logged)

Each step is `RunStep('S06', 'Database provisioning', @StepDatabase)` — the wrapper writes
start/end/duration, catches the exception, records `ErrorCode`, `ExitCode`, the message, and the path
of the sub-log, sets `HKLM\SOFTWARE\ATLAS HCM\LastStep`, and decides retry/abort.

| Step | What | Rollback / safety |
|---|---|---|
| S01 Preflight | admin, OS, x64, free space (Install 1 GB, Data 2 GB), pending reboot, AV/locked files | none needed |
| S02 Dependencies | download + verify + install D2–D4 (section 4) | dependencies are left installed (shared system components) |
| S03 Stop & backup *(upgrade/repair)* | stop service (wait 60 s), copy `config\`, **`BACKUP DATABASE ... COPY_ONLY`** to `DataDir\backups\pre-upgrade-<ver>-<ts>.bak` | backup path recorded for E304 recovery |
| S04 Files | `[Files]` with `ignoreversion`, `restartreplace` for locked files; Restart Manager (`CloseApplications=force`) | Inno restores replaced files on cancel |
| S05 Config | write `atlas.env` (DB URL, port, data paths); **generate JWT secret** with CryptGenRandom on first install, preserve on upgrade; set ACLs | previous file kept as `atlas.env.bak` |
| S06 Database | `python -m airfare_management.setup provision` — create DB if missing (filegrowth 256 MB, recovery model per choice), `alembic upgrade head`, `CREATE OR ALTER` reporting views/procs, seed lookups/roles, bootstrap admin (bcrypt) only if no admin exists | each Alembic revision in its own transaction; on failure → E304 with backup path |
| S07 Service | `AtlasHcmApi.exe install` (WinSW) as virtual account `NT SERVICE\AtlasHcmApi`, delayed auto-start, restart on failure (10 s / 30 s / 60 s); for Windows auth: create SQL login for the virtual account + `db_owner` | uninstall removes the service |
| S08 Firewall | `New-NetFirewallRule` "ATLAS HCM (TCP n)" Domain+Private only | removed on uninstall |
| S09 Start + health | start service; poll `GET /health/live` (60 s), then `GET /health` (DB ok) | failure → E403, log tail of service stderr captured |
| S10 State | registry `State=Installed`, version, ports; write `install-manifest.json` | — |
| S11 Shortcuts | Start menu: "ATLAS HCM" (URL), "Repair ATLAS HCM", "Collect ATLAS logs" | removed on uninstall |
| S12 Legacy cleanup *(adopt only)* | disable scheduled task `HCM Airfare API 3389`, uninstall old WiX product | reversible; `C:\HCM Airfare` untouched |

Uninstall: stops/removes the services, firewall rule and files in InstallDir. **DataDir and the
database are always kept**; removing them is a deliberate manual step.

---

## 8. Logging — `install_repair.log`

Location: `<DataDir>\logs\` (and `%TEMP%\ATLAS-HCM-Setup\` until DataDir exists; moved after S05).

- **`install_repair.log`** — human-readable, appended per run:
  `2026-10-29T12:41:07.512+03:00 | ERROR | run=7f3c | S02 | E103 | vc_redist.x64.exe exit=1603 | log=...\vcredist-20261029-124101.log`
- **`install_repair.jsonl`** — same events, one JSON object per line
  (`ts, run_id, version, mode, step, level, code, message, exit_code, sublog, traceback, attempt`)
  — this is what the repair engine parses.
- **Stack traces:** Pascal exceptions → message + step + last Win32 error (`SysErrorMessage(DLLGetLastError)`);
  Python helper → full `traceback.format_exception` written into the `traceback` field;
  AtlasProbe → `Exception.ToString()` (full .NET stack).
- **Sub-logs:** every external installer gets its own verbose log (`/log`, `/l*v`) whose path is
  recorded; Inno's own log is enabled (`SetupLogging=yes`) and copied next to `install_repair.log`.
- **Secrets:** passwords, connection strings and JWT secret are redacted (`***`) before writing —
  same `Redact()` approach as the current runner.
- Rotation: keep last 20 runs / 10 MB.

### Error catalog

| Code | Meaning | Auto-remediation (section 9) |
|---|---|---|
| E101 | Download failed (network/proxy/timeout) | retry ×3 with backoff 2 s / 8 s / 30 s; then `prereqs\` folder; then show manual link |
| E102 | Hash or signature mismatch | delete file, re-download once; never install unverified |
| E103 | Dependency installer non-zero exit | 1618 → wait for MSI mutex + retry; 1603 → parse sub-log tail, retry once; 3010 → reboot path |
| E201 | Access denied on InstallDir/DataDir | reset ACLs (`icacls /reset /T`, re-grant service SID), retry |
| E202 | File in use | stop service, Restart Manager close, `restartreplace` |
| E301/E302/E303/E305/E306 | SQL connect/login/permission/foreign DB/version | **interactive only** — reopen Database page with the error |
| E304 | Migration failed | stop; offer restore of the S03 backup (**human-confirmed**), never automatic |
| E401/E402 | Service register/start failed | re-verify manifest (re-extract corrupt files from setup), re-register service, retry |
| E403 | Health check timeout | capture last 200 lines of service stderr; re-check port owner (E501) and DB (`/health`) |
| E501/E502 | Port in use / reserved | propose next free port; rewrite config only with user consent |

---

## 9. Self-repair subroutine

Entry points: `ATLAS-HCM-Setup.exe /REPAIR` (also run automatically when detection finds
`State=Failed`/`Installing`), Start-menu "Repair ATLAS HCM", and maintenance mode "Repair".

Algorithm (`Repair.iss` + `python -m airfare_management.setup repair` for DB/service checks):

1. **Read** `install_repair.jsonl`, take the last run, find the first `ERROR` step and its code.
2. **Re-verify** everything regardless of the log: dependencies (D2–D4), manifest hashes, ACLs,
   config file parse, service registration, port owner, SQL connectivity, schema at `alembic head`,
   `/health`.
3. **Plan**: for each failed check, pick the playbook from the error catalog; show the plan
   ("3 problems found → will: re-download ODBC driver, reset folder permissions, restart service").
4. **Act**: run actions, max **3 attempts per action**, each attempt logged with `attempt=n`.
   Destructive actions (DB restore, port change, data delete) always require confirmation — also in
   silent mode they are skipped and reported, never executed.
5. **Verify**: re-run step 2; write `REPAIR OK` or `REPAIR INCOMPLETE` + remaining codes; Finish page
   shows the result and the log path.

---

## 10. Silent / unattended install

```
ATLAS-HCM-Setup-3.0.0-x64.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG="C:\Temp\atlas-setup.log" ^
  /APIPORT=3389 /SQLSERVER=127.0.0.1 /SQLPORT=1433 /SQLAUTH=windows /DBNAME=HCM_Airfare_Management ^
  /ANSWERS="C:\Temp\atlas-answers.json"
```

Secrets (SQL password, bootstrap admin password) are accepted **only** from the answers file
(deleted after reading), never as command-line switches. All wizard probes run in silent mode too;
any failure exits with a documented code (`ExitCode = 100 + step number`, details in the log).

---

## 11. Build — single compressed EXE

### 11.1 Build machine prerequisites

Inno Setup 7.1.1 x64 (`winget install --id JRSoftware.InnoSetup -e`), Python 3.12 x64 (same ABI as
the embedded runtime), Node 20+, `uv`, .NET Framework 4.8 (in-box `csc.exe`), optional `signtool`
(Windows SDK) + code-signing certificate.

### 11.2 `installer/v3/build.ps1 -Version 3.0.0 [-Sign] [-SkipFrontend]`

1. Clean `build\staging`, `build\output`.
2. Frontend: `npm ci` + `npm run build` in `atlas-next` → copy `out\` to `staging\app\src\airfare_management\interface\web_dist_next`.
3. Backend: allowlist copy of `C:\HCM Airfare\src\airfare_management`, `migrations`, `alembic.ini`, `sql`.
4. Python: download `python-3.12.10-embed-amd64.zip` (pinned SHA-256) → `staging\runtime\python`;
   edit `python312._pth` (`import site`, `..\..\app\src`); `pip install --only-binary=:all: --require-hashes -r requirements-runtime.lock --target ...\Lib\site-packages`.
5. Vendor: WinSW-x64 2.12.0 (pinned SHA-256) → `bin\AtlasHcmApi.exe`; generate `AtlasHcmApi.xml`.
6. Probe: `%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /optimize+ /platform:x64 /target:exe /out:staging\bin\AtlasProbe.exe probe\AtlasProbe.cs`.
7. **Payload audit** against `payload-allowlist.json` — fail on any unexpected file; write `install-manifest.json`.
8. Smoke test the staged runtime: `runtime\python\python.exe -c "import airfare_management.api.main, pyodbc, sqlalchemy"`.
9. Compile:

```
"C:\Program Files\Inno Setup 7\ISCC.exe" /Qp ^
  /DAppVersion=3.0.0 /DStagingDir="installer\v3\build\staging" ^
  /O"artifacts\installer-3.0.0" /F"ATLAS-HCM-Setup-3.0.0-x64" ^
  /S"atlassign=signtool.exe sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /a $f" ^
  installer\v3\atlas-hcm.iss
```

10. Sign check (`signtool verify /pa`), write `SHA256SUMS.txt` + `release-manifest.json`.

### 11.3 Compression / output flags in `[Setup]`

```ini
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=4
LZMANumFastBytes=273
DiskSpanning=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
MinVersion=10.0.17763
WizardStyle=modern dynamic
SetupLogging=yes
CloseApplications=force
RestartApplications=no
SignTool=atlassign
SignedUninstaller=yes
```

---

## 12. Source layout to create

```
installer/v3/
├─ atlas-hcm.iss               [Setup] [Files] [Dirs] [Icons] [UninstallDelete] + #include of code/*
├─ code/
│  ├─ Logging.iss              install_repair.log / .jsonl writer, RunStep wrapper, redaction
│  ├─ Detection.iss            install-state detection + routing (section 6)
│  ├─ Dependencies.iss         D1–D5 detection, CreateDownloadPage, verify, silent install, exit-code map
│  ├─ deps.iss                 GENERATED from deps.json (URLs, SHA-256, min versions)
│  ├─ PagesSystem.iss          System check + Setup mode pages
│  ├─ PagesDatabase.iss        Database page + probe gating
│  ├─ PagesApplication.iss     Application port page + probe gating
│  ├─ Steps.iss                S01–S12
│  └─ Repair.iss               repair engine (section 9)
├─ probe/AtlasProbe.cs          port, sql, verify-signature, verify-manifest, excluded-ranges (JSON out)
├─ service/AtlasHcmApi.xml.tpl  WinSW template
├─ deps.json                    dependency catalog (single place to bump versions)
├─ payload-allowlist.json
├─ build.ps1
└─ tests/
   ├─ AtlasProbe.Tests.ps1      Pester: port busy/free/reserved, SQL errors, signature ok/bad
   ├─ sandbox/clean-install.wsb Windows Sandbox: silent install on a clean image
   └─ matrix.md                 manual/VM test matrix (section 13)

C:\HCM Airfare\
├─ requirements-runtime.txt / requirements-runtime.lock   runtime-only deps (no PySide6/test tools)
└─ src\airfare_management\setup\  __init__.py, __main__.py, provision.py, repair.py, health.py
```

---

## 13. Delivery phases

| Phase | Work | Exit criteria |
|---|---|---|
| **0. Schema baseline** | Build a scratch DB from `alembic upgrade head` + `create_app()` ensure-calls; diff `sys.columns` / indexes / views / procs against `HCM_Airfare_Management` (read-only); add a catch-up Alembic revision for any gap | scratch DB == production schema (diff empty) |
| 1. Runtime split | `requirements-runtime.txt` + lock; verify the API starts from an embedded runtime in a temp folder | `/health` OK from staged runtime |
| 2. Probe | `AtlasProbe.cs` + Pester tests | all probe tests pass |
| 3. Setup module | `airfare_management.setup` provision/repair/health + unit tests (scratch DB) | provision is idempotent (run twice = no change) |
| 4. Inno script | pages, detection, dependencies, steps, logging, repair | wizard works interactively on this server **without installing** (dry-run switch `/DRYRUN`) |
| 5. Build pipeline | `build.ps1`, allowlist audit, signing, update `.github/workflows/build-release.yml` | single EXE produced in CI |
| 6. Test matrix | Windows Sandbox / VMs: clean Win11, Server 2022, offline + `prereqs\`, port taken by RDP, ODBC 17 only, wrong SQL password, foreign DB name, kill mid-install → repair, upgrade from 3.0.0 → 3.0.1, adopt legacy scheduled-task deployment | all scenarios pass; logs readable |
| 7. Retire WiX | move `installer/bootstrapper`, `installer/stage`, old scripts to `_archive` | only after phase 6 passes |

Phase 6 must run on a VM or Windows Sandbox — **never** on FocusServer itself, because the
installer stops services, writes the registry and provisions databases.

---

## 14. Decisions needed before implementation

1. **Inno Setup commercial license** — recommended (one-time, perpetual, per developer). WiX would
   also require its maintenance fee, so neither option is free for a company.
2. **Optional components in v1** — recommend *excluding* the WhatsApp gateway (Evolution API needs
   Node + its own database) and local AI (Ollama + ~3 GB models) from v1; add them as optional
   components in v1.1.
3. **Default application port** — keep 3389 for continuity (probe flags RDP conflicts), or change the
   default for new installs to a non-reserved port such as 8443.
4. **Database recovery model for new installs** — SIMPLE (no log backups needed) or FULL with a
   scheduled log-backup job created by the installer. (Production today is FULL with no log backups.)
5. **Code-signing certificate** — without one, SmartScreen warns on every download of the EXE.
