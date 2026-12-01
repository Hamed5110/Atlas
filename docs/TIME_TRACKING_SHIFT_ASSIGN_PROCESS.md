# Shift assignment process arrangement (create · bulk · edit)

**Date:** 2026-09-14  
**UI:** Time Tracking → Shifts  
**APIs:**

| Action | Method | Path |
|--------|--------|------|
| List | GET | `/v1/time-tracking/employee-shifts?company_id=` |
| Assign one | POST | `/v1/time-tracking/employee-shifts` |
| Bulk assign | POST | `/v1/time-tracking/employee-shifts/bulk` |
| **Edit** | **PUT** | `/v1/time-tracking/employee-shifts/{id}` |
| Remove | DELETE | `/v1/time-tracking/employee-shifts/{id}` |

## Online research → ATLAS arrangement

| Source | Practice | Applied |
|--------|----------|---------|
| Frappe HR Shift Assignment Tool | Filter + select many + one shift + dates | Bulk dialog `size="full"` |
| Mekari Talenta | Multi employee + bulk action | Checkbox list + selected panel |
| HCM Help Center bulk assign | Employees + shift + start/end | Same fields |
| Dynamics Advanced Selection | Wide dialog + filter | Search + Select all filtered |
| PatternFly Dual List | Available vs selected | Left list / right preview |
| Workday Mass Change / Edit Shifts | Edit shift + dates for one worker; employee locked | Edit dialog `size="wide"` |
| SaaS bulk UX (2026) | Selection count + clear confirm on risk | Footer count; soft remove |

## File / process layout

```
atlas-next/app/(app)/time-tracking/page.tsx   # Assign (multi) + Edit UI
HCM Airfare/.../api/routers/time_tracking.py  # EmpShiftIn / Bulk / Update / Delete
docs/TIME_TRACKING_MULTI_ASSIGN.md            # Bulk research notes
docs/TIME_TRACKING_SHIFT_ASSIGN_PROCESS.md    # This process map
scripts/tt_shift_assign_live_e2e.py           # Live API online E2E
tests/e2e/time-tracking-assign-edit.spec.ts   # Playwright UI online
atlas-next/tests/tt-assign-*.test.mjs         # Source contracts
tests/unit/test_time_tracking_redteam.py      # RT45 bulk · RT46 update model
```

## Operator flow

1. **Shift Master** — create/edit shift codes (active, no overlap).  
2. **Assign shift** (big screen) — tick many employees → one shift → From / To → Save.  
3. **Edit** on a row — change shift or dates (employee locked) → Save changes.  
4. **Remove** — soft-delete assignment.  
5. Attendance recompute / sync picks effective-dated shift per work date.

## Red Team / online tests

- RT45 empty bulk `employee_ids` rejected  
- RT46 `EmpShiftUpdateIn` rejects empty `shift_id`  
- Live: `python C:\HCM Airfare\scripts\tt_shift_assign_live_e2e.py`  
- Playwright: `npx playwright test tests/e2e/time-tracking-assign-edit.spec.ts`  
- UI source: `node --test atlas-next/tests/tt-assign-edit.test.mjs`
