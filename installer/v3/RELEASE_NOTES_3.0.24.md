# ATLAS HCM 3.0.24 — TrueMode full installer

Smart offline-first Setup with all pinned core dependencies + today’s Time Tracking UI.

## TrueMode

- Entry: `installer\v3\Build-TrueMode.ps1`
- Docs: `installer\v3\TRUEMODE.md`
- Package: `release\ATLAS-HCM-TrueMode-3.0.24\` (EXE + `prereqs\` + INSTALL)

## App / UI (this build)

- Auto WhatsApp: 1 or 2 daily windows, **24h HH:MM** selectors, send-every minutes
- Company filters: **name only** (no code) everywhere
- Workplace tab before Calendar
- Auto countdown with seconds; MSSQL `auto_jobs_json` persistence
- Tenant scope on alert/auto endpoints; company-TZ digest day

## Dependencies (deps.json)

- Python 3.12.10 embed + hashed runtime lock  
- VC++ 2015–2022, ODBC 18, Edge, SQL Express (optional)  
- WhatsApp: Node 25.9 + PostgreSQL 17.11 (native)  
- AI: Ollama (optional `-IncludeOllama`)

## Build

```powershell
cd C:\Airfare_Allowance\installer\v3
.\Build-TrueMode.ps1 -Version 3.0.24
```
