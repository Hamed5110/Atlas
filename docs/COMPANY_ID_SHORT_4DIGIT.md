# Company ID shortened to 4 digits (0001)

## Change
| Before | After |
|--------|--------|
| `companies.id` / `company_id` = `11111111-1111-1111-1111-111111111111` | **`0001`** |
| New companies | Next free `0002`…`9999` (not UUID) |

Human **Company code** (e.g. `DEFAULT` / `ATLAS2`) is unchanged — that is `companies.code`, separate from the id.

## What was updated
- Module: `C:\HCM Airfare\src\airfare_management\company_ids.py`
- API validators: `CompanyId` (accepts 4-digit + legacy UUID; maps legacy default → `0001`)
- Routers: time_tracking, entitlement, finance, reports + main EmployeeCreate
- Frontend guard: `atlas-next/lib/tt-connection.ts` `isCompanyId`
- Seeds/tests defaults → `0001`
- Live MSSQL remap via `scripts/remap_company_id_short.py` (all `company_id` / matching `scope_id` columns)
- Verify: `scripts/verify_company_id_short.py`

## Red-team (2026-09-19)
| Check | Result |
|-------|--------|
| Company row id | `0001` |
| Employees on `0001` | 216 |
| Employees still on legacy UUID | 0 |
| Legacy company row | deleted |
| `GET /v1/companies` | id=`0001` |
| `GET /v1/time-tracking/health?company_id=0001` | 200 |
| Legacy UUID query (coerced) | 200 |

## Ops
```text
cd "C:\HCM Airfare"
set PYTHONPATH=src
python scripts\remap_company_id_short.py
python scripts\verify_company_id_short.py
```
Restart API after code deploy so validators load.
