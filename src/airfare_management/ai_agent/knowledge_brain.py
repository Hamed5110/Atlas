"""Local knowledge brain for the HCM AI Data Agent.

Patterns (open-source local agents):
- OpenClaw / AgentDB: SQLite FTS + hybrid keyword retrieval
- Khoj / Letta: private knowledge + persistent memory
- nanobot / Daedalus: tool catalog + cross-session memory

This module builds an in-process corpus from product packs, schema dictionary,
domain facts, and ai_learning_events — then ranks with BM25-style keyword scoring.
No cloud embeddings required (works offline); optional later: sqlite-vec / Ollama embed.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from airfare_management.ai_agent.product_knowledge import (
    KNOWLEDGE_VERSION,
    MODULE_CATALOG,
    PRODUCT_CAPABILITIES,
    as_public_capabilities,
)
from airfare_management.ai_agent.schema_dictionary import SCHEMA_VERSION, TABLES, as_public_dict
from airfare_management.infrastructure.schema import AiLearningEventRow

_TOKEN = re.compile(r"[a-z0-9_]{2,}")

# Question phrasing carries no retrieval signal but scores high IDF when it
# appears in few docs (e.g. "teach" only in learning-path facts), drowning the
# topical terms. Filter query-side only; document tokens stay untouched.
_QUERY_STOPWORDS = frozenset(
    {
        "teach", "tell", "show", "explain", "how", "what", "works", "work",
        "does", "do", "is", "are", "the", "an", "to", "of", "in", "on",
        "and", "or", "me", "we", "you", "can", "please", "about", "step",
        "by", "it", "its", "use", "using",
    }
)

# Everything built into Atlas HCM — durable domain facts for the local brain.
DOMAIN_FACTS: list[dict[str, str]] = [
    {
        "id": "fact_currency_bhd",
        "title": "Currency BHD",
        "text": (
            "Application currency is Bahraini Dinar (BHD) everywhere. UI formatters use "
            "en-BH with 3 decimal places. Company rows are normalized to BHD on startup."
        ),
        "tags": "bhd currency dinar bahrain finance",
    },
    {
        "id": "fact_company_mssql",
        "title": "Company profile in MSSQL",
        "text": (
            "companies table stores code, name, currency, cr_no, address, logo_data "
            "(VARBINARY MAX), logo_content_type. Soft-delete via deleted_at. Logos mirrored "
            "to disk only for PDF letterheads. CRUD + logo upload via /v1/companies."
        ),
        "tags": "company logo cr_no address mssql settings branding",
    },
    {
        "id": "fact_documents",
        "title": "Offer letters and contracts",
        "text": (
            "documents table holds offer_letter and contract vouchers. employee_id is "
            "nullable for pre-hire offers. PDF print prefers headless Chrome/Edge "
            "(HarfBuzz + Unicode bidi). Contracts print as Focus Soft–style bordered "
            "bilingual forms: logo left, document no right, Times New Roman EN + "
            "Traditional Arabic, orange field highlights, Eastern numerals on AR "
            "salary/dates, clauses 1–17, salary as 350.00/- with words ***. "
            "xhtml2pdf + arabic-reshaper is fallback only. Extra Form Builder fields "
            "(print_include) append in middle/footer/signatures after the Focus body."
        ),
        "tags": "offer letter contract voucher pdf arabic letterhead chromium focus lmra print format",
    },
    {
        "id": "fact_hr_form_builder",
        "title": "HR Form Schema Builder",
        "text": (
            "Screen /hr-forms — HR Form Schema Builder. One schema per kind: offer_letter, "
            "contract, warning_letter, salary_increment, experience_certificate, "
            "relieving_certificate, disciplinary_notice, promotion_notice, mistake_with_fine. "
            "Seed defaults (POST /v1/hr-lifecycle/forms/seed) creates any missing kind. "
            "Add field: key, label, type (text/textarea/number/date/dropdown/file/signature), "
            "required. Soft-delete never hard-drops keys — orphan tokens print empty. "
            "Compose UIs (Offer Letters, Contracts, lifecycle letters) use these schemas."
        ),
        "tags": "hr form builder form builder schema seed offer letter contracts warning print format new form",
    },
    {
        "id": "fact_printformat_zones",
        "title": "Print format zones and controls",
        "text": (
            "Each field has print layout: print_zone (header, particulars, middle, footer, "
            "signatures, hidden), print_width (full/half/third/quarter), print_align "
            "(left/center/right/justify), print_label_pos (beside/above/value_only/label_only), "
            "print_format (plain/currency/percent/date_long/date_short/uppercase/multiline/…), "
            "print_size, print_vspace, print_border, print_role (field/section/spacer/static), "
            "print_color, print_bg, print_include. Presets like detail_row and amount_right "
            "apply a full patch. Template-bound keys (Letter body badge) already print in Jinja; "
            "turn on Print on PDF (print_include) only for NEW custom fields you want on the A4. "
            "Hidden zone = form-only, never on PDF. Save schema then Preview/Issue the document."
        ),
        "tags": "print format printformat print zone print_include preset particulars header footer modify layout",
    },
    {
        "id": "fact_printformat_howto",
        "title": "How to build or change print format",
        "text": (
            "Build a new form: open HR Form Builder → Seed defaults → pick kind (or create) → "
            "Add fields with types → set print zone/width/align (or Apply preset) → for custom "
            "fields enable Print on PDF → Save schema → open Offer Letters / Contracts / "
            "lifecycle screen → Preview. Modify printformat when asked: expand the field → "
            "change zone (e.g. move amount to particulars half + align right + currency) → "
            "Save → re-Preview. Do NOT invent new Jinja templates for normal layout tweaks — "
            "use Form Builder print_* controls. Company logo/CR: Settings → Companies, not Form Builder."
        ),
        "tags": "how to build form modify print format change layout save schema preview letterhead logo",
    },
    {
        "id": "fact_letterhead_logo_print",
        "title": "Company logo on HR print letterhead",
        "text": (
            "All HR PDFs (offer, contract, lifecycle) use company logo from MSSQL "
            "(companies.logo_data) mirrored to branding disk for Chromium. Letterhead shows "
            "logo left (object-fit contain, max ~68×56), brand name, CR when set, document no "
            "right on Focus forms. Footer stamps company address/phone/email lines. Upload "
            "logo under Settings/Companies — Form Builder does not store logos."
        ),
        "tags": "logo letterhead company branding print pdf cr_no offer contract lifecycle",
    },
    {
        "id": "fact_allocation_print",
        "title": "Airfare allocation A4 print",
        "text": (
            "Allocation Download A4 PDF calls POST /v1/allocations/print.pdf with ticket_id. "
            "Saved ticket amounts are source of truth. Print sheet and PDF share the full bilingual "
            "slip (meta + employee master + ticket table + settlement + balance grid). "
            "Identity values appear once per row. "
            "ENTITLEMENT_AMOUNT settlement is blocked when entitlement is 0."
        ),
        "tags": "allocation print pdf ticket_id letterhead arabic duplicate preview",
    },
    {
        "id": "fact_airports",
        "title": "Worldwide airport search",
        "text": (
            "Origin/Destination combobox uses OurAirports IATA catalog (~8900 airports). "
            "Ranking: match quality then India and Pakistan priority then hub size. "
            "Data in atlas-next/lib/airports-data.json."
        ),
        "tags": "airport iata origin destination india pakistan ourairports",
    },
    {
        "id": "fact_agent_safety",
        "title": "Schema-gated agent safety",
        "text": (
            "AI Data Agent Think Plan Act. Read-only SQL via sql_gate. Whitelisted repairs "
            "need Auto-Repair Mode and confirm APPLY. Never DROP/ALTER without human gate. "
            "Bulk fix everything is refused. Dialect MSSQL HCM_Airfare_Management."
        ),
        "tags": "agent safety sql_gate whitelist repair ooda privacy local",
    },
    {
        "id": "fact_ml_suite",
        "title": "Local ML suite",
        "text": (
            "Local ML tools: IsolationForest ticket anomalies, EMI default risk "
            "(LogisticRegression fallback rules), ARIMA/moving-average budget forecast, "
            "rate recommendation, ESS sentiment. Prefer sklearn when installed; rule "
            "fallbacks keep the agent offline-capable."
        ),
        "tags": "machine learning anomaly forecast emi risk sentiment sklearn local",
    },
    {
        "id": "fact_research",
        "title": "Online research tool",
        "text": (
            "Agent can research online via DuckDuckGo Instant Answer and allowlisted "
            "HTTPS fetch (Microsoft Learn, OurAirports, GitHub docs). Results are cited "
            "and optionally stored in ai_learning_events. HCM MSSQL data never leaves "
            "the machine for research calls."
        ),
        "tags": "research online web search duckduckgo privacy",
    },
    {
        "id": "fact_entitlement",
        "title": "Airfare entitlement engine",
        "text": (
            "Entitlement rates are scoped with effective dating. Tickets compare "
            "ticket_cost vs entitlement; excess can become loans with EMI schedules. "
            "Opening balances seed the starting days (capped at Settings Maximum balance, 60). "
            "A ticket draws min(fare, available); the rest stays in the balance."
        ),
        "tags": "entitlement rates tickets excess loan emi opening balance",
    },
    {
        "id": "fact_loan_settle_return",
        "title": "Loan settle and return lifecycle",
        "text": (
            "Loan statuses: active, deferred, settled. Settle posts full outstanding and "
            "closes the loan. Return on deferred resumes active recovery. Return/Reopen on "
            "settled soft-deletes loan_payments (ERPNext/Frappe cancel-repayment pattern) "
            "and restores outstanding to principal with a rebuilt EMI schedule. Every loan "
            "UI step requires confirmation. Delete loan is blocked while payments exist."
        ),
        "tags": "loan settle settled return reopen defer emi erpnext frappe repayment reverse",
    },
    {
        "id": "fact_allocation_linked_loan",
        "title": "Allocation linked-loan confirm",
        "text": (
            "Airfare Allocation tickets may link a recovery loan via source_ticket_id. "
            "On edit or delete, the UI asks Delete loan vs Keep loan (expense-claim "
            "parent/child batch confirm pattern). Keep+save revises unpaid loans; settled "
            "loans must be reopened on Loans first. Ticket list exposes loan_id, loan_code, "
            "loan_status, loan_version, loan_outstanding."
        ),
        "tags": "allocation ticket linked loan delete loan keep loan confirm excess convert_to_loan",
    },
    {
        "id": "fact_leave_tracker",
        "title": "Dashboard leave tracker: return or employee cancel",
        "text": (
            "The Dashboard has a Leave tracker listing employees with leave dates on their "
            "tickets: employee name and code, ticket, leave start, leave end and status. "
            "Statuses: Upcoming (leave not started), On leave, Due back today (the day after "
            "the leave end), Overdue (past the due-back day with no return recorded, showing "
            "days overdue) and Returned. When the employee comes back, HR clicks Mark returned "
            "and enters the actual return date (not in the future, after the leave start) and an "
            "optional note; the tracker then shows early / on time / days late. Edit corrects "
            "the date and Undo return reopens the leave. The view covers leaves ending in the "
            "last 60 days and starting in the next 30. The Allocation screen's Last leave end "
            "also shows the recorded return date."
        ),
        "tags": "leave tracker dashboard return from leave back rejoin overdue due back mark returned",
    },
    {
        "id": "fact_ticket_date_order",
        "title": "Ticket dates stay in order",
        "text": (
            "Each employee has at most one live ticket per travel date, and a new ticket must be "
            "dated after the employee's latest live ticket (draft, submitted, approved or paid; "
            "rejected and deleted tickets do not count). A date on or before the latest ticket "
            "is refused with ticket_date_before_latest until HR deletes the later ticket. Editing "
            "a ticket may change its date but not move it past another live ticket "
            "(ticket_date_crosses_ticket), and reopening a rejected ticket follows the same rule. "
            "The Allocation screen shows a red 'A later ticket already exists' warning and "
            "disables Save / Issue."
        ),
        "tags": "ticket date order earlier backdate before latest between delete later ticket duplicate",
    },
    {
        "id": "fact_allocation_settlement_gates",
        "title": "Allocation settlement option gates",
        "text": (
            "When ticket > entitlement, HR chooses excess settlement: SELF_PAID, COMPANY_PAID, "
            "CONVERT_TO_LOAN (Make loan), COMPANY_PAID (Fully company paid — company funds the whole "
            "fare outside entitlement; pot not deducted; Excess 0; Employee pays 0), or "
            "ENTITLEMENT_AMOUNT (pot first; company_payout = top-up only; employee 0; Excess 0). "
            "Net amount = Airfare balance deduction + Company pays. "
            "SELF_PAID / Make loan: Company 0, Excess 0, pot drawn, shortfall = cash or loan. "
            "Example self paid / make loan: ticket 150, balance 67.710 → deduction 67.710, "
            "Employee 82.290, Company 0, Excess 0, Net 67.710. "
            "Example entitlement amount: ticket 150, funds 67.710 → deduction 67.710, top-up 82.290, "
            "Net 150. Excess Recovery excludes COMPANY_PAID / ENTITLEMENT_AMOUNT / SELF_PAID_FULL. "
            "Example fully company paid: ticket 100 → Company 100, Excess 0, funds kept. "
            "SELF_PAID_FULL keeps the pot; employee pays the whole ticket; "
            "Excess 0."
        ),
        "tags": (
            "allocation settlement entitlement amount zero balance excess self paid full ticket "
            "company paid loan gate make loan"
        ),
    },
    {
        "id": "fact_settlement_company_pays_net",
        "title": "Settlement Company pays = Ticket Cost Company pays",
        "text": (
            "On Airfare Allocation → Settlement cards: Excess, Company pays, Employee pays, "
            "Airfare balance deduction, Net amount. "
            "Net amount = Airfare balance deduction + Company pays. "
            "Company pays is computed by settle_excess_ticket (same as POST /v1/allocations/preview). "
            "Reports → Ticket Cost columns include Airfare balance deduction then Net amount "
            "(same formula: from_entitlement + company_pays); Emp. Department is not on Ticket Cost. "
            "Worked example ticket BHD 300.000 vs available fund BHD 67.290: "
            "Self paid (full ticket) Excess 0, Company 0, Net 0 (employee cash 300, balance kept); "
            "Make loan Excess 0, Company 0, deduction 67.290, Net 67.290 (loan 232.710); "
            "Entitlement amount Company 232.710, deduction 67.290, Net 300; "
            "Fully company paid Company 300, deduction 0, Net 300; "
            "Self paid Company 0, deduction 67.290, Net 67.290 (employee cash 232.710; Excess 0). "
            "Ticket amount on reports is the Allocation fare (requested), never the old ENTITLEMENT_AMOUNT "
            "cap that used to overwrite ticket_cost."
        ),
        "tags": (
            "settlement company pays net amount ticket cost report payment option "
            "self paid full loan entitlement company paid excess available fund deduction"
        ),
    },
    {
        "id": "fact_ticket_standard_report",
        "title": "Ticket Standard and travel register reports",
        "text": (
            "Reports → Travel registers: Ticket Standard (full Allocation desk on one row), "
            "Travel Summary, Ticket Cost, Ticket Register. "
            "Ticket Standard columns: emp identity, ticket code/status, travel, route, trip type, "
            "leave dates, returned on, ticket amount, available fund, excess, payment option, "
            "company from entitlement, loan, employee cash, Net amount, rates, scenario, "
            "approval authority, Notes (WhatsApp and ESS UUID lines redacted). "
            "Ticket Cost is the Settlement money desk only. Travel Summary is leave-focused "
            "(API key ticket-register); New Ticket (Pending) is draft/submitted upcoming travel "
            "(API key travel-summary). "
            "All four read live MSSQL via GET /v1/reports/detail/{name}. "
            "Open Reports, pick the report, set period This year, Apply, Export Excel/PDF if needed."
        ),
        "tags": (
            "ticket standard ticket cost travel summary ticket register reports "
            "allocation fare settlement net amount mssql"
        ),
    },
    {
        "id": "fact_human_desk_voice",
        "title": "How Atlas local AI should answer",
        "text": (
            "Local AI (Ollama) must answer like a senior Bahrain office colleague: direct, calm, "
            "BHD 3dp, name the screen first. Prefer: open Reports → Ticket Cost → see Net amount "
            "last. Never invent policy. If unsure say so and point to Allocation Settlement cards "
            "or admin. Teach with one worked BHD example when money is involved."
        ),
        "tags": "local ai ollama teach human voice iq true mode support answer style",
    },
    {
        "id": "fact_local_ollama",
        "title": "Local Ollama free LLM",
        "text": (
            "AI Insights shows a Local Ollama panel. Free path: Ollama on "
            "http://127.0.0.1:11434 with model deepseek-r1:1.5b (or configured "
            "AIRFARE_AI_OLLAMA_MODEL). Provider auto prefers Ollama, then optional "
            "DeepSeek cloud if AIRFARE_AI_DEEPSEEK_API_KEY is set. Status API: "
            "GET /v1/ai/llm/status. Check local Ollama button refreshes status and "
            "asks capabilities. Teaching mode uses Ollama to explain modules and how-tos "
            "from the BM25 knowledge brain — HCM data never leaves the machine for Ollama."
        ),
        "tags": "ollama local llm free deepseek ai insights teach polish synthesis",
    },
    {
        "id": "fact_allocation_post_ticket_amounts",
        "title": "Post-ticket accrual amounts (restart after a ticket)",
        "text": (
            "Both methods restart earning on the day after the ticket travel date. "
            "Rolling (live method): the days the ticket did not use are KEPT and new days "
            "add on top, never above the 60-day maximum balance; e.g. 60 days, a ticket "
            "using 30 days, then 15 days earned = 45 days. "
            "Calendar method (Settings > Entitlement method = Calendar): "
            "after a same-year previous ticket, Accrued Days restart from the day after "
            "that ticket (30/360). Opening is treated as settled. Current-year remaining "
            "and Total available funds equal unpaid post-ticket accrual "
            "(accrued_days × per_day_rate), not MaxPayout minus full-year spend. "
            "Example: AGIL 0127 after 01 Jan 2026 ticket shows ~20.4 accrued days and "
            "~BHD 51.04 remaining/available while Already Paid Days still shows prior "
            "consumption (e.g. 60). Calculate via POST /v1/allocations/preview."
        ),
        "tags": "allocation entitlement previous ticket accrued days current year remaining total available funds",
    },
    {
        "id": "fact_modern_entitlement",
        "title": "Modern entitlement method",
        "text": (
            "Live method since 4 Nov 2026 is ROLLING (Settings > Entitlement Method & Limits). "
            "One continuous days balance, no fiscal period-end or 1 January wipe. Calendar "
            "(1 Jan-31 Dec cycle, or joining-date anniversary via cycle_reset_basis) remains "
            "selectable and restores the old figures. Primary path: Entitlement Rates (/rates) "
            "+ Airfare Allocation (/allocation, POST /v1/allocations/preview)."
        ),
        "tags": (
            "modern entitlement continuous rolling calendar joining date rates "
            "allocation no year end period end removed"
        ),
    },
    {
        "id": "fact_rolling_entitlement",
        "title": "Rolling entitlement rules (60-day cap)",
        "text": (
            "Rules: (1) Maximum balance is 60 days (Settings max_balance_days); anything above "
            "is not carried, including opening balances. (2) A full 60-day balance stays valid "
            "with no expiry, but does not grow while it is at the cap. (3) Earning: 2.5 days per "
            "30 days of service on a 30/360 count, i.e. 30 days a year. (4) Using any part of "
            "the balance on a ticket keeps the leftover days and earning restarts the day after "
            "the ticket travel date (allocation date). (5) Unused days never expire. "
            "(6) Value of one day = Maximum payout / Maximum balance = 150 / 60 = BHD 2.50. "
            "Maximum payout is a Setting (airfare_rate, BHD 150), not hardcoded; employee, pay "
            "group and company rates still override it. Draft and submitted tickets also draw, "
            "so a pending ticket cannot be booked twice."
        ),
        "tags": (
            "rolling entitlement 60 days cap maximum balance max payout "
            "reset ticket leftover expire accrue carry over opening balance"
        ),
    },
    {
        "id": "fact_rolling_go_live",
        "title": "Rolling go-live and opening balances (4 Nov 2026)",
        "text": (
            "Settings rolling_start_date = 2026-11-04, cycle_reset_basis = calendar (years "
            "start 1 January). Everyone starts 2026 on 1 January with accrued days 0 plus "
            "their imported opening balance (0 days if HR imported none); every ticket from "
            "1 January onward is deducted. Accrued days count from 1 January (or from the day "
            "after the last ticket), the balance stops at 60 days, and no balance is removed "
            "at year end. The Allocation screen shows Opening days + Accrued days = Balance "
            "days (never above 60). Importing an opening balance later replaces the zero "
            "start. Before the go-live date, previews use the Calendar method from 1 January. "
            "Employees who joined after go-live start from their joining date. Impact report: "
            "docs/rolling-entitlement-impact-2026-11.md (about +BHD 15,600 liability after a "
            "year because balances are no longer wiped). To undo: set method back to Calendar."
        ),
        "tags": (
            "rolling go live go-live start date switch carry "
            "calendar balance impact report liability undo revert"
        ),
    },
    {
        "id": "fact_rolling_examples",
        "title": "Rolling entitlement worked examples",
        "text": (
            "Examples at BHD 150 max payout, 60-day cap (BHD 2.50 a day): "
            "(a) Opening 60 days on 1 Jan 2026, no ticket: still 60 days = BHD 150 on 1 Jan "
            "2027 and later. (b) Opening 90 days: capped to 60. (c) Opening 60, ticket on "
            "1 Mar 2026 for BHD 75 (30 days): 30 days kept; by 1 Sep 2026 +15 days = 45 days "
            "= BHD 112.50. (d) Ticket uses all 60 days on 1 Apr: balance 0, then 2.5 days "
            "(BHD 6.25) by 1 May. (e) New joiner 1 Jan 2026: 30 days (BHD 75) on 30 Dec 2026, "
            "60 days (BHD 150) on 30 Dec 2027, then stays at 60."
        ),
        "tags": (
            "rolling example worked calculation 60 days 30 days "
            "opening ticket new joiner how much balance"
        ),
    },
    {
        "id": "fact_airfare_payable_report",
        "title": "R01 Airfare Allocation Statement",
        "text": (
            "Reports catalog: airfare-payable-summary (Allocation statement), "
            "airfare-payable (Allocation detail), airfare-payable-exceptions, "
            "airfare-amount-balance (opening/accrued/balance days + available funds). "
            "Data: GET /v1/reports/data/airfare-payable-summary?year=. "
            "Uses AllocationQueryHandler entitlement engine; filters year, as_of_date, "
            "company_id, department. Excel/PDF export supported."
        ),
        "tags": "reports allocation r01 airfare statement export excel pdf",
    },
    {
        "id": "fact_how_to_learn",
        "title": "How to learn the system with Ollama",
        "text": (
            "On AI Insights: open Local Ollama panel, confirm Online, click "
            "'Teach me everything' or ask 'Teach me how allocation works', "
            "'What is modern entitlement', 'How does local Ollama work'. Agent recalls "
            "BM25 knowledge + product modules then Ollama teaches step-by-step. "
            "Also: POST /v1/ai/support/train reseeds product knowledge into "
            "ai_learning_events; GET /v1/ai/support/learning shows training memory."
        ),
        "tags": "teach learn tutorial how to ollama ai insights training knowledge brain",
    },
    {
        "id": "fact_session_idle_20",
        "title": "Login idle timeout 20 minutes",
        "text": (
            "Signed-in sessions expire after 20 minutes without real user activity "
            "(mouse/keyboard/scroll/touch). Access JWT default AIRFARE_ACCESS_TOKEN_MINUTES=20. "
            "SPA blocks silent refresh while idle (Auth0/FusionAuth/Skycloak pattern) and "
            "returns to /login with a toast. Stay active on the page to keep the session."
        ),
        "tags": "login idle timeout session 20 minutes sign out security jwt refresh",
    },
    {
        "id": "fact_ports_inventory",
        "title": "Ports used by Atlas HCM",
        "text": (
            "Current UI/API port is 3389 only. Ports used before or optionally: "
            "3355 legacy ATLAS Node (retired), 3390 sidecar probe, 8080 Evolution WhatsApp, "
            "11434 Ollama, 6379 Redis, 5432 PostgreSQL for Evolution, 1433 MSSQL. "
            "Hot-patch Apply-HotPatch.ps1 prints this inventory on the other machine."
        ),
        "tags": "ports 3389 3355 8080 11434 6379 5432 1433 firewall patch",
    },
    {
        "id": "fact_wa_wrong_port",
        "title": "WhatsApp Evolution wrong port fix",
        "text": (
            "Official Evolution API SERVER_PORT default is 8080 "
            "(docs.evolutionfoundation.com.br env). ATLAS WinSW native installs may bind "
            "**8485** (see evolution-api\\.env SERVER_PORT) while AIRFARE_EVOLUTION_BASE_URL "
            "still says :8080 — that shows Evolution offline / connection refused. "
            "PostgreSQL is 5432 — NEVER use as Evolution URL. Fix: Settings → WhatsApp → "
            "Check ports → Use recommended (often 8485 or 8080) → Apply. Port-check must "
            "not crash if Program Files .env is unreadable (PermissionError). "
            "APIs: GET /v1/admin/wa/port-check, POST /v1/admin/wa/port."
        ),
        "tags": (
            "whatsapp evolution port 8080 8485 5432 postgres wrong port connect settings "
            "check ports use recommended iq200 winsw"
        ),
    },
    {
        "id": "fact_wa_port_inventory",
        "title": "View WhatsApp / Evolution ports in use",
        "text": (
            "Settings → WhatsApp → Check ports shows: (1) ATLAS configured URL/port and role, "
            "(2) Ports used/configured from Evolution .env SERVER_PORT and Atlas "
            "AIRFARE_EVOLUTION_BASE_URL, (3) Listening now (5432=Postgres, 8080=Evolution, "
            "3389=HCM, 11434=Ollama, 1433=MSSQL, 6379=Redis). Apply never accepts infra ports. "
            "Ask Local AI: 'what WhatsApp port is used' or 'fix Evolution wrong port'."
        ),
        "tags": "whatsapp port inventory history listening 8080 5432 check ports local ai",
    },
    {
        "id": "fact_local_ai_online_fix",
        "title": "Local AI online research + fix / reports",
        "text": (
            "TRUE MODE Ollama (qwen2.5:3b-instruct) answers from Atlas facts first. When the "
            "user asks to research online, fix WhatsApp/Evolution, or build a report, the agent "
            "may call DuckDuckGo Instant Answer + allowlisted docs (Evolution env docs), store "
            "learning events, then propose screen steps or report names "
            "(airfare-amount-balance excl. Bahraini, ticket register, etc.). Train after product "
            "changes: POST /v1/ai/support/train. GET /v1/ai/llm/status → ollama.online."
        ),
        "tags": (
            "local ai ollama online research duckduckgo fix whatsapp reports train "
            "support teach brain v23"
        ),
    },
    {
        "id": "fact_ess_easy_path",
        "title": "ESS Requests easy path",
        "text": (
            "Open ESS Requests (/ess). Click New request: choose employee, travel date, "
            "origin/destination, notes. Submit. From the list: Approve, Reject, or Mark paid. "
            "Table ess_requests. Sentiment on notes is optional (POST /v1/ai/ess-sentiment) — "
            "not required for day-to-day approval."
        ),
        "tags": "ess ess requests self service approve reject mark paid easy path",
    },
    {
        "id": "fact_whole_process",
        "title": "Whole airfare process",
        "text": (
            "End-to-end easy path: Employees → Opening Balances → Entitlement Rates → "
            "Airfare Allocation (Calculate entitlement → settle excess → Issue ticket) → "
            "Loans if Make loan → Finance Ledger (trial balance + Export Excel/PDF) → "
            "Reports (Airfare Allocation). Currency BHD. Continuous entitlement — no year-end wipe."
        ),
        "tags": "whole process end to end workflow learn all step by step allocation finance",
    },
    {
        "id": "fact_ui_arabic_locale",
        "title": "UI English / Arabic switch",
        "text": (
            "ATLAS HCM chrome supports English and Arabic without URL locale prefixes. "
            "Use the EN | ع language switcher on login and in the sidebar footer (also on "
            "AI Insights). Choosing Arabic sets html lang=ar, dir=rtl, and Noto Sans Arabic; "
            "choice is stored in localStorage key atlas.locale. Tiered i18n: shell, login, "
            "page headers, dashboard stats, password dialog, and AI Insights chrome translate "
            "first; dense form bodies expand later — no next-intl rewrite required."
        ),
        "tags": "arabic language locale rtl switch ui en ar اللغة العربية i18n",
    },
    {
        "id": "fact_finance_export_easy",
        "title": "Finance Ledger export easy path",
        "text": (
            "Open Finance Ledger (/finance). If empty: Seed chart of accounts, then Backfill "
            "from tickets/loans. Confirm Trial balance is balanced (BHD). Click Export Excel "
            "or Export PDF. Journals post automatically on ticket issue and loan activity."
        ),
        "tags": "finance ledger export excel pdf trial balance gl easy path",
    },
    {
        "id": "fact_allocation_save_edit_print",
        "title": "Allocation save / edit / print / attachments",
        "text": (
            "Airfare Allocation follows expense-report UX from PeopleSoft Fluid, greytHR, SAP Travel, "
            "and Viewpoint: attachments stay on the edit form always (not behind WhatsApp). Issue "
            "screen offers Save ticket (no notify) and Issue & WhatsApp (opt-in). Edit footer: "
            "Cancel · Print · Save · Save & WhatsApp. Alerts toast for saved/printed/failed. "
            "POST /v1/allocations/issue accepts notify_whatsapp=false. Ticket PUT uses "
            "notify_whatsapp similarly (default edit Save never notifies). Attachments: "
            "ticket_receipt + leave_settlement in MSSQL; uploads never trigger WhatsApp. "
            "Recipients resolve from Settings (whatsapp_manager_recipients / whatsapp_hr_recipients "
            "/ whatsapp_md_recipients; legacy whatsapp_default_recipients as manager fallback) plus "
            "employee master for the traveller; a 10-minute fingerprint dedupe blocks duplicate sends. "
            "Outbound copy is the full ATLAS Airfare Allocation message (ticket, employee, "
            "travel/leave, route, amounts, settlement, approval ask) plus one PDF pack."
        ),
        "tags": (
            "allocation edit attachments save without whatsapp print alert issue ticket "
            "peoplesoft greythr sap viewpoint vv"
        ),
    },
    {
        "id": "fact_vv_systematic",
        "title": "Systematic verification and validation (V&V)",
        "text": (
            "Systematic V&V (IEEE 1012) ensures Atlas HCM is built correctly to specifications "
            "(verification) and fulfills actual user needs in its operational environment "
            "(validation). Verification covers unit/API/DB/e2e suites under C:\\HCM Airfare\\tests, "
            "MSSQL integrity on HCM_Airfare_Management, SPA trailingSlash "
            "307 fallback, apiPath prefix hygiene, and OWASP ASVS/WSTG red-team probes. Validation "
            "covers live Playwright against FastAPI :3389 + web_dist_next, Employee Master and "
            "Opening Balance edit/delete with If-Match optimistic concurrency, finance ledger/GL "
            "aliases, WhatsApp click-to-chat, and Local AI (Ollama) teach/train into knowledge_brain. "
            "GREEN baseline: no duplicate report versions — append docs/FULL_APP_FINAL_SHIP_REPORT.md. "
            "Confidence gates: silent zero-risk fixes vs human-reviewed proposal queue."
        ),
        "tags": (
            "vv verification validation ieee 1012 owasp asvs wstg red team systematic "
            "playwright mssql merge pipeline employee master opening balance if-match "
            "local ai ollama knowledge brain ship report"
        ),
    },
    {
        "id": "fact_employee_ob_crud",
        "title": "Employee Master and Opening Balance edit/delete",
        "text": (
            "Employee Master PUT/DELETE /v1/employees/{id} require If-Match with the row version. "
            "Employee version is application-managed (no SQLAlchemy version_id_col). Opening "
            "balances use PUT/DELETE /v1/opening-balances/{id} with If-Match; delete is permanent "
            "so employee+year can be reused; transaction_lock_days does not block OB delete. "
            "UI keeps Actions sticky-right with Edit/Delete affordances and testids."
        ),
        "tags": "employee master opening balance edit delete if-match version crud sticky actions",
    },
    {
        "id": "fact_local_ai_online",
        "title": "Local AI online and learn path",
        "text": (
            "Local AI prefers free Ollama at AIRFARE_AI_OLLAMA_BASE_URL (default 127.0.0.1:11434) "
            "with model qwen2.5:3b-instruct. GET /v1/ai/llm/status reports ollama.online. "
            "POST /v1/ai/support/train upserts product knowledge + DOMAIN_FACTS into MSSQL "
            "learning events / knowledge_brain (works even if chat LLM is briefly offline). "
            "AI Insights: Check status → Teach Atlas → ask V&V / process questions."
        ),
        "tags": "local ai ollama online teach train support knowledge brain llm status",
    },
]


@dataclass
class KnowledgeHit:
    id: str
    source: str
    title: str
    text: str
    score: float
    route: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "route": self.route,
            "source": self.source,
            "title": self.title,
            "text": self.text,
            "score": round(self.score, 4),
        }


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.casefold())


def _with_tokens(docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for doc in docs:
        if "_tokens" not in doc:
            doc["_tokens"] = _tokens(doc["text"])
    return docs


# The curated user guide outranks engineering notes that mention the same terms.
# domain_fact / product_capability are curated Atlas truth — outrank long help excerpts.
_SOURCE_BOOST = {
    "domain_fact": 1.45,
    "product_capability": 1.25,
    "module_catalog": 1.2,
    "help_guide": 1.15,
    "screen": 1.3,
    "api": 0.4,
    "schema": 0.5,
}
_HIT_CHARS = {"help_guide": 1000, "help_doc": 1000, "system": 1800, "screen": 1400}
# "What is OUR accrual frequency?" asks for the live value, which only the system sources hold.
_LIVE_VALUE = re.compile(
    r"\b(our|current(ly)?|configured|set to|value of|right now|today|how many|count)\b", re.IGNORECASE
)
_LIVE_BOOST = {"help_guide": 1.25, "system": 2.0, "screen": 1.1, "api": 0.4, "schema": 0.5}
# Reciprocal Rank Fusion constant (Cormack et al. 2009): fuses by rank, so keyword and
# embedding scores need no calibration against each other.
_RRF_K = 60


def _build_static_docs() -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    for fact in DOMAIN_FACTS:
        docs.append(
            {
                "id": fact["id"],
                "source": "domain_fact",
                "title": fact["title"],
                "text": f"{fact['title']}. {fact['text']} {fact.get('tags', '')}",
            }
        )
    for mod in MODULE_CATALOG:
        docs.append(
            {
                "id": f"module:{mod['id']}",
                "source": "module_catalog",
                "title": mod["title"],
                "text": f"{mod['title']} route {mod['route']}. {mod['summary']}",
            }
        )
    for cap in PRODUCT_CAPABILITIES:
        rules = " ".join(cap.get("rules") or [])
        apis = " ".join(cap.get("apis") or [])
        docs.append(
            {
                "id": f"cap:{cap['id']}",
                "source": "product_capability",
                "title": cap["area"],
                "text": f"{cap['area']}. {cap['summary']} Rules: {rules}. APIs: {apis}. "
                f"Keywords: {' '.join(cap.get('keywords') or [])}",
            }
        )
    for table, meta in TABLES.items():
        cols = " ".join(sorted(meta.get("columns") or []))
        docs.append(
            {
                "id": f"table:{table}",
                "source": "schema",
                "title": f"MSSQL table {table}",
                "text": f"Table {table} columns {cols}. soft_delete={meta.get('soft_delete')}. "
                f"schema {SCHEMA_VERSION}",
            }
        )
    return _with_tokens(docs)


_STATIC_DOCS = _build_static_docs()


def _learning_docs(session: Session | None, limit: int = 300) -> list[dict[str, str]]:
    if session is None:
        return []
    try:
        rows = session.scalars(
            select(AiLearningEventRow)
            .where(
                # Open questions and unconfirmed help answers are not knowledge.
                AiLearningEventRow.event_type != "knowledge_gap",
                or_(
                    AiLearningEventRow.event_type != "help_answer",
                    AiLearningEventRow.outcome == "success",
                ),
            )
            .order_by(AiLearningEventRow.created_at.desc())
            .limit(limit)
        ).all()
    except Exception:  # noqa: BLE001
        return []
    docs: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        details = row.details if isinstance(row.details, dict) else {}
        if row.event_type == "help_answer":
            question = str(details.get("question") or "").strip()
            key = ("help_answer", question.lower())
            if not question or key in seen:
                continue
            seen.add(key)
            docs.append(
                {
                    "id": f"learn:help_answer:{row.id}",
                    "source": "ai_learning_events",
                    "title": f"Confirmed answer: {question[:120]}",
                    "text": f"Question: {question} Answer: {str(details.get('answer') or '')[:1500]}",
                }
            )
            continue
        key = (f"{row.event_type}:{row.check_code}", row.summary)
        if key in seen:
            continue
        seen.add(key)
        docs.append(
            {
                "id": f"learn:{row.check_code}:{row.id}",
                "source": "ai_learning_events",
                "title": f"{row.event_type}:{row.check_code}",
                "text": f"{row.summary} outcome={row.outcome} type={row.event_type}",
            }
        )
    return docs


def _bm25_rank(
    query: str,
    docs: list[dict[str, Any]],
    *,
    k1: float = 1.5,
    b: float = 0.75,
    boost: dict[str, float] | None = None,
) -> list[KnowledgeHit]:
    boost = _SOURCE_BOOST if boost is None else boost
    q_tokens = _tokens(query)
    if not q_tokens or not docs:
        return []
    doc_tokens = [d.get("_tokens") or _tokens(d["text"]) for d in docs]
    lengths = [len(t) or 1 for t in doc_tokens]
    avgdl = sum(lengths) / len(lengths)
    df: Counter[str] = Counter()
    for toks in doc_tokens:
        df.update(set(toks))
    n = len(docs)
    hits: list[KnowledgeHit] = []
    for doc, toks, dl in zip(docs, doc_tokens, lengths, strict=True):
        tf = Counter(toks)
        score = 0.0
        for term in q_tokens:
            if term not in tf:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            freq = tf[term]
            score += idf * (freq * (k1 + 1)) / (freq + k1 * (1 - b + b * dl / avgdl))
        if score > 0:
            hits.append(
                KnowledgeHit(
                    id=doc["id"],
                    source=doc["source"],
                    title=doc["title"],
                    text=doc["text"][: _HIT_CHARS.get(doc["source"], 600)],
                    score=score * boost.get(doc["source"], 1.0),
                    route=doc.get("route", ""),
                )
            )
    hits.sort(key=lambda h: h.score, reverse=True)
    return hits


def _semantic_rank(query: str, docs: list[dict[str, Any]]) -> list[KnowledgeHit]:
    from airfare_management.ai_agent.semantic_index import get_index

    index = get_index()
    if index is None:
        return []
    try:
        found = index.search(query, docs)
    except Exception:  # noqa: BLE001
        return []
    return [
        KnowledgeHit(
            id=doc["id"],
            source=doc["source"],
            title=doc["title"],
            text=doc["text"][: _HIT_CHARS.get(doc["source"], 600)],
            score=score,
            route=doc.get("route", ""),
        )
        for doc, score in found
    ]


def _fuse(rankings: list[list[KnowledgeHit]], boost: dict[str, float]) -> list[KnowledgeHit]:
    """Reciprocal Rank Fusion of several rankings, then the source boost."""
    scores: dict[str, float] = {}
    by_id: dict[str, KnowledgeHit] = {}
    for ranking in rankings:
        for rank, hit in enumerate(ranking):
            scores[hit.id] = scores.get(hit.id, 0.0) + 1.0 / (_RRF_K + rank + 1)
            by_id.setdefault(hit.id, hit)
    fused = [
        KnowledgeHit(
            id=hit.id,
            source=hit.source,
            title=hit.title,
            text=hit.text,
            score=scores[doc_id] * 100 * boost.get(hit.source, 1.0),
            route=hit.route,
        )
        for doc_id, hit in by_id.items()
    ]
    fused.sort(key=lambda h: h.score, reverse=True)
    return fused


def recall(
    query: str,
    *,
    session: Session | None = None,
    limit: int = 8,
    semantic_query: str | None = None,
) -> dict[str, Any]:
    """Retrieve local knowledge: keyword (BM25) and meaning (embedding) rankings fused by rank."""
    from airfare_management.application.help_knowledge import help_docs

    docs = list(_STATIC_DOCS) + _with_tokens(help_docs(session)) + _learning_docs(session)
    topical = " ".join(t for t in _tokens(query) if t not in _QUERY_STOPWORDS)
    hits: list[KnowledgeHit] = []
    seen: set[tuple[str, str]] = set()
    boost = _LIVE_BOOST if _LIVE_VALUE.search(query) else _SOURCE_BOOST
    keyword = _bm25_rank(topical or query, docs, boost=boost)[:40]
    meaning = _semantic_rank(semantic_query or query, docs)
    ranked = _fuse([keyword, meaning], boost) if meaning else keyword
    for hit in ranked:
        if (hit.source, hit.title) in seen:
            continue
        seen.add((hit.source, hit.title))
        hits.append(hit)
        if len(hits) >= limit:
            break
    return {
        "knowledge_version": KNOWLEDGE_VERSION,
        "schema_version": SCHEMA_VERSION,
        "corpus_size": len(docs),
        "retrieval": "hybrid" if meaning else "keyword",
        "hits": [h.as_dict() for h in hits],
        "answer_context": "\n\n".join(f"- **{h.title}**: {h.text}" for h in hits),
    }


def brain_stats(session: Session | None = None) -> dict[str, Any]:
    from airfare_management.application.help_knowledge import help_stats

    caps = as_public_capabilities()
    schema = as_public_dict()
    learn_n = 0
    if session is not None:
        try:
            from sqlalchemy import func

            learn_n = int(
                session.scalar(select(func.count()).select_from(AiLearningEventRow)) or 0
            )
        except Exception:  # noqa: BLE001
            learn_n = 0
    return {
        "mode": "local_knowledge_brain",
        "knowledge_version": KNOWLEDGE_VERSION,
        "schema_version": SCHEMA_VERSION,
        "static_docs": len(_STATIC_DOCS),
        "domain_facts": len(DOMAIN_FACTS),
        "modules": len(MODULE_CATALOG),
        "capabilities": len(PRODUCT_CAPABILITIES),
        "schema_tables": len(schema.get("tables") or {}),
        "learning_events": learn_n,
        "help_library": help_stats(session),
        "principles": caps.get("agent_principles"),
        "research_stack": [
            "Think-Plan-Act planner",
            "BM25 local knowledge recall",
            "Help library (user guide, runbooks, process docs) in MSSQL ai_help_chunks",
            "DuckDuckGo + allowlisted web research",
            "Optional Ollama local LLM synthesis (free)",
            "Optional DeepSeek OpenAI-compatible API (when key set)",
            "sklearn ML suite with rule fallbacks",
            "MSSQL learning store ai_learning_events",
        ],
    }
