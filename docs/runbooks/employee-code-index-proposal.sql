/* Applied 2026-11-19 after the pre-check found no active duplicate codes.
   Rollback is the commented block at the bottom. Not in migrations/versions on purpose.

   Problem : ux_employees_company_code_active was created on this server without its
             WHERE deleted_at IS NULL filter, so the code of a removed employee can never be
             given to a new employee (API answers 409 employee_code_retired).
   Change  : recreate the same unique index (company_id, code) with the filter.
   Risk    : low. Active codes stay unique. Brief schema lock on dbo.employees while the
             index rebuilds (small table). Run outside working hours.
   Confidence 0.9 — verify step 1 returns no rows before running step 2.
*/

SET XACT_ABORT ON;

/* 1. Pre-check: active duplicates would make the new index fail — must return no rows. */
SELECT company_id, UPPER(code) AS code, COUNT(*) AS active_rows
FROM dbo.employees
WHERE deleted_at IS NULL
GROUP BY company_id, UPPER(code)
HAVING COUNT(*) > 1;

/* 2. Apply. */
BEGIN TRANSACTION;
    DROP INDEX ux_employees_company_code_active ON dbo.employees;
    CREATE UNIQUE NONCLUSTERED INDEX ux_employees_company_code_active
        ON dbo.employees (company_id, code)
        WHERE deleted_at IS NULL;
COMMIT TRANSACTION;

/* 3. Verify: has_filter = 1, filter_definition = ([deleted_at] IS NULL). Restart the API so the
      cached check (deleted_codes_reusable) re-reads the index. */
SELECT name, is_unique, has_filter, filter_definition
FROM sys.indexes
WHERE object_id = OBJECT_ID('dbo.employees') AND name = 'ux_employees_company_code_active';

/* ROLLBACK (restores the current unfiltered index; fails if a code was reused meanwhile —
   in that case rename the reused code first).
BEGIN TRANSACTION;
    DROP INDEX ux_employees_company_code_active ON dbo.employees;
    CREATE UNIQUE NONCLUSTERED INDEX ux_employees_company_code_active
        ON dbo.employees (company_id, code);
COMMIT TRANSACTION;
*/
