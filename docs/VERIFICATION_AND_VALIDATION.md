# Verification & Validation framework

Two questions decide whether a release ships:

* **Verification — "did we build it right?"** Every requirement has an automated test that
  fails when the behaviour breaks.
* **Validation — "did we build the right thing?"** Each requirement traces back to a real user
  need (a request, a screenshot, a production error), and the live system is checked against it
  after deploy.

The traceability matrix below is the contract. A change is not done until its row exists, its
tests pass, and the release gate is green.

## 1. Lifecycle (applied to every change)

| Step | Output | Gate |
| --- | --- | --- |
| 1. Capture the need | User words / error id (`/v1/admin/errors`) recorded in the matrix | Need is specific and observable |
| 2. Specify | Acceptance criteria written as "given / when / then" in the test name | Reviewer can tell pass from fail |
| 3. Build | Code through existing API handlers (one source of business rules) | Lint baseline not worse |
| 4. Verify | Integration tests (API) + source-contract tests (UI) | All green, no new skips |
| 5. Release | Build, back up, deploy, restart | `/health` and `/ready` OK |
| 6. Validate | Live smoke on 3389 + error journal review after 24 h | No new 5xx; 4xx explained |

## 2. Requirements traceability matrix

| ID | User need (validation) | Requirement (verification) | Tests |
| --- | --- | --- | --- |
| EMP-1 | "error while trying to save employee" | Edit form payload round-trips; no unknown fields; clearing dates/numbers works | `tests/integration/test_employee_scenarios.py` |
| EMP-2 | No duplicate employee codes | Same code (any case) in one company → 409 `duplicate_employee_code` with holder name | `test_employee_scenarios.py::*duplicate*` |
| EMP-3 | Deleted employee codes | Reuse allowed when the DB index is filtered; otherwise 409 `employee_code_retired` explains why | `test_employee_scenarios.py::*retired*`, `*reuse*` |
| EMP-4 | Safe concurrent edits | Stale `If-Match` → 409; missing → refused; code immutable on edit | `test_employee_scenarios.py` |
| ERR-1 | "review errors and fix" | Every 4xx/5xx (except 401) journaled with route, status, code, fields, correlation id — never request bodies | `tests/integration/test_error_journal.py` |
| ERR-2 | Errors survive restarts | Journal persisted to rotating JSONL and reloaded | `test_error_journal.py::*rotation*` |
| ERR-3 | Unhandled crash is diagnosable | 500 returns problem JSON with correlation id; journaled | `test_error_journal.py::*crash*` |
| XLS-1 | "every screen should have import and export from Excel" | Each list screen shows Export; importable data also shows Import | `atlas-next/tests/excel-everywhere.test.mjs` |
| XLS-2 | Export is re-importable (Odoo "import-compatible export") | Export → preview gives UNCHANGED for every row | `test_data_exchange.py::*round_trip*` |
| XLS-3 | Template guides the user (greytHR / Zoho) | Template header = import columns; required headers red; Instructions sheet | `test_data_exchange.py::test_template_*` |
| XLS-4 | Verify before saving (Odoo "Test") | Preview runs real handlers inside a savepoint and leaves no data | `test_data_exchange.py::test_lookup_import_preview_commit_round_trip` |
| XLS-5 | No half-imported files | Commit is all-or-nothing; any error → nothing saved, rows returned with reasons | `test_data_exchange.py::test_commit_is_all_or_nothing` |
| XLS-6 | Control over overwrite | Modes: add+update, add only, update only | `test_data_exchange.py::test_insert_only_and_update_only_modes` |
| XLS-7 | Clear error feedback | Per-row messages, duplicate keys in file flagged, error workbook download | `test_duplicate_keys_*`, `test_invalid_cells_*`, `test_error_report_*` |
| XLS-8 | Security | Role gate per dataset (export vs import), handler role re-checked, no password hashes, formula-injection cells stored as text (OWASP CSV injection) | `test_role_gates_on_import`, `test_users_export_*`, `test_formula_cells_*` |
| XLS-9 | Accountability | Export and import write `DataExchange` audit rows; row changes audited by ORM events | `test_export_and_import_are_audited` |
| XLS-10 | Ledger safety | Tickets, loans, ESS, users, audit are export-only (they post to finance or need passwords) | `test_export_only_dataset_refuses_template_and_import` |
| RPT-1 | Report designer saves | Dataset is a known report name; invalid → 422 | `tests/integration/test_report_designer_contract.py` |
| IMP-1 | Existing importers keep working | Employees / opening balances / commissions export → re-import clean | `tests/integration/test_import_export_round_trip.py` |
| WRK-1 | "What should I do today?" (Zoho Approvals, greytHR Action Center, BambooHR Inbox) | One role-scoped list: ESS to review, tickets waiting, passport/visa inside 60 days, leave overdue or due back, loan instalments overdue or due within 7 days. Settled, deferred, inactive and already-issued rows stay out. Each row opens that record: the employee, the ESS request, the ticket document, or the loan. | `tests/unit/test_work_inbox.py`, `atlas-next/tests/work-inbox.test.mjs` |
| OPN-1 | Bring forward a loan that is already part-paid (greytHR / Zoho: original amount + recovered) | Schedule uses the original amount. The balance is principal minus already paid. The ledger debits loan receivable and credits opening equity for that balance only — cash is not posted. The brought-forward receipt cannot be edited. Importing the same loan again does nothing. | `tests/integration/test_opening_loans.py` |
| UI-1 | Choose a look that suits the office (CRMate-style cream with honey, or lavender with lime) without losing readability | Two new themes: Honey Cream (light cream sidebar, honey selected row, orange warnings so they never read as the gold brand) and Lavender Lime (lavender page, deep violet sidebar, lime highlight). The generator solves every text and icon colour; all 14 themes pass WCAG 2.1 AA on 54 colour pairs each, and the build fails otherwise. Light sidebars use dark text, including the sign-in panel. The choice is still saved per user / company in MSSQL. Honey Cream and Lavender Lime are the first choices after the default. A click paints immediately, and a preferences read that overlapped the save cannot put the old theme back (cache epoch plus the in-flight read is cancelled). Confirm on this machine (port 3389) before the next installer. | `atlas-next/tests/theme-runtime.test.mjs`, `tests/unit/test_preference_epoch_cache.py`, `atlas-next/tests/design-system-contract.test.mjs`, `node scripts/generate-theme.mjs --audit` |
| PKG-1 | Update another server without touching its data | Installer 3.0.8 adds reboot-surviving Evolution (scheduled task **ATLAS Evolution 8080**, hardened `start-evolution.ps1` with `start:prod` when dist exists, status JSON), admin `POST /v1/admin/wa/ensure-local`, remote `AIRFARE_EVOLUTION_BASE_URL` UX, and Local AI ensure (Ollama :11434) in `start-service.ps1`; package with `-IncludeOllama`. Upgrade still: COPY_ONLY backup, program files replaced, secrets/data kept. | `test_wa_security_hardening.py`; `release\ATLAS-HCM-3.0.8` (~3.0 GB with Ollama); EXE SHA-256 `08986f41c5ccfb14ecc6db1d5184d1458a787d259c66d7aef2a1b9d3a80c3728` |
| AI-1 | The Help assistant answers in everyday words, knows the new features, and can check the application | Help library includes a WhatsApp/Evolution chapter (from Evolution 2.x operator practice + ATLAS use): port 8080, PostgreSQL first, QR vs Evolution-offline, stale Connected → ForceRestart, remote Evolution URL, Start Evolution UI. Live check probes TCP 8080, welcome page, then instances; if 8080 is down it also checks PostgreSQL 5432 and says which to start. Key mismatch (401) is plain language with no secrets. `start-service.ps1` also starts Ollama when installed. Status/WhatsApp/figure questions stay read-only and role-scoped; how-to "pending" stays guide-only; live answers are never web-searched or cached. | `tests/unit/test_help_live_checks.py`, `docs/help/ATLAS_WhatsApp_Evolution_Guide.md`, `start-evolution.ps1`, `start-service.ps1` |
| WA-1 | WhatsApp heal / offline messages must match the real failure | When Evolution refuses the connection (WinError 10061), Heal returns `evolution_unreachable` and tells IT to run `start-evolution.ps1` — it must not ask for a QR scan and must not hardcode the lab instance `atlas-smoke-test`. When Evolution is up but the session is closed, the QR steps name the configured instance. Settings status shows a plain reach error (no raw WinError). Default instance name for new installs is `atlas` (existing `.env` still wins). | `tests/unit/test_time_tracking_redteam.py::test_rt30b_*`, `test_rt30c_*`; installer 3.0.6 |
| WA-2 | WhatsApp BFF must not widen attack surface | Production refuses the shipped webhook secret when Evolution is on. `media_url` accepts only `data:` or public `https` (no loopback/private/metadata). Path `instance_name` is allowlisted. Instance-list errors are friendly (no raw Evolution strings to HR). Global WhatsApp recipient prefs are omitted from `/preferences/effective` for non-staff. | `tests/unit/test_wa_security_hardening.py`; installer 3.0.7 |
| WA-3 | Evolution must survive reboot / support remote host | After restart, Evolution offline must be fixable without inventing a second API port: `start-evolution.ps1` registers **ATLAS Evolution 8080** (boot +90s + logon), prefers `npm run start:prod` when `dist` exists (official Docker ENTRYPOINT), writes `logs/evolution-status.json`, fails loud (exit 2) when npm/modules missing. Admin-only `POST /v1/admin/wa/ensure-local` runs the script only when `AIRFARE_EVOLUTION_BASE_URL` is localhost. Remote Evolution: set base URL + Evolution `SERVER_URL` on the other machine. | Live 8080 HTTP 200 + task registered 2026-11-21; `test_evolution_host_is_local`; Settings panel Start/Force buttons |
| RPT-3 | Two more ways to read any report, on screen and in the file | Share shows one line per group with each amount and that amount as a percent of the total. Ranked orders rows by the first amount, highest first, and adds a rank and a share. Excel and PDF use the same rows. A saved layout may be share or ranked. Ranked does not need a group column. No table change. | `tests/unit/test_report_views.py`, `atlas-next/tests/report-view-runtime.test.mjs` |
| RPT-2 | Attendance summaries a payroll clerk can use (Zoho Attendance Summary: worked, paid off, LOP, payable; quarter and year periods) | Employee and department summaries add Worked Days, Paid Off (weekly off + holiday), Leave (not treated as paid, because paid and unpaid leave are not stored), LOP Days and Payable Days. A half day is 0.5. Payable = worked + paid off. The attendance period list now includes this quarter, last quarter, this year, year to date and last year, with the same boundaries as the other reports. The muster grid stays one month. No table or preference change. | `tests/unit/test_tt_report_catalog.py`, `atlas-next/tests/tt-reports-catalog.test.mjs` |
| UI-4 | The upgraded feel is on every theme, and text stays on the audited colour | Cards and dialogs get a 3px edge in that theme's primary plus a deeper shadow. The selected menu row glows with that theme's indicator. The account mark is ringed with the sidebar, primary, and info colours. Primary buttons use the theme gradient, whose stops already keep the button label at 4.5:1. White glass is not used: on a dark theme the text is light, and light text on a white wash fails. Menu rows and cards move only when the device can hover and motion is allowed. No preference and no table changes. | `atlas-next/tests/theme-runtime.test.mjs` |
| UI-3 | Phone layout: bottom tabs, 44px fields, sheet actions. Every theme. | Below 1024px the four allowed destinations (Home, Tickets, People, Inbox, with fallbacks) sit in a bottom bar and More opens the existing menu. The bar hides while that menu is open, and page content clears it plus the home-indicator inset. Tab ink is the theme primary and muted text, because the sidebar's nav colours are solved for the sidebar and fail on a light page. Fields are 44px / 16px type under 1024px (40px / 14px above) so iOS does not zoom, labels sit 8px above, and an invalid field shakes 4px unless motion is reduced, with the error linked by aria. Dialog footers stack the last action full-width on a phone. Bars and sheet headers use the theme card colour, then glass, and drop the blur when transparency is reduced. No table or preference is added. | `atlas-next/tests/mobile-layout.test.mjs`, `atlas-next/tests/theme-runtime.test.mjs` |
| UI-2 | Enterprise Vibrant look, safe to add in an upgrade | A fifteenth theme: slate page, indigo actions, light sidebar, and a solved colour per menu group (analytics, finance, people, admin, alerts). The brief's raw fills fail WCAG as text (white on cyan is about 2.4:1), so those hexes are not used; the generator solves darker inks and the build fails if any of the 54 pairs drops below AA. Glass cards turn solid when the system asks for less transparency, and the menu does not slide when motion is reduced. Choosing it writes only the existing `ui.theme` preference. An unknown theme name still falls back to Arctic Sky, so an older server does not break. No table or row is added or changed. | `atlas-next/tests/theme-runtime.test.mjs`, `node scripts/generate-theme.mjs --audit` |
| DASH-2 | A dashboard row opens that record, not the whole list | Upcoming trips and recent tickets open that ticket's document. Passport and visa rows open that employee. An open-loan row opens that loan. The loan list shows the largest balances still to recover. | `tests/unit/test_dashboard_insights.py`, `tests/unit/test_work_inbox.py`, `atlas-next/tests/dashboard-links.test.mjs` |
| HIS-1 | See what changed on a person (BambooHR history, greytHR audit, Odoo chatter) | An edit stores the old and new value of each field that moved. Version numbers, timestamps, passwords, tokens and file contents are never stored. HR, managers and auditors can open the last 50 events on the employee. A staff login cannot. The employee list can also show people missing email, WhatsApp, passport or Bahrain ID — the fields travel and messaging need. | `tests/unit/test_audit_field_changes.py`, `tests/integration/test_employee_history.py`, `atlas-next/tests/employee-history.test.mjs` |

## 3. Excel import / export design

Compared with Zoho People, greytHR, Odoo and BambooHR importers:

* **Same layout both ways.** Export and template share column names, so users edit an export
  and upload it back (Odoo import-compatible export).
* **Natural keys, not database ids.** Rows match on business keys (code, date, scope) — the
  catalog lists them (`GET /v1/exchange`).
* **Verify → review → import.** Upload runs a dry run; the grid shows INSERT / UPDATE (with the
  changed fields) / UNCHANGED / ERROR; unchanged rows are unticked by default.
* **One rule book.** Every write calls the same API handler as the screen, in-process, with the
  user's own role check — the importer can never do more than the user could by hand.
* **Transaction safety.** A savepoint per file and per row; handler commits are blocked during
  an import; the commit re-validates and saves all rows or none.
* **Formats.** Dates as `YYYY-MM-DD` or `DD-MMM-YYYY`; times `HH:MM` or Excel time cells;
  Yes/No booleans; 10 MB and 5 000 rows per file.

## 4. Release gate (run in order)

1. `pytest tests --ignore=tests/api --ignore=tests/e2e --ignore=tests/load --ignore=tests/db -k "not mssql"`
2. `ruff check` on changed files — no new findings beyond the baseline.
3. `atlas-next`: `npx tsc --noEmit`, `node --test tests/*.test.mjs`, `npm run build`.
4. Back up `web_dist_next`, mirror the new build, restart the API task, poll `/health`.
5. Live smoke: `GET /v1/exchange`, export one dataset, preview a template (no commit).
6. After 24 h: `GET /v1/admin/errors/summary?hours=24` — every row is either fixed or explained.

## 5. Human-gated items (not automated)

None waiting. The employee-code index was applied on 2026-11-19 (`WHERE deleted_at IS NULL`;
rollback remains in `docs/runbooks/employee-code-index-proposal.sql`). Opening loans shipped
as OPN-1: the remaining balance credits opening equity, not cash.
