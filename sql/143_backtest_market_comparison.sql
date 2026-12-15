-- Nullable, no default or historical backfill. Retry later if the table is busy.
BEGIN;
SET LOCAL lock_timeout = '2s';
ALTER TABLE backtest_run_results ADD COLUMN IF NOT EXISTS market_comparison JSONB;
COMMIT;
