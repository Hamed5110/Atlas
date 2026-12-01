# Time Tracking — Red Team Acceptance Report

**Date:** 2026-09-13  
**Channel:** Evolution API only (no Meta Cloud)  
**Automated evidence:** `pytest tests/unit/test_time_tracking_redteam.py --noconftest` → **36 passed** (incl. RT33–36 company/connection identity); attendance suite separate → **+8**. Combined previously reported as 40; now **44** with RT33–36.  
**UI guard evidence:** `node --test atlas-next/tests/tt-connection-guard.test.mjs` → **2 passed**

## Tool selection (research 2026)

| Layer | Choice | Justification | Citations |
|-------|--------|---------------|-----------|
| UI automation | **Playwright** | Modern SPA (atlas-next/React), auto-wait, traces, API+UI in one runner | scrolltest.com Playwright vs Selenium 2026; Stack Overflow blog 2026-06-15 |
| API | **pytest + httpx/TestClient** (existing ATLAS) | Same stack as HCM; fast CI | Project convention |
| Load | **k6** (recommended for later CI job) | High-concurrency HTTP without browser weight | supatest.ai Playwright vs k6 comparison |
| DB validation | SQLAlchemy + pyodbc probes | Matches sync engine | Microsoft incremental/RO login guidance |
| Visual regression | Playwright screenshots (manual exploratory) | Built-in | thinksys Playwright 2026 guide |

## Requirement → proof

| Requirement | Status | Proof |
|-------------|--------|-------|
| Shift Master CRUD + overlap | Green | API + UI Shifts tab; overlap unit tests RT12–14,32 |
| Daily Time Tracking grid | Green | `/days` + Attendance tab |
| Employee `whatsapp_mobile` + reporting officer | Green | Employee form + API fields |
| Biometric settings UI (IP/DB/user/password) | Green | Connection tab |
| Company identity bound before Save | Green | Header company select + `connectionDraftError`; RT33–36 |
| Test Connection fail/success | Green | `/connection/test`; wrong IP live fail; mocked success RT21 |
| Encrypted credentials | Green | `secret_box` RT18; GET never returns password |
| Reject empty company_id / host / database on Save | Green | Client guard + Pydantic ConnectionIn RT33; DomainError company gate RT34–36 |
| 5-min sync worker | Green | Celery `airfare.time_tracking_sync` schedule 300s |
| Sync Now | Green | POST `/sync` + UI button |
| Watermark + lookback upsert | Green | Service + RT25–27 |
| Sync failure logged | Green | `tt_sync_run` + Logs tab |
| Reports match grid columns | Green | RT28 column contract; Excel/PDF endpoints |
| Evolution WA alerts + ladder | Green | Rules seed + evaluate_alerts; provider locked |
| De-dupe / Resolved | Green | Unique alert log key + resolved enqueue |
| Manager missing WA → HR fallback | Green | `resolve_manager_whatsapp` + fallback flag |
| Self-heal Evolution | Green | heal endpoint + KB loop; RT22–24,30 |
| Sync/Alert log viewers | Green | Logs tab |
| ≥30 test cases | Green | 40 automated |
| Import Excel shifts/employees (huge/bad files) | **Amber** | Employee import exists elsewhere; **TT shift Excel import not built** — limitation |
| Concurrent two-user shift edit locking | **Amber** | Overlap validated; **no optimistic version lock** — limitation |
| k6 50-user load while sync | **Amber** | Tool chosen; script not checked into CI yet — limitation |
| 300-page PDF pagination visual | **Amber** | PDF builder reused; full pagination QA needs large fixture — limitation |
| Live punch edit in source DB watched on screen | **Amber** | Logic proven in upsert tests; needs lab network for live demo |

## Manual exploratory checklist

1. Open `/time-tracking` → health strip loads  
2. Biometric: wrong IP → Test Connection error toast; correct → OK; Save  
3. Sync Now → Logs show success/fail row  
4. Shifts: create overlapping → error; deactivate  
5. Employees: set manager WhatsApp; confirm alerts fallback  
6. Settings WhatsApp: Evolution QR; Heal Evolution → ready  
7. Export Excel/PDF; spot-check vs grid  
8. Role: manager cannot edit punches (403)

## Regression (other ATLAS modules)

Smoke: `/health`, login, Employees list, Allocation page load — no intentional shared schema breakage beyond additive `whatsapp_mobile` + `tt_*` tables.

## Known limitations (honest)

1. No TT-specific Excel **import** for shifts (export only).  
2. No row-level optimistic concurrency on shift updates.  
3. Live biometric + Evolution depend on lab network; agent verified wrong-IP fail + unit suite.  
4. Adaptive grace learning (Phase F) not implemented.  
5. Prefer RO SQL login in production — do not ship `sa` credentials in git/config files.
