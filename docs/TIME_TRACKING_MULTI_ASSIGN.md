# Multi-select shift assignment (big screen)

**Date:** 2026-09-14  
**UI:** Time Tracking → Shifts → Assign shift (`size="full"`)  
**API:** `POST /v1/time-tracking/employee-shifts/bulk`  
**Also:** Edit assignment → see `TIME_TRACKING_SHIFT_ASSIGN_PROCESS.md` (`PUT .../employee-shifts/{id}`)

## Online research → ATLAS design

| Product / pattern | Practice | Applied |
|-------------------|----------|---------|
| Frappe HR Shift Assignment Tool | Filter + select many employees + one shift + dates | Yes |
| Mekari Talenta | Slider with multi employee select + bulk action | Checkbox list + selected panel |
| Pletrox / HCM Help Center | Bulk assign: employees + shift + start/end | Same fields |
| Dynamics 365 Advanced Selection | Wide dialog, filter, multiselect list | `size="full"` + search |
| PatternFly Dual List | Available vs selected panes | Left list / right selected preview |
| Tailor multi-select | Count + clear + bulk action bar | Footer count + Clear / Select all |
| Workday Mass Change | Edit one worker's shift + dates | Edit dialog + PUT |

## Red Team

- `BulkEmpShiftIn` rejects empty `employee_ids` (RT45)
- `EmpShiftUpdateIn` rejects empty `shift_id` (RT46)
- UI source: `tests/tt-assign-multi.test.mjs`, `tests/tt-assign-edit.test.mjs`
- Live API: `scripts/tt_shift_assign_live_e2e.py`
- Manual: Assign → select 3+ → Save → Edit row → change To date → Save
