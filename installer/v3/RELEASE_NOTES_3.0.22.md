# ATLAS HCM 3.0.22 — Evolution port preserve + allocation edit pin

## WhatsApp Evolution (3.0.20 regression)

Upgrade/repair always sent wizard `whatsapp.port` default **8080**, and `write-config`
rewrote `AIRFARE_EVOLUTION_BASE_URL` even when Evolution was live on **8485**.

### Fix
- `write-config` keeps existing `AIRFARE_EVOLUTION_BASE_URL` unless `port_changed` / `force_port`.
- Installer `PrefillFromSettings` loads WhatsApp port from ATLAS `.env` (and Evolution `SERVER_PORT` when ATLAS still says 8080).
- `BuildAnswers` sets `whatsapp.port_changed` only when the operator edits the wizard port.

## Allocation Edit cards
- Settlement / Airfare entitlement pin the **issued** pot; Loan does not auto-flip.
- `settlementKpis` accepts legacy `LOAN` as `CONVERT_TO_LOAN`.

## Also in 3.0.21 lineage
- MCP runtime packages in hashed lock; S06 E304 soft-disable + migration URL-only.

## Verify
1. Upgrade host with Evolution on 8485 → `.env` URL stays `…:8485`.
2. Edit a Make-loan ticket → Loan KPI unchanged until fare/option change or Calculate.
3. `GET /v1/mcp/info` → `mounted:true` (when MCP key present).
