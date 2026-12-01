# FULL APPLICATION VERIFICATION — Final Report

**Re-verified:** 2026-09-16 12:15 Asia/Bahrain  
**Overall verdict: GREEN**

Runtime: `http://127.0.0.1:3389` · Evolution `:8080` · MSSQL `HCM_Airfare_Management`

> **2026-09-19 update — Merge & dedupe removed:** Admin utility `merge-dedupe` / `/tools/merge-files` is no longer part of the product (UI, API, `merge_dedupe.py`, CLI, and merge-only tests deleted). Historical rows below that mention merge reflect the pre-removal GREEN run; do not treat them as current requirements.

---

## 1. Database (MSSQL only)

| Check | Result | Detail |
|-------|--------|--------|
| No SQLite / mocks in runtime | PASS | `mssql+pyodbc://…/HCM_Airfare_Management` |
| Dialect | PASS | `mssql` |
| Tables | PASS | 52 |
| Foreign keys | PASS | 48 |
| Orphans (employees→companies, tickets→employees, loans→employees, **tt_attendance_day**→employees) | PASS | all 0 |
| FK parent supporting indexes | PASS | **0 missing** (`ensure_fk_indexes_mssql.py`: nothing to create) |

### Bugs previously found (still fixed)

| Bug | Root cause | Fix |
|-----|------------|-----|
| 18 FK columns without supporting index | Indexes never created on FK parent cols | `IX_*_fk` indexes created; remaining=0 |
| Orphan check used `tt_attendance_days` | Wrong table name vs live schema `tt_attendance_day` | Probe corrected in `full_app_mssql_true_mode_vv.py` |

---

## 2. Backend

| Area | Result |
|------|--------|
| `/health/live` | PASS |
| Auth invalid → 401 | PASS |
| Auth valid + `/auth/me` | PASS |
| Bad JWT → 401 | PASS |
| Screen APIs (dashboard, employees, OB, loans, ESS, rates, tickets, lookups, users, audit, settings, preferences, documents, report-templates, backups, TT health/days/shifts/alerts) | ALL PASS |
| Reports: hcm-attendance, latecomers, absences, missing-punch, employee-summary, department-summary | ALL PASS |
| Periods: today / this_week / this_month / last_week / last_month | ALL PASS |
| Export XLSX (`PK`) + PDF (`%PDF`) | PASS |
| Multi-company | PASS (1 company present — cross-leak N/A) |
| Merge-dedupe API | PASS (in=8 out=5 dups=3) |
| Merge download sorted unique | PASS |
| Bad `chunk_lines=0` → 422 `invalid_chunk` | PASS |
| WhatsApp notify on merge | PASS → `97339999635` with counts + download link |

Full matrix: `docs/FULL_APP_MSSQL_TRUE_MODE.md`

---

## 3. Frontend

| Check | Result |
|-------|--------|
| Routes HTTP 200 (login, dashboard, employees, time-tracking, reports, settings, backups) | ALL PASS |
| `tools/merge-files` / merge-dedupe API | **REMOVED — expect 404** |
| Playwright frontend-smoke | PASS (2/2) |
| Playwright Merge Files E2E (upload→merge→counts→download content) | PASS |

---

## 4. WhatsApp (Evolution)

| Check | Result |
|-------|--------|
| Delivered after merge | PASS |
| Correct target + counts in message | PASS (`Files: 3`, `Records in: 8`, `Unique out: 5`, `Duplicates removed: 3`, download URL) |

---

## 5. Cleanup

| Deleted this run | Why safe |
|------------------|----------|
| `C:\Airfare_Allowance\test-results\` | Playwright artifacts only |

**Canonical kept:**
- Library: `C:\HCM Airfare\src\airfare_management\application\merge_dedupe.py`
- CLI: `C:\HCM Airfare\scripts\merge_dedupe_large_files.py`
- Tests: `C:\HCM Airfare\tests\` (`run_all.bat`)

Post-cleanup full V&V: **GREEN**

---

## 6. Suite summary

| Suite | Result |
|-------|--------|
| Full app MSSQL true-mode | **GREEN** |
| Merge T1–T10 | **GREEN (10/10)** |
| Playwright UI | **GREEN (3/3)** |
| Post-cleanup re-run | **GREEN** |

**RED-TEAM:** invalid auth, bad JWT, bad chunk_lines, low-RAM merge chunks, cross-file dups, CRLF/LF — all handled; no silent failures observed.

---

## 7. Consolidation (2026-09-16 ~13:46 Asia/Bahrain) — ONE system

**Overall verdict after reorganization: GREEN** (`tests\run_all.bat` exit 0)

### What moved / merged / deleted

| Action | Path |
|--------|------|
| MOVED → `tests/api/` | `full_app_mssql_true_mode_vv.py`, merge/TT/WA true-mode V&V, verify_*, redteam print scripts, reporting SQL tests |
| MOVED → `tests/db/` | `check_db_state.py` |
| ADDED | `tests/unit/test_merge_dedupe_t1_t10.py` (T1–T10) |
| ADDED | `tests/db/mssql_integrity_check.py` |
| ADDED | `tests/e2e/merge-files.spec.ts`, `helpers.ts`, `ui-alignment.spec.ts` |
| ADDED | `tests/data/merge/{f1,f2,f3}.txt` |
| ADDED | `tests/run_all.bat` (ONE command) |
| ADDED | `tests/api/redteam_structure.py` |
| ADDED | root `requirements.txt` |
| ADDED | `scripts/merge_dedupe_large_files.py` (HCM canonical CLI) |
| MOVED → `var/logs/` | floating root logs (`.tmp_verify_full.json`, `atlas-api-start*.log`, `uvicorn-3389.log.err`) |
| UPDATED (thin redirect) | `C:\Airfare_Allowance\scripts\merge_dedupe_large_files.py`, `test_merge_dedupe_large_files.py` → HCM |
| UPDATED | Playwright: removed SQLite `e2e.db` invent; true-mode uses live `:3389` + MSSQL |
| UPDATED | `database.py`: forbid persistent SQLite; `:memory:` only with `AIRFARE_ALLOW_SQLITE_MEMORY=1` |
| UPDATED | UI spacing system + responsive shell (mobile Menu, `min-w-0`, table scroll) → redeployed `web_dist_next` |

### One-database proof

| Check | Result |
|-------|--------|
| Live config target | `mssql+pyodbc://…/HCM_Airfare_Management` only |
| Integrity suite | 52 tables · 48 FKs · 0 orphans · 0 missing FK indexes |
| Red-team scan | no persistent SQLite second DB; only `HCM_Airfare_Management` name |

### UI alignment screenshots

| Suite | Result |
|-------|--------|
| Desktop + narrow (login, dashboard, employees, time-tracking, reports, settings, backups) | PASS (merge-files removed — expect 404) |
| Screenshots | `tests/reports/ui_screenshots/*.png` |
| Report | `tests/reports/ui_alignment.md` |

### Suite results (`tests\run_all.bat`)

| Suite | Result |
|-------|--------|
| UNIT merge T1–T10 | **GREEN (10/10)** |
| DB MSSQL integrity | **GREEN** |
| API full-app MSSQL V&V | **GREEN** (incl. merge+WA+422) |
| E2E Playwright merge + UI align | **GREEN (17/17)** |
| REDTEAM structure (foreign CWD, layout, one DB) | **GREEN** |

### Report rule (locked)

- Ship report: **update this file only** — append dated sections; never `*_v2` / `*_final2`.
- Test outputs: **update** under `tests/reports/` only.

**Canonical merge pipeline (single):** `airfare_management.application.merge_dedupe.run_pipeline` ← CLI + admin API.

---

## 8. Systematic V&V + Red-Team (2026-09-16 ~13:58 Asia/Bahrain)

**Frameworks (online research):**
- [IEEE 1012-2024](https://standards.ieee.org/ieee/1012/7324/) — Verification (built correctly) vs Validation (fulfills needs in ops env)
- [OWASP ASVS](https://owasp.org/www-project-application-security-verification-standard/) — auth/session/API/input controls
- [OWASP WSTG](https://owasp.org/www-project-web-security-testing-guide/latest/) — ATHN / SESS / AUTHZ / INPV / APIT attack procedures

**Tools used:** `tests\api\vv_redteam_systematic.py`, `mssql_integrity_check.py`, merge T1–T10, Playwright merge+UI, live httpx against `:3389`

**Overall: GREEN** (after fix)

| Phase | Result | Notes |
|-------|--------|-------|
| Verification | PASS | MSSQL-only, 52/48/0/0, merge 10/10, structure red-team |
| Validation | PASS | health, auth, merge pipeline, TT week report, UI routes |
| Red-team | PASS | bad password/JWT, no-token merge, bad chunk 422, bad job_id 404 |
| Playwright E2E | PASS | 17/17 |

### Finding (found → fixed → retested)

| ID | Issue | Fix | Retest |
|----|-------|-----|--------|
| RT-job-id | Merge download accepted non-UUID / ambiguous path tokens (probe returned 200 before harden) | UUID regex gate + `Path.resolve()` + `relative_to(merge_root)` on download/status | `..`, `not-a-real-job`, nil UUID → **404** |

Evidence: `tests/reports/VV_REDTEAM_SYSTEMATIC.md` · Canvas: `vv-redteam-systematic.canvas.tsx`

---

## 9. Frontend + Backend V&V (2026-09-16 14:05 Asia/Bahrain)

**Overall: GREEN**

| Layer | Suite | Verdict |
|-------|-------|---------|
| Backend — Verification | MSSQL integrity (52/48/0/0) | GREEN |
| Backend — Verification | Merge T1–T10 | GREEN (10/10) |
| Backend — Validation | Full-app true-mode (auth, screens, reports, merge+WA, exports) | GREEN |
| Backend — Red-team | Systematic VV (ATHN/SESS/AUTHZ/INPV) | GREEN |
| Frontend — Validation | Playwright merge E2E + UI alignment (desktop+narrow) | GREEN (17/17) |

Report: `tests/reports/FRONTEND_BACKEND_VV.md`

---

## 10. Bugs & linkings fix + retest (2026-09-16 ~14:20 Asia/Bahrain)

**Research:** Next.js `trailingSlash: true` + FastAPI SPA static export ([Next trailingSlash](https://nextjs.org/docs/app/api-reference/config/next-config-js/trailingSlash), FastAPI static/frontend docs).

### Fixes applied

| Bug / linking issue | Fix |
|---------------------|-----|
| Client nav/links without trailing `/` (static export) | `lib/paths.ts` `appPath()`; nav, login, dashboard, finance, reports, layout, year-end |
| `download()` / `api()` double-`/v1` or missing `/v1` | `apiPath()` normalizes `/v1…`, absolute URLs, `/admin…` |
| SPA bare routes served inconsistently | `spa_fallback` **307 → `/path/`** when `index.html` exists |
| Broken aliases `/v1/finance/ledger`, `/v1/gl/accounts` → 404 | Compatibility routes → ledger-report / accounts |
| Merge `download_path` missing `/v1` prefix | Now returns `/v1/admin/merge-dedupe/{id}/download` |

### Retest **GREEN**

| Suite | Result |
|-------|--------|
| Linking V&V (`tests/api/linking_vv.py`) | GREEN (slash 307, finance aliases, merge download) |
| MSSQL integrity | GREEN |
| Merge T1–T10 | GREEN |
| Full-app true-mode | GREEN |
| Systematic red-team VV | GREEN |
| Playwright merge + UI | GREEN 17/17 |

Evidence: `tests/reports/LINKING_VV.md`

---

## 11. Employee / Opening Balance CRUD + Local AI V&V teach (2026-09-16 ~14:45 Asia/Bahrain)

### Root causes fixed

| Area | Cause | Fix |
|------|-------|-----|
| Employee Master edit/delete | `EmployeeRow.__mapper_args__ version_id_col` + manual `version += 1` → SQLAlchemy `StaleDataError` on flush | Removed `version_id_col`; If-Match remains application-managed |
| Opening Balance delete | `transaction_lock_days` blocked deletes of legacy imported rows | Lock check removed from OB delete (edit already unlocked); permanent delete retained |
| Opening Balance edit validation | `opening_days` / `paid_days` capped at 60 rejected legacy rows | API + UI allow 0–365 |
| Actions affordance | Wide tables scrolled Actions off-screen (icon-only) | Sticky end Actions column + labeled Edit/Delete + testids |
| Local AI learn V&V | Brain lacked systematic V&V / CRUD / Ollama facts | `DOMAIN_FACTS` + `KNOWLEDGE_VERSION` → `atlas-hcm-local-brain-v12`; Teach trains brain then asks V&V |

### Live retest **GREEN** (`scripts/_tmp_vv_emp_ob_ai.py` + unit CRUD)

| Check | Result |
|-------|--------|
| `PUT /v1/employees/{id}` If-Match | 200, version +1 |
| `PUT /v1/opening-balances/{id}` If-Match | 200, version +1 |
| Disposable OB create → delete | 201 → 204 |
| `GET /v1/ai/llm/status` | `ollama.online=true` (`qwen2.5:3b-instruct`) |
| `POST /v1/ai/support/train` | 200, knowledge `v12` |
| `tests/unit/test_employee_crud.py` | 5 passed |
| UI build → `web_dist_next` | Deployed; API recycled on :3389 |

Hard-refresh the browser (Ctrl+F5) on Employees, Opening Balances, and AI Insights.

---

## 12. Allocation edit attachments + Save without WhatsApp (2026-09-16 ~15:10 Asia/Bahrain)

**Research baseline:** PeopleSoft Fluid / Oracle Expenses (Save for Later vs Submit), greytHR (Save to Drafts after attachments), SAP Travel (draft + header attachments), Viewpoint (attachments on Edit Expense Receipt). Pattern: **attachments always on edit**; **notify is opt-in**.

### Fixes

| Need | Change |
|------|--------|
| Edit shows attachments | Moved Ticket / Leave uploads out of WhatsApp checkbox; always visible; wide dialog |
| Second screen Save without WA | Dual actions: **Save ticket** + **Issue & WhatsApp**; API `notify_whatsapp` on `/allocations/issue` |
| Alert / save / edit / print | Toasts for Saved / Printed / Attachment saved / WA outcomes; Edit footer: Cancel · Print · Save · Save & WhatsApp |
| Local AI | `fact_allocation_save_edit_print` + knowledge `v13` |

### V&V notes

- Verification: API no longer requires Manager WhatsApp unless `notify_whatsapp=true`.
- Validation: Edit modal matches operational need (see attachments without enabling WA).

---

## 13. Attachment list + WhatsApp Ticket/Leave docs (2026-09-16 ~15:50 Asia/Bahrain)

**V&V finding:** UI always showed **0 on file** because `GET /v1/attachments` did not exist (only POST). WhatsApp fan-out sent A4 PDF only — not `ticket_receipt` / `leave_settlement`.

### Fixes
| Gap | Fix |
|-----|-----|
| List/download | `GET /v1/attachments?entity_id=` (+ optional `entity_type`), `GET /v1/attachments/{id}/content` |
| Edit visibility | FE lists all ticket-scoped docs with labels + Download; shows load errors |
| WhatsApp docs | `_load_ticket_whatsapp_docs` + `_fanout_whatsapp_pdf(extra_docs=…)` sends Ticket + Leave after A4 |

### Live checks
LIST 200 · upload leave 201 · download 200 · helper loads both kinds · UI markers deployed.

---

## 14. REMOVAL — Merge & dedupe admin utility (2026-09-19)

**Merge & dedupe** was an orphan streaming external-sort tool for large text/CSV — **not** part of airfare HCM. Fully removed from UI, API, library, CLI, tests, and docs.

| Removed | Path |
|---------|------|
| UI route | `atlas-next/app/(app)/tools/merge-files/` |
| i18n | `nav.mergeFiles` (EN/AR) |
| Library | `src/airfare_management/application/merge_dedupe.py` |
| CLI | `scripts/merge_dedupe_large_files.py` |
| Unit/E2E | `tests/unit/test_merge_dedupe_t1_t10.py`, `tests/e2e/merge-files.spec.ts`, merge sample data |
| Docs | `MERGE_DEDUPE_*` under Allowance `docs/` |

Historical ship-report rows that mention merge are **superseded**. Linking/full-app/red-team V&V now assert merge endpoint **404** and omit `/tools/merge-files/`.

