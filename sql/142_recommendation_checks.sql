-- Append completed screening attempts. No historical reconstruction or change to ticket tables.
BEGIN;
SET LOCAL lock_timeout = '2s';
CREATE TABLE IF NOT EXISTS recommendation_checks (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    decision_date DATE NOT NULL,
    checked_at TIMESTAMPTZ NOT NULL,
    note TEXT NOT NULL,
    tickets INTEGER NOT NULL CHECK (tickets >= 0),
    matches JSONB NOT NULL CHECK (jsonb_typeof(matches) = 'array')
);
CREATE INDEX IF NOT EXISTS recommendation_checks_day_idx
    ON recommendation_checks (decision_date, id DESC);
DO $$ BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'fqp') THEN
        GRANT SELECT, INSERT ON recommendation_checks TO fqp;
        GRANT USAGE, SELECT ON SEQUENCE recommendation_checks_id_seq TO fqp;
    END IF;
END $$;
COMMIT;
