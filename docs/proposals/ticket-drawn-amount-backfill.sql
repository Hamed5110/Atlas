/* =============================================================================
   PROPOSAL ONLY - DO NOT RUN WITHOUT HR/FINANCE SIGN-OFF
   Ticket drawn-amount backfill (review finding F1 / scenario S11), 2026-11-03

   Problem: before the fix, /v1/allocations/issue stored the FULL available
   entitlement in dbo.tickets.entitlement (the "drawn" amount) even when the
   ticket was cheaper. Every balance reader sums tickets.entitlement as spend,
   so the unused remainder was lost from the employee's pot.

   New rule (code fix in api/main.py allocation_issue + api/routers/tickets.py):
       drawn = MAX(0, MIN(ticket_cost, final_entitlement))

   This script corrects existing rows to the same rule: for every live ticket
   whose recorded entitlement exceeds its ticket_cost, set entitlement = ticket_cost.

   Scope found by the read-only probe on 2026-11-03 (3 rows, BHD 133.14 total):
       T-000041  RT-OB-000000   2026-06-15  approved  SELF_PAID  cost 40.00  ent 84.38 -> 40.00
       T-000042  RT6FDA4D2AFD   2026-06-15  approved  SELF_PAID  cost 40.00  ent 84.38 -> 40.00
       T-000043  RT69941BBD5E   2026-06-15  approved  SELF_PAID  cost 40.00  ent 84.38 -> 40.00
   All three belong to "RedTeam OB" test employees created 2026-09-13; no real staff.
   Re-run C:\Airfare_Allowance\.tmp-installer\overdrawn_ticket_probe.py and update
   @expected / the ticket list below if the probe result has changed.

   Not touched (by design):
     * ticket_cost, company_paid, company_payout, employee_payable, excess_cost,
       excess_handling - settlement and GL postings stay exactly as issued.
     * dbo.loans / loan schedules - loans come only from excess ABOVE entitlement;
       the WHERE clause also refuses any ticket that has a live loan.
     * TicketRow.excess_amount = MAX(0, company_paid - entitlement) stays 0 for these
       rows (40 - 84.38 -> 0 before, 40 - 40 -> 0 after).
   Effect: each affected employee's 2026 balance (allocation preview, ESS, Airfare
   Payable closing) rises by the difference (BHD 44.38 each).

   Rollback: docs\proposals\ticket-drawn-amount-backfill-rollback.sql
   ============================================================================= */

SET XACT_ABORT ON;
SET NOCOUNT ON;

/* ---- Pre-check (read-only): everything the generic rule would touch ---- */
SELECT CONCAT('T-', RIGHT('000000' + CAST(t.ticket_number AS varchar(10)), 6)) AS ticket_code,
       e.code AS employee_code, t.travel_date, t.status, t.excess_handling,
       t.ticket_cost, t.entitlement AS recorded_entitlement,
       CASE WHEN t.ticket_cost < 0 THEN 0 ELSE t.ticket_cost END AS corrected_drawn,
       t.entitlement - CASE WHEN t.ticket_cost < 0 THEN 0 ELSE t.ticket_cost END AS difference,
       (SELECT COUNT(*) FROM dbo.loans l
         WHERE l.source_ticket_id = t.id AND l.deleted_at IS NULL) AS live_loans
FROM dbo.tickets t
JOIN dbo.employees e ON e.id = t.employee_id
WHERE t.deleted_at IS NULL
  AND t.entitlement > t.ticket_cost
ORDER BY t.ticket_number;

BEGIN TRANSACTION;

DECLARE @expected int = 3;
DECLARE @changed TABLE (
    ticket_id varchar(36) NOT NULL,
    ticket_number int NULL,
    old_entitlement numeric(19, 4) NOT NULL,
    new_entitlement numeric(19, 4) NOT NULL
);

UPDATE t
   SET t.entitlement = CASE WHEN t.ticket_cost < 0 THEN 0 ELSE t.ticket_cost END,
       t.version = t.version + 1,
       t.updated_at = SYSDATETIMEOFFSET()
OUTPUT inserted.id, inserted.ticket_number, deleted.entitlement, inserted.entitlement
  INTO @changed (ticket_id, ticket_number, old_entitlement, new_entitlement)
  FROM dbo.tickets t
 WHERE t.deleted_at IS NULL
   AND t.entitlement > t.ticket_cost
   AND t.ticket_number IN (41, 42, 43)
   AND NOT EXISTS (SELECT 1 FROM dbo.loans l
                    WHERE l.source_ticket_id = t.id AND l.deleted_at IS NULL);

IF (SELECT COUNT(*) FROM @changed) <> @expected
BEGIN
    ROLLBACK TRANSACTION;
    THROW 50001, 'Backfill aborted: changed row count differs from @expected. Nothing written.', 1;
END;

/* Metadata audit trail in the same shape the app writes (entity_type = TicketRow). */
INSERT INTO dbo.audit_log (occurred_at, actor_id, correlation_id, ip_address, session_id,
                           action, entity_type, entity_id, changes)
SELECT SYSDATETIMEOFFSET(), NULL, 'backfill-ticket-drawn-amount-20261103', NULL, NULL,
       'update', 'TicketRow', c.ticket_id,
       CONCAT('{"entitlement":{"from":"', CAST(c.old_entitlement AS varchar(30)),
              '","to":"', CAST(c.new_entitlement AS varchar(30)),
              '"},"reason":"F1 drawn = min(ticket_cost, entitlement)"}')
  FROM @changed c;

/* Post-check: show the changes; nothing in scope may remain over-drawn. */
SELECT * FROM @changed ORDER BY ticket_number;

IF EXISTS (SELECT 1 FROM dbo.tickets
            WHERE deleted_at IS NULL AND entitlement > ticket_cost
              AND ticket_number IN (41, 42, 43))
BEGIN
    ROLLBACK TRANSACTION;
    THROW 50002, 'Backfill aborted: post-check found remaining over-drawn rows.', 1;
END;

COMMIT TRANSACTION;
