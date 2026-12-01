# CRM_API — Progress Checkpoint
Saved: 2026-09-19 · **BLOCKED** — Centrahub sign-in required (human)

## WARNING — public Evolution HTTP exposure
- Require **TLS** (HTTPS) for any Centrahub Base URL that leaves the lab; plain `http://…:3300` is lab-only.
- Restrict FortiGate / router **srcaddr** (allowlist Centrahub and ops IPs only). Do **not** leave `0.0.0.0:3300` reachable from the whole internet without an IP allowlist.
- Do **not** rotate or regenerate live Evolution instance keys automatically.
- Do **not** apply destructive firewall/VIP changes without explicit human approval.

## Goal
Centrahub CRM WhatsApp via Evolution instance `CENTRAHUB`, without touching Airfare (`atlas-smoke-test`).

## Done (verified this resume)
| Item | Status | Evidence |
|------|--------|----------|
| Evolution public `http://95.84.65.62:3300/` | **PASS** | HTTP 200 · v2.3.7 · `evolution_atlas` |
| Local Evolution `http://127.0.0.1:8080/` | **PASS** | HTTP 200 · v2.3.7 |
| Windows portproxy `0.0.0.0:3300` → `127.0.0.1:8080` | **Active** | `netsh interface portproxy show v4tov4` |
| Firewall TCP 3300 | **Allowed** | Rule `CRM_API Evolution WhatsApp 3300` Enabled/Allow |
| `CENTRAHUB` connection | **open** | `GET /instance/connectionState/CENTRAHUB` via instance key · local + public |
| Instance key isolation vs Airfare | **PASS** | Same CENTRAHUB key → `atlas-smoke-test` returns **401** (local + public) |
| CENTRAHUB instance apikey file | **Present** | `%TEMP%\centrahub_instance_apikey.txt` · masked `4A97…A873` · len 36 |
| Airfare `atlas-smoke-test` | **Not modified** | No logout/delete/regenerate/restart; isolation only. Full `open` re-check needs Manager UI or global key (not used this resume). Last known: **open**. |

## Centrahub paste map (ready — not yet confirmed in CRM UI)
| Field | Value |
|-------|--------|
| Base URL | `http://95.84.65.62:3300` |
| Client ID / Instance | `CENTRAHUB` |
| Client Secret | CENTRAHUB instance apikey only (not global, not Airfare) |

Paste helper: `docs\CRM_API_CENTRAHUB_PASTE.txt`  
Centrahub login: https://co.centrahubcrm.com/in/streamline/login.do

## BLOCKED — exact next human step
1. **Sign in** to Centrahub at the login page (opened for you; password not entered by agent).
2. Go to **WhatsApp / Integration** settings.
3. Paste from `docs\CRM_API_CENTRAHUB_PASTE.txt` + instance key from `%TEMP%\centrahub_instance_apikey.txt` (or Notepad windows already opened):
   - Base URL: `http://95.84.65.62:3300`
   - Instance: `CENTRAHUB`
   - Client Secret: instance apikey only — **never** global key
4. Save → run Centrahub **Send test** → reply in chat **CRM_API** whether the WhatsApp message arrived.
5. Then provide Centrahub **inbound webhook URL** → agent runs `scripts\crm_api_set_centrahub_webhook.ps1 -WebhookUrl "..."`.

## Not done (after sign-in)
1. Paste credentials in Centrahub UI + Send test + delivery confirm.
2. Webhook set on CENTRAHUB only (script ready; needs inbound URL from user).
3. Final V&V: Airfare still open · inbound→Centrahub · reply from Centrahub.

## Scripts
- `scripts\crm_api_port_3300.ps1` — restore local 3300→8080
- `scripts\crm_api_fortigate_vip_3300.txt` — FortiGate VIP CLI (may already be live)
- `scripts\crm_api_wait_public_3300.ps1` — wait until public :3300 up
- `scripts\crm_api_set_centrahub_webhook.ps1` — set CENTRAHUB webhook only

## Standing rules
- Never open/edit/restart/logout/delete Airfare instance.
- Never put global apikey into Centrahub.
- Never regenerate CENTRAHUB (or any) instance key unless user asks.
- Keep ATLAS on `http://127.0.0.1:8080`.

## Resume note
Goal auto-resumed after user “stop here and save”. Agent re-verified Evolution + CENTRAHUB; did **not** regenerate keys; did **not** touch Airfare. Cursor browser MCP had no usable Centrahub session (login still required). Goal **not** complete.
