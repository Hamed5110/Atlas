# Allocation Issue + WhatsApp PDF — Logic & Algorithm (Red Team)

Research: QuickHCM / Bayzat / ZenHR — airfare entitlement with explicit excess settlement
(self-pay / company / loan / encashment). Meta/Evolution: sendMedia with **raw base64** + fileName
(not data-URI — Evolution `isBase64` rejects `data:` prefixes → HTTP 400).

## Logic (decision rules)

| ID | Rule |
|----|------|
| A-L1 | If ticket_cost > entitlement ⇒ settlement required |
| A-L2 | If excess_option omitted ⇒ default **SELF_PAID** (industry soft-default) |
| A-L3 | ENTITLEMENT_AMOUNT forbidden when entitlement ≤ 0 |
| A-L4 | Loan / 2nd ticket in year ⇒ approval authority required |
| A-L5 | Evolution enabled ⇒ WhatsApp number(s) required on Issue |
| A-L6 | Spreadsheet MIME forbidden on WhatsApp; PDF gated |
| A-L7 | Ticket search matches **name** (EN/AR), code, route, ticket code (MSSQL LOWER LIKE) |

## Algorithm (Issue → WhatsApp PDF)

1. Preview entitlement for employee + travel date  
2. If excess → choose / auto SELF_PAID  
3. Issue → persist ticket (+ loan if CONVERT_TO_LOAN)  
4. Render A4 allocation PDF → attachment gate  
## WhatsApp on Issue / Edit

**Logic**
- Max **2** manager numbers (primary + alternate); Settings defaults; editable per ticket.
- Attachments: **1–3** documents — A4 allocation slip always when renderable; plus Ticket receipt and/or Leave settlement from MSSQL when present.
- Meta/Evolution allow **one file per message** → sequential `sendMedia` queue (same pattern as Chakra / Cloud API attachment queues).

**Algorithm**
1. Issue ticket (`defer_whatsapp` when Ticket/Leave files selected).
2. Upload Ticket + Leave settlement → MSSQL `attachments.content`.
3. `POST /v1/tickets/{id}/whatsapp-notify` → text + sendMedia×N to each of ≤2 numbers.
4. Edit + Send WhatsApp loads supporting docs already stored for the ticket.  
6. If session offline → queue text **and** media outbox; drain+send on reconnect  

## Search algorithm (Ticket register)

1. Normalize query to lowercase  
2. Client filter: employee_name, arabic_name, code, route, ticket_code, handling, notes  
3. Server `GET /v1/tickets?search=` same fields via `LOWER(col) LIKE`  

## Harness

`scripts/verify_allocation_whatsapp_redteam_vv.py`  
Evidence: `test-reports/redteam-evidence/allocation_whatsapp/ALLOCATION_WA_VV.txt`

## Operator after deploy

1. Restart HCM API (loads soft-default + PDF-after-text-fail + raw-base64 sendMedia)  
2. Settings → WhatsApp → Connected  
3. Use a **real** recipient number (test 97335000001 may 400 if not on WhatsApp)  
4. Rebuild/deploy atlas-next for search placeholder + auto SELF_PAID UI  
