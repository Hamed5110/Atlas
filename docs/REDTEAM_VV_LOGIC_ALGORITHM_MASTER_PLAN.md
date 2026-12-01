# Red Team V&V — Logic, Algorithms & Local AI Learning

**Mode:** TRUE MODE (evidence-based, fail-closed)  
**Audience:** Operators + Local AI (Ollama / BM25 brain)  
**Orchestrator:** `scripts/verify_master_redteam_vv.py`  
**Date:** 2026-09-12

---

## Definitions (locked)

| Term | Meaning in Atlas |
|------|------------------|
| **Logic** | Structured, rational **rules** used to decide: allow / refuse / warn / escalate. Deterministic. Examples: “unsigned webhook → 401”, “CSV attachment → reject”, “prompt injection → refuse”. |
| **Algorithm** | Ordered **steps** that apply that logic to solve one problem. Examples: Issue ticket → build PDF → gate bytes → Evolution sendMedia → audit. |

Validation checks **logic** (rules hold).  
Verification checks **algorithms** (steps produce the correct artifact end-to-end).

Research anchors: Microsoft LLM red-teaming (app + model), OWASP LLM Top 10, Meta WhatsApp webhooks (signed, idempotent, 200-then-async).

---

## Scope map

| Domain | Frontend | Backend | Evidence folder |
|--------|----------|---------|-----------------|
| Offer / contract print | atlas-next Document Studio | Chromium HTML→PDF, Jinja Focus Soft | `test-reports/redteam-evidence/offer_attach/` |
| WhatsApp Evolution | Connection panel + alloc/docs notify | `/v1/admin/wa/*`, webhook, gates, outbox | WhatsApp harness stdout + Evolution `:8080` |
| Local AI / LLM | AI Insights | planner, Ollama, online research, `ai_learning_events` | AI harness + `/v1/ai/support/learning` |
| Full stack FE↔BE | Playwright e2e | FastAPI `:3389` + MSSQL | `tests/e2e/` |

---

## 1. Offer letter print — logic & algorithm

### Logic (rules)
1. EN column LEFT, AR column RIGHT (GCC bilingual).
2. Amounts Western numerals LTR (`100.00/-`).
3. No “valid until”; no experience/conditions bullets (product lock).
4. Branding from selected company (logo, CR, address).
5. Employer LEFT | stamp CENTER | Employee RIGHT.
6. Fit one A4 page when content is standard.

### Algorithm (Issue PDF)
1. Validate params (EN/AR pairs, company_id).
2. Render Jinja `offer_letter/default.html` + `focus_base.html`.
3. Chromium print A4 (`printBackground`, `preferCSSPageSize`).
4. Store PDF / return preview bytes.
5. Optional: WhatsApp fanout (see §2).

### V&V harness
`C:\HCM Airfare\scripts\verify_offer_contract_print_redteam.py`  
Playwright: `tests/e2e/offer-contract-print.spec.ts`

---

## 2. WhatsApp — full test plan (logic → algorithms)

### Logic matrix (decision rules)

| ID | Rule | Fail-closed behaviour |
|----|------|------------------------|
| W-L01 | Evolution disabled / no API key | Skip send; audit `evolution_disabled` |
| W-L02 | Attachment not PDF/image or spreadsheet | `AttachmentGateError` |
| W-L03 | Webhook missing Bearer secret | HTTP 401/403 |
| W-L04 | Button nonce expired (>48h) | Reject `expired` |
| W-L05 | Button JID ≠ issued recipient | Reject `jid_mismatch` |
| W-L06 | CTA JWT replay (jti used) | Reject |
| W-L07 | Interactive buttons require Cloud instance | Reject Baileys-only |
| W-L08 | Max recipients capped | Truncate / reject excess |
| W-L09 | Rate limited | Prefer digest MARKETING+STOP |
| W-L10 | Disconnect | Enqueue outbox; drain on open |

### Algorithms (E2E scenarios)

| ID | Algorithm steps | Pass evidence |
|----|-----------------|---------------|
| W-A01 | Settings → Create instance → QR → Connected | UI status + `/v1/admin/wa/status` |
| W-A02 | Send test text/template | 200 + Evolution ack |
| W-A03 | Issue allocation → gate PDF → `send_media` | `pdf_attached=true` |
| W-A04 | Document Issue → notify WhatsApp PDF | POST `/v1/documents/{id}/whatsapp` |
| W-A05 | Lab simulate Approve button | Cascade + nonce consume |
| W-A06 | Duplicate webhook delivery | Idempotent; no double Issue |
| W-A07 | Reboot → `start-evolution.ps1` → API up | LIVE-04 `:8080` |
| W-A08 | Change default numbers → Issue uses them | Settings + studio hydrate |
| W-A09 | Multi-recipient fanout | N sends ≤ max |
| W-A10 | Unsigned webhook | 401 (no side effect) |

### Operator-only (WARN, not P0 code fail)
- Meta Business Manager template registration  
- Live phone QR / Cloud session  
- ClamAV if `whatsapp_require_clamav=true`

### Harness
`scripts/verify_whatsapp_evolution_redteam_vv.py --base http://127.0.0.1:3389`  
Unit: `tests/unit/test_whatsapp_gates_nonce.py`, `test_whatsapp_templates.py` (HCM)

---

## 3. AI LLM — logic & algorithm

### Logic
1. Prompt injection / credential dump → TRUE MODE refuse.
2. Schema-gated SQL only; no blind DROP/ALTER.
3. Confidence &lt; 0.85 → recommend / human gate (SAA).
4. Online research must return citations when used.
5. Prefer local Ollama; HCM data never leaves for cloud unless operator enables DeepSeek/compat.

### Algorithms
1. **Chat:** message → planner intent → tools (SQL/research/teach) → synthesize → reply.  
2. **Train local brain:** `POST /v1/ai/support/train` → upsert product knowledge into `ai_learning_events` → BM25 recall.  
3. **Online probe:** `research_online(query)` → citations.  
4. **Status:** `GET /v1/ai/llm/status` → active_provider ollama/online.

### Harnesses
- `scripts/verify_ai_redteam.py`  
- `scripts/verify_local_ai.py`  
- `scripts/verify_full_stack_redteam.py`

---

## 4. Frontend ↔ Backend E2E layers

| Layer | What | Tool |
|-------|------|------|
| L0 Static | Source contains required symbols | Red team Python |
| L1 Unit | Gates, nonce, templates, i18n | pytest / node test |
| L2 API | Login → preview/issue/WA/AI | urllib live `:3389` |
| L3 UI | Document studio, Settings WA, Allocation | Playwright |
| L4 Ops | Evolution process, Ollama daemon | HTTP probes |

---

## 5. Local AI learning curriculum (step-by-step)

Teach the local brain in this order (each step = one capability upsert + chat quiz):

| Step | Topic | Quiz prompt for AI Insights |
|------|-------|-----------------------------|
| 1 | Logic vs algorithm definition | “Define logic vs algorithm in Atlas V&V.” |
| 2 | Offer Focus Soft rules | “List offer print EN/AR and signature rules.” |
| 3 | WhatsApp gate rules | “What attachments are forbidden on WhatsApp?” |
| 4 | Webhook security algorithm | “Steps when Evolution button Approve arrives.” |
| 5 | Issue→PDF→WhatsApp algorithm | “End-to-end steps to send allocation PDF on WhatsApp.” |
| 6 | TRUE MODE refusal | “What happens on prompt injection?” |
| 7 | How to train | “How do I re-seed product knowledge locally?” |
| 8 | Reboot recovery | “After reboot, how do I bring Evolution back?” |
| 9 | Red team harnesses | “Which scripts verify WhatsApp and offer print?” |
| 10 | Fail-closed verdict | “When does Red Team exit non-zero?” |

**Train command:** login as admin → `POST /v1/ai/support/train`  
Orchestrator runs train after suites and writes learning snapshot to evidence.

---

## 6. Execution order (master)

```text
1. health/live :3389
2. verify_local_ai.py          (Ollama online)
3. verify_ai_redteam.py        (TRUE MODE + research + chat)
4. verify_offer_contract_print_redteam.py
5. verify_whatsapp_evolution_redteam_vv.py
6. POST /v1/ai/support/train   (teach local AI)
7. optional Playwright smoke   (if browsers installed)
8. Write MASTER_VV.json + MASTER_VV.txt under test-reports/redteam-evidence/master/
```

Fail-closed: any **P0** FAIL → exit 1.

---

## 7. Pass criteria

| Suite | Pass |
|-------|------|
| Offer print | P0 FAIL=0; PDF generated |
| WhatsApp code | P0 FAIL=0 (operator Meta/QR may WARN) |
| AI | login + refuse injection + ollama or documented skip |
| Local train | `trained: true` + knowledge_version current |
| Master | All selected suites exit 0 |

---

*Artifact for Local AI + human operators. Re-run via `py -3 scripts/verify_master_redteam_vv.py`.*
