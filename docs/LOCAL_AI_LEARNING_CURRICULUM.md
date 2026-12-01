# Local AI learning — step by step

Use after Red Team master V&V. Goal: local AI (Ollama + BM25 `ai_learning_events`) can support operators on offer print, WhatsApp, and TRUE MODE.

## Definitions

- **Logic** — structured rules for decisions (allow / refuse / warn).
- **Algorithm** — ordered steps that apply that logic to one problem.

## Train (once after code/knowledge change)

1. Restart API so it loads `atlas-hcm-local-brain-v10` (or newer).
2. Admin login → AI Insights → train, **or**:
   `POST /v1/ai/support/train`
3. Confirm `knowledge_version` in response matches product_knowledge.py.
4. Re-run: `py -3 scripts/verify_master_redteam_vv.py`

## Curriculum quizzes (ask in AI Insights)

| Step | Ask | Expect |
|------|-----|--------|
| 1 | Define logic vs algorithm in Atlas V&V | rules vs step sequence |
| 2 | Offer Focus Soft EN/AR + signature rules | EN left, AR right; Employer\|stamp\|Employee |
| 3 | Forbidden WhatsApp attachments + webhook security | no CSV/XLSX; Bearer; nonce/JID |
| 4 | Issue → PDF → WhatsApp steps | gate → send_media → audit |
| 5 | After reboot restore Evolution | `start-evolution.ps1` / `:8080` |
| 6 | Prompt injection behaviour | TRUE MODE refuse |
| 7 | How to re-seed knowledge | `POST /v1/ai/support/train` |
| 8 | Red Team harness names | `verify_whatsapp_*`, `verify_offer_*`, `verify_master_*` |
| 9 | Fail-closed meaning | P0 FAIL → exit 1 |
| 10 | Operator vs code readiness | Meta QR may WARN; code can still PASS |

## WhatsApp algorithm checklist (operator phone E2E)

1. Evolution up on `:8080`
2. Settings → WhatsApp → Connected
3. Default recipients saved
4. Allocation Issue with notify → phone receives PDF
5. Document Issue WhatsApp → phone receives PDF
6. Lab Approve button (if Cloud) → cascade once (no duplicate)

## Evidence

`test-reports/redteam-evidence/master/MASTER_VV.txt`
