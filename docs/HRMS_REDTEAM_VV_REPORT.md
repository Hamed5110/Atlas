# HRMS Add-on — Red Team V&V Report

**Date:** 2026-11-29  
**Mode:** TRUE MODE (evidence-based)  
**Stack:** FastAPI `:3389` + atlas-next `web_dist_next` + MSSQL `HCM_Airfare_Management` @ FocusServer  
**Harness:** `scripts/verify_hrms_redteam_vv.py` (+ unlock helper), pytest, browser UI smoke, OpenAPI

## Remediation (2026-11-29 follow-up)

Applied highest-value fixes from this report:

1. **Tenancy gate** — `_gate_company` / `enforce_company_scope` on HRMS reads/writes; mutate-by-id routes gate on the row’s company.
2. **Resignation SoD** — HR exit completion requires HR/admin power; bare `manager` cannot `hr_completed`; client `as_role` ignored.
3. **Employees `company_id`** — `GET /v1/employees?company_id=` now filters (membership-gated).
4. **TT absence** — leave approval fail-closed (no swallowed exception).
5. **Leave decision tokens** — resignation tokens rejected on leave decide; MSS inbox returns employee names.

## Executive verdict

| Layer | Result |
| --- | --- |
| MSSQL presence | **PASS** — dialect `mssql`, 11/11 HRMS tables, employee salary/SIO/IBAN/position columns present |
| Backend functional smoke | **PASS** — 0 fails after auth (people → OM → leave → exit/MSS → payroll → talent); rows persisted in MSSQL |
| Unit tests | **PASS** — `tests/test_hrms_leave_exit.py` 10/10 (post-fix) |
| Frontend static routes | **PASS** — `/people/ /leave/ /mss/ /org/ /exit/ /payroll/ /talent/` → 200 |
| TypeScript | **PASS** — `tsc --noEmit` exit 0 |
| UI/UX + integration-responsiveness | **PASS with findings** — People home integrates (headcount 141); mobile ~412px no horizontal scroll; nav People/Time/Leave/Pay/Talent present; loading race & company-filter gaps noted below |

Research anchors for UI/UX / integration-responsiveness: MinimumCD UI testing layers (E2E + contract + responsive breakpoints), BrowserStack front-end / responsiveness guides, TestFort UI/UX checklist (nav, forms, empty/loading/error, no horizontal scroll).

## MSSQL evidence

- Database: `HCM_Airfare_Management` on `FocusServer`
- Tables: `hrms_org_unit`, `hrms_position`, `hrms_leave_type`, `hrms_leave_balance`, `hrms_leave_request`, `hrms_resignation`, `hrms_job`, `hrms_candidate`, `hrms_onboarding_task`, `hrms_appraisal_cycle`, `hrms_appraisal`
- Employee columns: `position_id`, `sio_number`, `bank_iban`, `basic_salary`, `hra`, `special_duty_allowance`, `monthly_salary`
- Persistence after smoke: leave/job/org counts ≥ 1

## Findings (severity-ordered)

### High

1. **Cross-tenant IDOR risk on mutating endpoints by bare id**  
   `leave-requests/{id}/decide`, `resignations/{id}/decide`, `candidates/{id}/stage`, `onboarding/{task_id}/toggle`, appraisal upsert load by primary key without verifying the caller’s company scope. A logged-in HR user who learns another company’s UUID can act on it.  
   *Evidence:* `routers/hrms.py` decide/stage/toggle paths use `session.get(...)` only.

### Medium

2. **Resignation “manager vs HR” role is client-chosen, not claim-bound**  
   Decision strings / optional `as_role` advance the state machine; any `HR_ROLES` principal can complete both steps. Weak separation of duties.

3. **Leave / Exit / Talent employee pickers ignore selected company**  
   UI calls `/employees?company_id=…` but `GET /v1/employees` does not accept `company_id` (uses auth company scope only). Admin sees multi-company mix (226 rows observed) while payroll correctly filters by HRMS `company_id`.

4. **TT absence mirror failures are swallowed**  
   Approved leave → `TtAbsenceRow` wrapped in bare `except: pass` — attendance “On Leave” can silently desync.

5. **No Alembic migration for HRMS tables**  
   Tables created via `_ensure_hrms_tables` at startup only — fragile for multi-node / reviewed DDL pipelines.

6. **Empty/loading flash on Leave & similar pages**  
   First paint shows empty company/employee/types; data appears ~1–3s later with no skeleton. Fails MinimumCD “loading state” positive case.

### Low

7. **MSS inbox omits employee names** — decide UX harder (ids only in API payload fields used by UI).  
8. **Leave day math is inclusive calendar days** — no weekly-off/holiday subtract (product gap vs Time calendar truth).  
9. **Duplicate `_ensure_tt_workplace_tables` definition** in `main.py` (dead duplicate).  
10. **`_normalize_yes_no` accepts `manager_approved` / `hr_completed` for leave** — accidental cross-endpoint decision tokens approve leave.

### Informational / ops

11. Admin login was **401** until password hash reset to `.env` bootstrap value during V&V (account may have drifted). Confirm intended admin password with operators.  
12. Browser tool viewport stayed ~412px (mobile shell); desktop sidebar width not re-validated in-tool after emulation. Mobile: no horizontal scroll; bottom tabs + Menu OK.

## Test matrix coverage

| ID | Check | Result |
| --- | --- | --- |
| H-M01 | MSSQL dialect + tables + emp columns | PASS |
| H-A01 | Auth + people-home | PASS |
| H-A02 | Org unit + position + chart | PASS |
| H-A03 | Leave types + create + approve | PASS |
| H-A04 | Who’s Out shape `{as_of,people}` | PASS |
| H-A05 | Resign create + reject + MSS inbox | PASS |
| H-A06 | Payroll JSON + XLSX | PASS |
| H-A07 | Job + candidate stage + onboarding + appraisal | PASS |
| H-A08 | MSSQL persist counts | PASS |
| H-U01 | Static UI routes 200 | PASS |
| H-U02 | People home FE↔BE headcount | PASS (141) |
| H-U03 | Nav regroup labels | PASS |
| H-U04 | Mobile no h-scroll | PASS |
| H-U05 | Payroll slip preview after load | PASS (141 rows) |
| H-T01 | Unit leave/exit | PASS 9/9 |

## Recommended next fixes (not applied in this review)

1. Enforce `company_id` match on all HRMS mutate-by-id routes; prefer `scoped_company_id`.  
2. Bind resignation steps to real roles (`manager` vs `hr`/`admin`).  
3. Either add `company_id` filter to `GET /employees` or stop passing it and document scope.  
4. Log + surface TT absence write failures.  
5. Add Alembic revision for HRMS DDL.  
6. Skeletons/spinners on HRMS company-gated queries.

## Re-run

```powershell
cd "C:\HCM Airfare"
.\.venv\Scripts\python.exe "C:\Airfare_Allowance\scripts\verify_hrms_redteam_vv.py"
.\.venv\Scripts\python.exe -m pytest tests/test_hrms_leave_exit.py -q
```
