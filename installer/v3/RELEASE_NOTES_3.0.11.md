# ATLAS HCM 3.0.11 — full installer release notes

Built for offline / other-machine install (Inno Setup v3). Default API port **3389**.

## Included in this build

- HR Form Schema Builder: Offer Letter + Contracts + lifecycle kinds; print zones / presets / `print_include`
- Letterhead print: company logo `object-fit: contain`, CR on chrome; Focus extras zones
- Local AI knowledge **atlas-hcm-local-brain-v21** (form/print desk + settlement desk)
- Login idle **20 minutes** (`AIRFARE_ACCESS_TOKEN_MINUTES` + SPA activity gate)
- Ticket Cost / Ticket Standard / Settlement Net = Company pays (prior IQ200 work)
- WhatsApp Evolution + Local AI components (selectable)

## Ports (inventory)

| Port | Role | Status |
|------|------|--------|
| **3389** | HCM API + UI | CURRENT |
| 3355 | Legacy Node UI | RETIRED |
| 3390 | Sidecar probe | ephemeral |
| 8080 | Evolution WhatsApp | optional |
| 11434 | Ollama | optional |
| 6379 | Redis | optional |
| 5432 | PostgreSQL (Evolution) | optional |
| 1433 | MSSQL | required |

## After install

1. Open `http://127.0.0.1:3389` (or the port chosen in Setup).
2. Admin → AI Insights → train (or `POST /v1/ai/support/train`).
3. HR Form Builder → Seed defaults.
4. Idle logout: leave the app unused 20 minutes → sign-in screen.
