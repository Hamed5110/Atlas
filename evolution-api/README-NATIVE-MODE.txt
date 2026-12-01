ATLAS WhatsApp gateway — native Evolution API (default)

Upstream: https://github.com/evolution-foundation/evolution-api
Install docs: https://docs.evolutionfoundation.com.br/en/evolution-api/install/nvm

Requirements (Windows lab):
  - Node.js 20+ (this tree tested with 25.9)
  - PostgreSQL (host). Redis is optional; this stack uses CACHE_LOCAL_ENABLED=true.

Start:
  powershell -ExecutionPolicy Bypass -File "..\start-evolution.ps1"

Docker Desktop is NOT required. Compose under installer docker\evolution is opt-in
(/WAMODE=docker) only.

Community notes (open GitHub issues as of 2026-11):
  - Baileys can show "Connected" while inbound messages stall (#2790) — restart Evolution.
  - Stream/ack stuck-open sessions (#2778) — restart instance; pin WA Web version when needed.
  - Prefer local/native restarts over "reboot Docker Desktop" recovery paths.
