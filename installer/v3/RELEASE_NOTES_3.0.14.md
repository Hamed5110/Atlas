# ATLAS HCM 3.0.14 — full installer

## Why this release

1. **Allocation “All documents (merged)”** could miss uploads when the DB `storage_key`
   pointed at a unique path that was never written on disk, or when Content-Type was wrong.
2. Other-machine WhatsApp stayed offline when ATLAS pointed at **8080** while Evolution
   WinSW listened on **8485**; port-check also crashed on Program Files `.env` permission.

## What’s new

- **Attachment merge:** write shared + unique blob paths; resolve both; sniff PDF/JPEG/PNG
  magic bytes; merge **latest** ticket document + leave settlement after the slip
- **WhatsApp send:** when uploads exist, send the **same merged PDF** as the Allocation viewer
- **Port desk:** label **8485** as ATLAS WinSW Evolution; soft-read unreadable `.env`;
  never recommend **5432**; Apply script V&V fails if infra/5432 is recommended
- Prior: Bahraini excl. dashboard, Employee Master Focus Soft import, idle 20 min, AI v23

## After install / upgrade

1. Open HCM UI → hard refresh (Ctrl+F5).
2. **Allocation** → ticket with Ticket document / Leave → **All documents (merged)** must preview.
3. **Settings → WhatsApp → Check ports**
   - Must show reachable on **8080** or **8485** (never recommend **5432**).
   - If mismatch → **Use recommended** → Apply → Start Evolution / restart service.
4. Optional: `POST /v1/ai/support/train`.

## Ports inventory

| Port | Role | Notes |
|------|------|-------|
| **3389** | HCM API + UI | CURRENT default |
| **8443** | HCM API (some LAN) | variant |
| **8080** | Evolution HTTP | official `SERVER_PORT` |
| **8485** | Evolution WinSW | common on other machine |
| **5432** | PostgreSQL | DB only — never Evolution URL |
| 11434 | Ollama | Local AI |
| 1433 | MSSQL | required |
| 3355 | Legacy Node | RETIRED |
