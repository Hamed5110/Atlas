/* =============================================================================
   ROLLBACK for ticket-drawn-amount-backfill.sql (PROPOSAL ONLY - DO NOT RUN
   unless the backfill was applied and must be reverted).

   Restores the original recorded entitlement captured by the 2026-11-03 probe.
   Only rows still holding the backfilled value (entitlement = ticket_cost = 40.00)
   are reverted, so a ticket edited after the backfill is left alone.
   ============================================================================= */

SET XACT_ABORT ON;
SET NOCOUNT ON;

DECLARE @original TABLE (
    ticket_number int NOT NULL PRIMARY KEY,
    ticket_cost numeric(19, 4) NOT NULL,
    old_entitlement numeric(19, 4) NOT NULL
);
INSERT INTO @original (ticket_number, ticket_cost, old_entitlement) VALUES
    (41, 40.00, 84.38),
    (42, 40.00, 84.38),
    (43, 40.00, 84.38);

/* ---- Pre-check (read-only): current state of the rows to revert ---- */
SELECT t.ticket_number, t.ticket_cost, t.entitlement AS current_entitlement,
       o.old_entitlement AS restore_to, t.version, t.updated_at
  FROM dbo.tickets t
  JOIN @original o ON o.ticket_number = t.ticket_number
 ORDER BY t.ticket_number;

BEGIN TRANSACTION;

DECLARE @expected int = 3;
DECLARE @reverted TABLE (
    ticket_id varchar(36) NOT NULL,
    ticket_number int NULL,
    from_entitlement numeric(19, 4) NOT NULL,
    to_entitlement numeric(19, 4) NOT NULL
);

UPDATE t
   SET t.entitlement = o.old_entitlement,
       t.version = t.version + 1,
       t.updated_at = SYSDATETIMEOFFSET()
OUTPUT inserted.id, inserted.ticket_number, deleted.entitlement, inserted.entitlement
  INTO @reverted (ticket_id, ticket_number, from_entitlement, to_entitlement)
  FROM dbo.tickets t
  JOIN @original o ON o.ticket_number = t.ticket_number
 WHERE t.deleted_at IS NULL
   AND t.ticket_cost = o.ticket_cost
   AND t.entitlement = o.ticket_cost;

IF (SELECT COUNT(*) FROM @reverted) <> @expected
BEGIN
    ROLLBACK TRANSACTION;
    THROW 50011, 'Rollback aborted: reverted row count differs from @expected. Nothing written.', 1;
END;

INSERT INTO dbo.audit_log (occurred_at, actor_id, correlation_id, ip_address, session_id,
                           action, entity_type, entity_id, changes)
SELECT SYSDATETIMEOFFSET(), NULL, 'rollback-ticket-drawn-amount-20261103', NULL, NULL,
       'update', 'TicketRow', r.ticket_id,
       CONCAT('{"entitlement":{"from":"', CAST(r.from_entitlement AS varchar(30)),
              '","to":"', CAST(r.to_entitlement AS varchar(30)),
              '"},"reason":"rollback of F1 drawn-amount backfill"}')
  FROM @reverted r;

SELECT * FROM @reverted ORDER BY ticket_number;

COMMIT TRANSACTION;
