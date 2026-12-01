# Chat handoff — Evolution WA never-logout

**Cursor chat id:** `dc293f6d-2acc-47b2-8ca3-fbf07399a20e`  
**Title:** Evolution WA never-logout  

Local Agent chats do **not** auto-open on another PC. Use this handoff + pulled code.

## Last state
- Production WhatsApp: **CENTRAHUB** / **97334130996**
- Heal is soft-reconnect only; logout/delete of CENTRAHUB blocked
- Rival atlas-smoke-test removed
- One QR scan still needed (session wiped before fix)
- Branches: `hcm-airfare` (backend), `cursor/atlas-hcm-ui-layout` (UI)

## On the other machine
1. Pull Atlas branches above.
2. Open workspace in Cursor (same account).
3. New Agent chat: `Continue from docs/chat-handoff/Evolution-WA-never-logout — keep 97334130996 never logging out.`
4. Better: on this PC move chat to **Cloud Agents**, then open under Agents on the other PC.

## Files
- `compaction-INDEX.md`, `segment_045.md`, `transcript-tail.jsonl` — recent context
- Full `transcript.jsonl` stays local only (too large for GitHub pack)
