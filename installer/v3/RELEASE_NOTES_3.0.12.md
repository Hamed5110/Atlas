# ATLAS HCM 3.0.12 — full installer

## Why this release

Other-machine Evolution WhatsApp often failed because ATLAS pointed at the **wrong port** (default 8080) while Evolution was listening elsewhere — or upgrade **reset** `AIRFARE_EVOLUTION_BASE_URL` to 8080.

## What’s new

- **Settings → WhatsApp:** Check ports / Apply port (scans 8080–8085…, detects mismatch, writes `.env` + Evolution `SERVER_PORT`/`SERVER_URL`)
- **Installer upgrade:** preserves existing Evolution URL and all data (Inno over-install; COPY_ONLY DB backup; data dir never wiped)
- Includes 3.0.11 stack: HR Form Builder Offer/Contracts/printformat, AI brain v21, idle login 20 min, letterhead logo

## Safe upgrade (research: Inno Setup FAQ)

1. Same `AppId` → install **over** the previous version (do **not** uninstall first).
2. Data lives under the data directory (`ProgramData` / `D:\ATLAS-HCM-Data`) — not overwritten by app files.
3. `.env` secrets and `AIRFARE_EVOLUTION_BASE_URL` are kept unless you explicitly change the WhatsApp port in the wizard.
4. Services stop → new files copy → services start; DB gets COPY_ONLY backup first.

## After install / upgrade

1. Open `http://127.0.0.1:3389` → **Settings → WhatsApp**.
2. If offline: **Check ports** → **Use recommended** / **Apply port** → **Start Evolution**.
3. Scan QR when prompted.

## Ports inventory

| Port | Role | Status |
|------|------|--------|
| **3389** | HCM API + UI | CURRENT |
| **8080** | Evolution default | optional (may differ — use Check ports) |
| 3355 | Legacy Node | RETIRED |
| 11434 | Ollama | optional |
| 6379 | Redis | optional |
| 5432 | PostgreSQL | optional |
| 1433 | MSSQL | required |
