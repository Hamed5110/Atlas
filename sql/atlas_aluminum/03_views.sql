/*
Allocation opening source + entitlement status views.
Opening days and opening amount are both preserved from dbo.opening_balances.
*/
SET XACT_ABORT ON;
SET NOCOUNT ON;
GO

IF OBJECT_ID(N'airfare.vw_HCM_EmployeeEntitlementStatus', N'V') IS NOT NULL
    DROP VIEW airfare.vw_HCM_EmployeeEntitlementStatus;
GO

CREATE VIEW airfare.vw_HCM_EmployeeEntitlementStatus
AS
SELECT
    e.id AS employee_id,
    e.code,
    e.full_name,
    e.department,
    e.join_date,
    e.pay_group,
    e.custom_airfare_rate,
    e.max_entitlement_cap_rate,
    e.active,
    ob.balance_year,
    ISNULL(ob.opening_days, CAST(0 AS decimal(18, 4))) AS opening_days,
    ISNULL(ob.opening_amount, CAST(0 AS decimal(19, 4))) AS opening_amount,
    ISNULL(ob.paid_days, CAST(0 AS decimal(18, 4))) AS paid_days,
    ob.maximum_payout,
    (
        SELECT TOP (1) t.travel_date
        FROM dbo.tickets t
        WHERE t.employee_id = e.id
          AND t.deleted_at IS NULL
          AND t.status IN (N'approved', N'paid')
          AND t.entitlement > 0
        ORDER BY t.travel_date DESC
    ) AS last_ticket_date
FROM dbo.employees e
LEFT JOIN dbo.opening_balances ob
    ON ob.employee_id = e.id
   AND ob.deleted_at IS NULL
   AND ob.balance_year = YEAR(GETDATE())
WHERE e.deleted_at IS NULL;
GO

IF OBJECT_ID(N'airfare.vw_HCM_AllocationOpeningSource', N'V') IS NOT NULL
    DROP VIEW airfare.vw_HCM_AllocationOpeningSource;
GO

CREATE VIEW airfare.vw_HCM_AllocationOpeningSource
AS
/* One row per employee/year — stored opening days AND amount (never collapse to days-only). */
SELECT
    e.id AS employee_id,
    e.code AS employee_code,
    e.full_name AS employee_name,
    e.department,
    e.join_date,
    e.active,
    ob.balance_year,
    ISNULL(ob.opening_days, CAST(0 AS decimal(18, 4))) AS opening_days,
    ISNULL(ob.opening_amount, CAST(0 AS decimal(19, 4))) AS opening_amount,
    ISNULL(ob.paid_days, CAST(0 AS decimal(18, 4))) AS paid_days,
    ob.maximum_payout
FROM dbo.employees e
INNER JOIN dbo.opening_balances ob
    ON ob.employee_id = e.id
   AND ob.deleted_at IS NULL
WHERE e.deleted_at IS NULL;
GO

IF OBJECT_ID(N'airfare.fn_HCM_AllocationOpeningAsOf', N'IF') IS NOT NULL
    DROP FUNCTION airfare.fn_HCM_AllocationOpeningAsOf;
GO

CREATE FUNCTION airfare.fn_HCM_AllocationOpeningAsOf(@AsOfDate DATE)
RETURNS TABLE
AS
RETURN
(
    SELECT
        e.id AS employee_id,
        e.code AS employee_code,
        e.full_name AS employee_name,
        e.department,
        e.join_date,
        e.active,
        ISNULL(ob.opening_days, CAST(0 AS decimal(18, 4))) AS opening_days,
        ISNULL(ob.opening_amount, CAST(0 AS decimal(19, 4))) AS opening_amount,
        ISNULL(ob.paid_days, CAST(0 AS decimal(18, 4))) AS paid_days,
        ob.maximum_payout,
        YEAR(@AsOfDate) AS balance_year
    FROM dbo.employees e
    LEFT JOIN dbo.opening_balances ob
        ON ob.employee_id = e.id
       AND ob.deleted_at IS NULL
       AND ob.balance_year = YEAR(@AsOfDate)
    WHERE e.deleted_at IS NULL
);
GO
