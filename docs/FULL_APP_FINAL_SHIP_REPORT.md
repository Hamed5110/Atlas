# FULL APPLICATION VERIFICATION — Final Report

**Re-verified:** 2026-09-16 12:15 Asia/Bahrain  
**Overall verdict: GREEN** (historical; see merge removal note)

Runtime: `http://127.0.0.1:3389` · Evolution `:8080` · MSSQL `HCM_Airfare_Management`

> **2026-09-19 — Merge & dedupe removed:** Admin utility `merge-dedupe` / `/tools/merge-files` is **not** part of the product. Historical rows below that claim merge UI/API **HTTP 200** are superseded — expect **HTTP 404** for `/v1/admin/merge-dedupe*` and omit `/tools/merge-files` from route checks.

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
| `tools/merge-files` / merge-dedupe API | **REMOVED — expect 404** (do not require GREEN 200) |
| Playwright frontend-smoke | PASS (2/2) |
| Playwright Merge Files E2E (upload→merge→counts→download content) | **N/A — merge removed** |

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
| Desktop + narrow (login, dashboard, employees, time-tracking, reports, settings, backups) | PASS (merge-files route removed — expect 404) |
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

## REMOVAL — Merge & dedupe admin utility (2026-09-19)

**Merge & dedupe** was an orphan streaming external-sort tool for large text/CSV — **not** part of airfare HCM. Fully removed.

| Removed | Path |
|---------|------|
| UI route | `atlas-next/app/(app)/tools/merge-files/` |
| i18n | `nav.mergeFiles` (EN/AR) |
| Library | `application/merge_dedupe.py` |
| CLI | `scripts/merge_dedupe_large_files.py` (+ Allowance redirect) |
| Tests | `test_merge_dedupe_t1_t10.py`, `merge-files.spec.ts`, `merge_dedupe_e2e_true_mode_vv.py`, merge sample data |
| Docs | `MERGE_DEDUPE_*.md/json` |

Historical sections above that mention merge are **superseded** by this removal. V&V scripts now assert `/v1/admin/merge-dedupe` returns **404** and omit merge UI routes.

