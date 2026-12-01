# ATLAS HCM — Upgrade cleanup + port conflict strategy

Assumptions: primary packaging is **Inno Setup v3** (`atlas-hcm.iss`, same `AppId`);
WiX Bundle is bootstrap-only. App ports today: **TCP 3389** (API/UI), **TCP 8080**
(Evolution WhatsApp, configurable), plus SQL **1433** / PG **5432** as deps (not app
bind ports). UDP is not used by ATLAS listeners — UDP checks are documented for
completeness only.

---

## 1. RECOMMENDED STRATEGY

### Files (primary): Inno same-`AppId` upgrade-in-place + named `[InstallDelete]` + external DataDir

**Why:** MSI Major Upgrade (`UpgradeCode` + `RemoveExistingProducts` after
`InstallFinalize`) is correct for WiX/MSI, but ATLAS already ships Inno. Same
`AppId` + `UsePreviousAppDir=yes` + `DisableDirPage=auto` is the Inno equivalent:
one uninstall log, prior install dir reused, no second ARP entry. User data lives
**outside** `{app}` so file replace never touches it. Obsolete program files are
removed by **explicit** `[InstallDelete]` trees (and future manifest-diff), never
`{app}\*`.

**Reject:** uninstall-first as the default (breaks running services mid-flight;
older builds lack `/KEEPDATA`). Use uninstall-first only when migrating from
legacy WiX (`PrepareToInstall` → `msiexec /X {ProductCode}`) — already the
**adopt** path.

**MSIX note:** clean uninstall + differential updates are excellent for Store apps;
ATLAS needs WinSW services, MSSQL, Evolution, and custom DataDir — MSIX isolation
fights that. Keep MSIX as a future optional channel, not the primary.

### Ports (primary): AtlasProbe multi-method preflight in `InitializeWizard` / Port page / silent `PrepareToInstall`

**Why:** Pascal cannot bind sockets or read `MIB_TCPTABLE_OWNER_PID` cleanly.
`AtlasProbe.exe` combines **GetExtendedTcpTable (LISTEN+PID)** + **exclusive
TcpListener bind (IPv4+IPv6)** + **PID→name/path (WMI)** + **excluded-port-range
(netsh)**. Wizard gates Next; silent mode fails with E501 before files change.
Our own process → accepted + stopped in S03; foreign process → never auto-killed.

---

## 2. FILE-SYSTEM LAYOUT

```
{autopf}\ATLAS HCM\                          ← InstallDir / {app}  (installer OWNS)
├─ runtime\python\ ...
├─ app\src\airfare_management\ ...
├─ app\migrations\  app\sql\
├─ bin\AtlasHcmApi.exe (+ .xml), AtlasProbe.exe, …
├─ evolution-api\  docker\evolution\         (component)
├─ setup\ATLAS-HCM-Setup.exe                 (repair copy)
└─ install-manifest.json                     (path+size+SHA-256)

D:\ATLAS-HCM-Data\  OR  {commonappdata}\ATLAS HCM\   ← DataDir  (installer NEVER deletes)
├─ config\.env                               (ports, SQL, JWT, Evolution URL)
├─ attachments\  documents\  backups\
└─ logs\install_repair.log  install_repair.jsonl

HKLM\SOFTWARE\ATLAS HCM                      ← State: Version, DataDir, ApiPort, BindAddress, …
HKLM\...\Uninstall\{AppId}_is1               ← Inno ARP (shared across upgrades)
```

| Path | Install | Upgrade | Uninstall |
|---|---|---|---|
| `{app}\*` program files | write | replace + named delete | delete |
| DataDir | create dirs | preserve | **keep** |
| MSSQL DB | provision | migrate | **keep** |
| Evolution PG `atlas_whatsapp` | create if WA | preserve | keep |
| Firewall rule TCP ApiPort | add | update if port changed | delete |

Wizard blocks DataDir under `{app}` (`NextButtonClick` on DataDir page).

---

## 3. OLD-FILE DETECTION & CLEANUP

**Do not** wipe `{app}` with wildcards. Precise sequence:

1. **Detect** previous install: `HKLM\SOFTWARE\ATLAS HCM\Version` + Inno uninstall key
   + legacy `C:\HCM Airfare` / task `HCM Airfare API 3389` → mode
   `clean|upgrade|repair|adopt|blocked`.
2. **S03 Stop:** `net stop` AtlasHcmApi / AtlasWhatsApp / AtlasOllama; if port owned
   by ATLAS PID → informed stop (`taskkill` our PID only).
3. **S03 Backup:** `COPY_ONLY` DB backup + config snapshot under DataDir\backups.
4. **File replace (Inno `[Files]` `ignoreversion`):** new payload overlays `{app}`.
5. **Named cleanup (`[InstallDelete]`)** — only known obsolete trees:
   ```
   {app}\runtime
   {app}\app\src
   {app}\app\migrations
   {app}\app\sql
   ```
   (recreated by the same install’s `[Files]`). Add specific filenames when a
   library is retired — never `*.*`.
6. **S04 verify-manifest:** SHA-256 of every staged file; fail → E203, do not mark Installed.
7. **Optional future:** ship previous `install-manifest.json`; delete paths present
   in old∖new (logged). Prefer Inno’s uninstall log for ARP uninstall.

**MSI analogue (if you ever WiX the core):** same UpgradeCode; new ProductCode;
`MajorUpgrade RemoveFeatures="All" Schedule="afterInstallFinalize"` so the new
product is committed before old files are removed — easier rollback than
`afterInstallInitialize`.

**`/KEEPDATA`:** default behavior (DataDir untouched). Flag is documented for
enterprise scripts; there is no silent purge.

---

## 4. PORT DETECTION & CONFLICT HANDLING

### Ports to check (configurable)

| Port | Source | Required |
|---|---|---|
| ApiPort (default 3389) | wizard / `/APIPORT=` / registry | yes |
| WaPort (default 8080) | Options / `/WAPORT=` / `.env` | if WhatsApp component |
| Bind | `0.0.0.0` or `127.0.0.1` | with ApiPort |

### Sequence

1. Range + well-known warning (3389=RDP, 8080=HTTP-alt, 1433=SQL…).
2. `netsh int ipv4|ipv6 show excludedportrange protocol=tcp` → E502 if reserved
   (Hyper-V/WSL/Docker).
3. `GetExtendedTcpTable` AF_INET + AF_INET6, `TCP_TABLE_OWNER_PID_LISTENER` → PID.
4. PID → `Win32_Process.ExecutablePath` + ProcessName (+ CommandLine for Atlas detect).
5. Classify: **ours** (`AtlasHcmApi.exe`, path `\ATLAS HCM\`, `airfare_management.api.main`)
   vs **foreign**.
6. Exclusive `TcpListener` bind on requested address + IPv6Any when binding Any.
7. Log full **PORT STATUS REPORT**; gate Next / silent PrepareToInstall.

### Limitations

| Method | Limitation |
|---|---|
| LISTEN table | Misses non-LISTEN; TIME_WAIT ≠ listen block |
| Bind test | Needs admin for some low ports; we require ≥1024 |
| WMI path | May be empty without rights → name-only |
| UDP | `Get-NetUDPEndpoint` / `GetExtendedUdpTable` — N/A for ATLAS today |
| netstat -ano | Parsing fragile; probe uses native table instead |

### User decision flow

```
Port free → continue
Port = our ATLAS → accept; S03 stops service/PID (user already informed on page)
Port = foreign → dialog:
  Yes    → Suggest free port (AtlasProbe suggest-port)
  No     → abort (user frees port externally)
  Cancel → stay on page
Never auto-kill foreign.
```

### Sample PORT STATUS REPORT (installer log + dialog)

```
PORT STATUS REPORT
  Port:     3389 / TCP / bind 0.0.0.0
  Methods:  GetExtendedTcpTable+TcpListener.bind
  Result:   E501 — Port 3389 is in use by FOREIGN process nginx.exe (PID 4242, C:\nginx\nginx.exe).
  Owner:    PID 4242 / nginx.exe
  Path:     C:\nginx\nginx.exe
```

---

## 5. INSTALLER IMPLEMENTATION

### Inno — already wired (v3)

- Detection: `code/Detection.iss` (`DetectInstallState`).
- Port page: `code/Pages.iss` `TestPort` → AtlasProbe + foreign dialog + log report.
- Stop ours: `code/Steps.iss` `StopAtlasPortOwner` in `StepStop`.
- `[InstallDelete]` + DataDir separation: `atlas-hcm.iss`.
- Silent: `PrepareToInstall` re-runs `TestPort` when not verified.

### AtlasProbe (C#) — core check

```csharp
// GetExtendedTcpTable LISTEN → PID; IsAtlasProcess → owned_by_atlas=1;
// else foreign=1 Fail E501; else TcpListener exclusive bind IPv4(+IPv6).
AtlasProbe port 3389 --bind 0.0.0.0
```

### WiX (reference only — Bundle.wxs)

```xml
<MajorUpgrade DowngradeErrorMessage="A newer version is installed."
              Schedule="afterInstallFinalize" />
<!-- Property KEEP_DATA=1; custom action must NOT RemoveFolder DataDir -->
```

Docker Desktop precedent: `REMOVEEXISTINGINSTALL=1` + keep-data style flags —
same idea as ATLAS DataDir outside InstallDir.

---

## 6. DATA & CONFIG PRESERVATION

| Artifact | Survives upgrade? | Mechanism |
|---|---|---|
| DataDir\config\.env | yes | outside `{app}`; write-config merges, preserves JWT / Evolution URL |
| ApiPort / Bind / WaPort | yes | `HKLM\SOFTWARE\ATLAS HCM` + `.env` (`AIRFARE_PORT`, `AIRFARE_EVOLUTION_BASE_URL`) |
| MSSQL DB | yes | COPY_ONLY backup then Alembic upgrade |
| Attachments / documents | yes | DataDir |
| InstallDir binaries | replaced | Inno `[Files]` |
| Firewall | rewritten | delete old ApiPort rule; add new |

Uninstaller removes `{app}` + services + firewall; **never** DataDir/DB
(message points user at path for manual delete).

---

## 7. NEW PATCH PLAN (upgrade release over installed base)

1. Bump `{#AppVersion}`; keep **same AppId** `{{6F1C2A7E-3B44-4C1E-9A57-2D9E8B0C4A11}}`.
2. Ship `ATLAS-HCM-Setup-<ver>-x64.exe`; user runs over existing install → mode=upgrade.
3. Backward compatibility with pre-keepdata / pre-port-config builds:
   - No registry ApiPort → default 3389; read legacy `.env` `AIRFARE_PORT` on adopt.
   - Legacy task deploy → **adopt** (disable task, import env, do not delete `C:\HCM Airfare`).
   - Old WiX → `msiexec /X` in PrepareToInstall (Bundle/adopt), then Inno layout.
4. Release notes must list: same AppId, do not uninstall first, WhatsApp port Check in Settings if Evolution moved.
5. Rollback: if S04–S09 fail after stop → `State=Failed`; Repair resumes; DB backup path in log; adopt re-enables legacy task (`RestoreLegacy`).

---

## 8. EDGE CASES & TEST MATRIX

| Case | Expected |
|---|---|
| Fresh install | clean; choose DataDir; port free; provision |
| Upgrade same path | upgrade; services stop; files replace; DataDir kept |
| Upgrade different path | DisableDirPage=auto hides dir on upgrade — blocked/confused path avoided |
| Upgrade with user data | attachments/env intact |
| Upgrade without DataDir key | DefaultDataDir; create |
| Failed after cleanup | State=Failed; Repair; backup in DataDir\backups |
| Port free | OK |
| Port held by our instance | owned_by_atlas; S03 stop; continue |
| Port held by foreign | E501 dialog; no kill |
| TIME_WAIT only | LISTEN empty; bind usually OK; else hint logged |
| IPv4-only vs IPv6 | bind tests both when 0.0.0.0 |
| UDP conflict | N/A (document only) |
| Insufficient rights for PID path | name/PID still shown; path may be blank |
| Silent + busy foreign port | PrepareToInstall fails; no file change |
| Dry run | `/DRYRUN` logs plan; exit without changes |

---

## 9. ENHANCEMENT CHECKLIST

| Improvement | Priority | Status |
|---|---|---|
| Log every deletion reason + port check report | P0 | done (InstallDelete + S01 report) |
| Never silent-kill foreign; stop ours after inform | P0 | done |
| DataDir outside Program Files | P0 | done |
| Rollback / Repair from Failed | P0 | done (State + Repair) |
| DB COPY_ONLY pre-upgrade backup | P0 | done |
| Port-picker / Suggest free port | P1 | done |
| Foreign-port Yes/No/Cancel dialog | P1 | done (this patch) |
| owner_path in probe | P1 | done (this patch) |
| WinSW exe recognized as ours | P1 | done (this patch) |
| WA port same preflight as ApiPort | P2 | partial (Options; harden Next gate) |
| Manifest old∖new file diff cleanup | P2 | planned |
| Disk-space check before InstallDelete | P2 | System page |
| Silent `/APIPORT=` `/KEEPDATA` enterprise flags | P1 | done / documented |
| UDP table check | P3 | N/A today |
| MSIX channel | P3 | deferred |
| Config `.env.bak` on every write | P2 | recommend keep |

---

## Verdict on the initial suggestion

> “Delete the old install files, install the new ones, save the user data, and check ports before installing.”

**Correct intent; refine to:**

1. **Check ports first** (and classify ours vs foreign).
2. **Stop our services/PID** (not foreign).
3. **Backup DataDir/DB**.
4. **Replace program files** with named obsolete deletes — **never** wipe DataDir.
5. **Verify manifest**, start, health-check; on failure → Repair/rollback path.

That is what ATLAS Inno v3 implements; this patch hardens probe ownership, logging, and the foreign-port decision UX.
