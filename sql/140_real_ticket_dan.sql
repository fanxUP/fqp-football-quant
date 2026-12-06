-- Preserve the submitted bankers on new tickets. Legacy tickets retain their
-- existing no-banker behavior unless the original ticket supplies evidence.
BEGIN;
SET LOCAL lock_timeout = '2s';

ALTER TABLE real_ticket_items
    ADD COLUMN IF NOT EXISTS is_dan BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS handicap NUMERIC(5,2);

COMMIT;
