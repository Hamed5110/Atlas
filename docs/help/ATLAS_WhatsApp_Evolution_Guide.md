# WhatsApp in ATLAS (Evolution)

ATLAS sends approvals, letter PDFs and short attendance texts through a company WhatsApp phone.
The helper that talks to WhatsApp is **Evolution API** (version 2.x), running on the ATLAS server
on port **8080**. ATLAS itself stays on port **3389**. Evolution keeps its own connection data in
PostgreSQL; employee, ticket and message history for ATLAS stay in the ATLAS database.

This guide is written for office users and IT from how ATLAS uses Evolution, and from Evolution's
own operator notes (welcome check, instances, QR / Baileys session, database must be up first).

## Everyday use (HR / managers)

1. Open **Settings → WhatsApp**.
2. If there is no instance yet, create one.
3. Scan the **QR code** with the company WhatsApp phone (WhatsApp → Linked devices).
4. Wait until the panel shows **Connected** (not "Evolution offline").
5. Save default manager numbers (at most two) so Allocation can fill them in.
6. On a ticket or letter, use **Issue & WhatsApp**. A short text goes first, then each PDF.
   Excel and CSV are never sent on WhatsApp.

If a send fails while the panel still says Connected, ask IT to restart Evolution
(`start-evolution.ps1 -ForceRestart`). A dead phone session can still look Connected until the
helper is restarted; then scan the QR again only if the panel asks for it.

## What "Evolution offline" means

The red badge **"Evolution offline"** with text like
"not reachable at `http://127.0.0.1:8080`" means:

- ATLAS is running and configured for WhatsApp.
- The Evolution helper on that server is **not answering**.
- Common cause: the Windows server restarted and Evolution did not come back, or it started
  before its PostgreSQL database was ready.

You can still change recipient numbers on the ticket. Nothing is lost from ATLAS; the message can
be sent again after Connected returns.

Ask Help & Guide: **"Why is WhatsApp offline?"** — it checks Evolution right then and answers in
everyday words.

## Fix on the ATLAS server (IT)

Do these on the machine that hosts ATLAS (not on each user's PC):

1. Confirm **PostgreSQL** is running (Windows service such as `postgresql-x64-17`). Evolution will
   not stay up if its database is down (Evolution needs PostgreSQL; ATLAS uses SQL Server).
2. Prefer the UI: open ATLAS → **Settings → WhatsApp** as an administrator and click
   **Start Evolution on this server** (or **Force restart**). Wait until the badge is no longer
   red, then confirm Connected.
3. Or open PowerShell as administrator in `C:\HCM Airfare` (or the program folder) and run:

   `powershell -ExecutionPolicy Bypass -File .\start-evolution.ps1`

   Or run `restart-service.ps1` / `start-service.ps1`, which also starts Evolution and Local AI
   (Ollama) when installed.
4. Wait until the script says Evolution is reachable on port 8080 (about one minute).
5. Open ATLAS → **Settings → WhatsApp** and confirm **Connected**.
6. If the phone is still offline, open the QR and scan again with the company phone.
7. Resend the message from the ticket or letter.

If it still fails after a few minutes:

- Read `logs\evolution-err.log`, `logs\evolution-status.json`, and `logs\service-startup.log`.
- Confirm nothing else has taken port 8080.
- Confirm Node.js and `evolution-api\src\node_modules` are present.
- Confirm the Evolution authentication key matches what ATLAS is configured to use (IT only;
  never paste keys into chat or Help).

## After every server restart

`start-service.ps1` waits for SQL Server, **ensures Evolution**, optionally starts **Ollama**
for Local AI, then starts the ATLAS API. From 3.0.8, `start-evolution.ps1` also registers a
scheduled task **ATLAS Evolution 8080** (boot +90s, and at logon) so adopt trees keep WhatsApp
alive without relying only on the API task. You can register it once with:

`powershell -ExecutionPolicy Bypass -File .\Install-ATLAS-Evolution-Startup.ps1`

Program Files installs use the Windows service **AtlasWhatsApp** instead.

## Installer default: Docker Desktop + Evolution Compose

From ATLAS Setup **3.0.9+**, WhatsApp defaults to **`/WAMODE=docker`**:

1. Setup installs **Docker Desktop** (silent; may need a reboot / WSL 2 first start).
2. Setup writes `docker\evolution\docker-compose.yml` + `.env` and runs `docker compose up -d`.
3. ATLAS gets `AIRFARE_EVOLUTION_BASE_URL=http://127.0.0.1:<WAPORT>` (default 8080) and a matching API key.
4. After reboot, run `Start-Atlas-Evolution-Docker.ps1` (or open Docker Desktop so Compose `restart: unless-stopped` brings Evolution back).

Offline media: package with `-IncludeDocker` so `prereqs\DockerDesktopInstaller.exe` is next to Setup.

Native (no Docker) remains available: run Setup with **`/WAMODE=native`** (Node.js + PostgreSQL + WinSW `AtlasWhatsApp`), or repair with `Repair-Evolution-Dependencies.ps1` + `start-evolution.ps1`.

If Evolution already runs in Docker on **another** PC (for example host port 92 → 8080), point ATLAS at that host — see below.

## Evolution on another machine

If Evolution runs on a different host than ATLAS:

1. On the Evolution host, set `SERVER_URL` in Evolution's `.env` to the LAN/public URL ATLAS will
   call (see Evolution env docs). Keep PostgreSQL local to that host (native or Docker).
2. On the ATLAS host, set `AIRFARE_EVOLUTION_BASE_URL` to that same URL (for example
   `http://192.168.1.50:8080` or `http://192.168.1.50:92` if Docker published 92→8080), keep
   `AIRFARE_EVOLUTION_API_KEY` aligned, restart the API.
3. Open Settings → WhatsApp — the panel will show the remote URL and will not offer local Start
   when the URL is not localhost.
4. Firewall: allow the ATLAS server to reach Evolution's port. Do not expose Evolution to the
   public internet without TLS and a reverse proxy.

## Two different "offline" problems

| What you see | Meaning | What to do |
| --- | --- | --- |
| Badge **Evolution offline** / connection refused on port 8080 | Helper process not answering | Start PostgreSQL if needed, then Settings → Start Evolution (or `start-evolution.ps1`); or point `AIRFARE_EVOLUTION_BASE_URL` at another host |
| Toast **Evolution not ready — scan QR** | Helper is up, but this instance's phone session is not Connected | Settings → WhatsApp → select **your** instance → scan QR. Only one Evolution instance may use that phone number |
| Evolution answering, but phone / instance not Connected | Baileys session logged out or QR never scanned | Settings → WhatsApp → scan QR |
| Panel says Connected, sends still fail | Stale session (known Baileys/Evolution case) | `start-evolution.ps1 -ForceRestart`, then check Connected again |
| Message **queued** | Phone was offline at send time | Reconnect, then send again |

Do not look for a lab name such as `atlas-smoke-test` unless that is the instance shown in
Settings → WhatsApp. Use the instance name that ATLAS lists there (often `atlas`).

## What ATLAS never sends on WhatsApp

Spreadsheets (Excel, CSV) are blocked. Send the PDF letter or allocation slip instead.

## Asking the Help assistant

Useful questions:

- "Why is WhatsApp offline?"
- "Is the system working?" (includes a WhatsApp / Evolution check)
- "How do I reconnect WhatsApp after a server restart?"
- "لماذا واتساب غير متصل؟"
