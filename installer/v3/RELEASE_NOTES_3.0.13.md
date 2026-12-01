# ATLAS HCM 3.0.13 — full installer

## Why this release

WhatsApp “Check ports” could recommend **5432** (PostgreSQL) when Evolution was offline —
TCP open ≠ Evolution HTTP. Official Evolution ``SERVER_PORT`` default is **8080**.

## What’s new

- **Smart Evolution port desk:** never recommend infra ports (5432 / 1433 / 6379 / 3389 / 11434…)
- **Ports used / configured** history from Evolution ``SERVER_PORT`` + Atlas ``AIRFARE_EVOLUTION_BASE_URL``
- **Listening inventory** with roles (Postgres vs Evolution vs HCM vs Ollama)
- Apply port **rejects** 5432; Use recommended defaults to **8080** when URL is wrong-infra
- Local AI brain **v23** — WA port desk + online research allowlist for Evolution docs
- Dashboard Airfare amount balance excludes Bahraini (from 3.0.12 line)
- Employee Master Focus Soft import company-name resolve + nationality catalog

## After install / upgrade

1. Open `http://127.0.0.1:3389` → **Settings → WhatsApp**.
2. **Check ports** → if diagnosis mentions PostgreSQL / 5432 → **Use recommended (8080)** → Apply.
3. **Start Evolution** / Force restart → scan QR.
4. Admin: AI Insights → train, or ``POST /v1/ai/support/train`` (brain v23).

## Ports inventory

| Port | Role | Notes |
|------|------|-------|
| **3389** | HCM API + UI | CURRENT |
| **8080** | Evolution WhatsApp HTTP | official default — use this |
| **5432** | PostgreSQL | DB only — never Evolution URL |
| 11434 | Ollama | Local AI |
| 6379 | Redis | optional |
| 1433 | MSSQL | required |
| 3355 | Legacy Node | RETIRED |
