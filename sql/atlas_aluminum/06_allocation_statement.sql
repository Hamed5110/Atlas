/*
Batch Allocation statement — calendar SP path for each active employee as-of.
Python report prefers build_allocation_query (rolling-safe); this SP is the
MSSQL calendar batch export / repair tool.
*/
SET XACT_ABORT ON;
SET NOCOUNT ON;
GO

IF OBJECT_ID(N'airfare.sp_HCM_AllocationStatement', N'P') IS NOT NULL
    DROP PROCEDURE airfare.sp_HCM_AllocationStatement;
GO

CREATE PROCEDURE airfare.sp_HCM_AllocationStatement
    @AsOfDate DATE = NULL,
    @Department NVARCHAR(200) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    IF @AsOfDate IS NULL SET @AsOfDate = CAST(GETDATE() AS DATE);

    DECLARE @EmpId UNIQUEIDENTIFIER;
    DECLARE @Code NVARCHAR(50);
    DECLARE @Name NVARCHAR(200);
    DECLARE @Dept NVARCHAR(200);

    DECLARE @Results TABLE (
        employee_code NVARCHAR(50) NOT NULL,
        employee_name NVARCHAR(200) NOT NULL,
        department NVARCHAR(200) NULL,
        opening_days DECIMAL(18, 4) NOT NULL,
        opening_amount DECIMAL(19, 4) NOT NULL,
        accrued_days DECIMAL(18, 4) NOT NULL,
        accrued_amount DECIMAL(19, 4) NOT NULL,
        already_paid_days DECIMAL(18, 4) NOT NULL,
        already_paid_amount DECIMAL(19, 4) NOT NULL,
        balance_days DECIMAL(18, 4) NOT NULL,
        closing_balance DECIMAL(19, 4) NOT NULL,
        entitlement DECIMAL(19, 4) NOT NULL
    );

    DECLARE emp_cur CURSOR LOCAL FAST_FORWARD FOR
        SELECT e.id, e.code, e.full_name, e.department
        FROM dbo.employees e
        WHERE e.deleted_at IS NULL
          AND e.active = 1
          AND e.join_date IS NOT NULL
          AND e.join_date <= @AsOfDate
          AND (
                @Department IS NULL
                OR LTRIM(RTRIM(@Department)) = N''
                OR LOWER(e.department) = LOWER(@Department)
              )
        ORDER BY e.code;

    OPEN emp_cur;
    FETCH NEXT FROM emp_cur INTO @EmpId, @Code, @Name, @Dept;
    WHILE @@FETCH_STATUS = 0
    BEGIN
        DECLARE @Snap TABLE (
            scenario NVARCHAR(40),
            accrual_start DATE,
            accrued_days DECIMAL(18, 4),
            daily_rate DECIMAL(19, 10),
            airfare_rate DECIMAL(19, 4),
            rate_source NVARCHAR(20),
            rate_days DECIMAL(18, 4),
            calculated_entitlement_amount DECIMAL(19, 4),
            current_year_amount DECIMAL(19, 4),
            total_entitlement_days DECIMAL(18, 4),
            opening_balance_days DECIMAL(18, 4),
            opening_balance_amount DECIMAL(19, 4),
            final_entitlement_amount DECIMAL(19, 4),
            max_entitlement_cap_rate DECIMAL(19, 4),
            last_ticket_date DATE,
            already_paid_days DECIMAL(18, 4),
            already_paid_amount DECIMAL(19, 4),
            current_year_remaining DECIMAL(19, 4),
            total_available_funds DECIMAL(19, 4),
            working_days INT
        );
        DELETE FROM @Snap;

        INSERT INTO @Snap
        EXEC airfare.sp_HCM_CalculateEntitlementForEmployee
            @EmployeeId = @EmpId,
            @AsOfDate = @AsOfDate;

        INSERT INTO @Results (
            employee_code, employee_name, department,
            opening_days, opening_amount,
            accrued_days, accrued_amount,
            already_paid_days, already_paid_amount,
            balance_days, closing_balance, entitlement
        )
        SELECT
            @Code,
            @Name,
            @Dept,
            ISNULL(s.opening_balance_days, 0),
            ISNULL(s.opening_balance_amount, 0),
            ISNULL(s.accrued_days, 0),
            ISNULL(s.current_year_amount, 0),
            ISNULL(s.already_paid_days, 0),
            ISNULL(s.already_paid_amount, 0),
            ISNULL(s.total_entitlement_days, 0),
            CASE
                WHEN ISNULL(s.calculated_entitlement_amount, 0) < ISNULL(s.final_entitlement_amount, 0)
                THEN ISNULL(s.final_entitlement_amount, 0)
                ELSE ISNULL(s.calculated_entitlement_amount, 0)
            END,
            ISNULL(s.final_entitlement_amount, 0)
        FROM @Snap s;

        FETCH NEXT FROM emp_cur INTO @EmpId, @Code, @Name, @Dept;
    END;
    CLOSE emp_cur;
    DEALLOCATE emp_cur;

    SELECT
        employee_code AS [Employee Code],
        employee_name AS [Employee Name],
        department AS [Department],
        opening_days AS [Opening Days],
        opening_amount AS [Opening Amount],
        accrued_days AS [Accrued Days],
        accrued_amount AS [Accrued Amount],
        already_paid_days AS [Already Paid Days],
        already_paid_amount AS [Already Paid Amount],
        balance_days AS [Balance Days],
        closing_balance AS [Closing Balance],
        entitlement AS [Entitlement]
    FROM @Results
    ORDER BY employee_code;
END;
GO
