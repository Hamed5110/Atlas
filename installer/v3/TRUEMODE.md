# ATLAS HCM — TrueMode smart installer

**TrueMode** = one offline-capable Setup EXE + verified `prereqs\` folder so a blank
Windows Server (or PC) can install **without hunting dependencies**.

Built on Inno Setup v3 (`atlas-hcm.iss` + `build.ps1` + `deps.json`).

## What TrueMode ships

| Layer | Contents |
|-------|----------|
| App | FastAPI (`C:\HCM Airfare` source allowlist) + Next.js `web_dist_next` |
| Runtime | Embedded **Python 3.12.10** + hashed `requirements-runtime.lock` (no pip on target) |
| Service | **WinSW** → `AtlasHcmApi` (and WhatsApp / Ollama when selected) |
| Core prereqs | VC++ 2015–2022 x64, **ODBC Driver 18**, Edge (PDF), optional **SQL Server 2025 Express** |
| WhatsApp | Node.js + PostgreSQL (native Evolution) or Docker opt-in |
| Local AI | Ollama archive (package with `-IncludeOllama`) |

Detection modes (smart): **clean / upgrade / repair / adopt** existing `C:\HCM Airfare`.
Uninstall **never** deletes DataDir or MSSQL databases.

## Build (developer machine)

```powershell
cd C:\Airfare_Allowance\installer\v3
.\Build-TrueMode.ps1 -Version 3.0.24
# Full offline AI media (~1.6 GB extra):
.\Build-TrueMode.ps1 -Version 3.0.24 -IncludeOllama
```

Output folder:

```
release\ATLAS-HCM-TrueMode-3.0.24\
  ATLAS-HCM-Setup-3.0.24-x64.exe
  prereqs\          (VC++, ODBC, Node, PostgreSQL, …)
  answers.example.json
  INSTALL.txt
  SHA256SUMS.txt
  TRUEMODE.txt
```

## Install on target

1. Copy the whole `ATLAS-HCM-TrueMode-<ver>\` folder (keep `prereqs` beside the EXE).
2. Run Setup **as Administrator**.
3. Choose **Full** (core + WhatsApp + AI) or **Application only**.
4. Database page: install SQL Express here, or point at an existing MSSQL instance.

Silent example: see `INSTALL.txt` inside the package.

## Research notes (TrueMode design)

- Prefer **bundled / offline-first** redistributables with SHA-256 + Authenticode checks
  (Inno download page only if a prereq file is missing).
- Ship Python as **embeddable** + preinstalled site-packages (no internet pip at install).
- Keep **MSSQL** as the system of record for ATLAS data; WhatsApp Evolution keeps its own PostgreSQL.
- Test every release on a **clean VM** — developer machines already have runtimes installed.
