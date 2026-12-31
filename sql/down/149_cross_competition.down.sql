-- Restore the preceding application first. Keep imported records and shared IDs.
-- Re-enable by renaming these tables back before running the importer.
BEGIN;
SET LOCAL lock_timeout='1s';
ALTER TABLE football_match_details RENAME TO football_match_details_saved_149;
ALTER TABLE football_cross_schedule RENAME TO football_cross_schedule_saved_149;
ALTER TABLE football_cross_results RENAME TO football_cross_results_saved_149;
COMMIT;
