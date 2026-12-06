BEGIN;
SET LOCAL lock_timeout = '2s';

-- The next refresh must rebuild scored picks under the prediction-time line.
UPDATE model_performance_scored_picks_state
SET full_refreshed_at = NULL
WHERE singleton = true;

-- Correct historical availability without rewriting the source evidence or its hashes.
CREATE OR REPLACE VIEW upset_review_evidence WITH (security_invoker = true) AS
SELECT evidence.id, evidence.upset_event_id, evidence.factor_category, evidence.factor_code,
       evidence.factor_value_json, evidence.factor_direction,
       CASE WHEN timing.result_conditioned THEN 'postmatch' ELSE evidence.evidence_phase END
           AS evidence_phase,
       evidence.available_before_kickoff AND NOT timing.result_conditioned
           AS available_before_kickoff,
       evidence.source_type, evidence.source_reference, evidence.published_at, evidence.observed_at,
       CASE WHEN timing.result_conditioned THEN GREATEST(
                evidence.available_at, evidence.observed_at, match.kickoff_time,
                COALESCE(result.official_publish_time, result.updated_at + INTERVAL '8 hours')
            ) ELSE evidence.available_at END AS available_at,
       evidence.confidence, evidence.verification_status, evidence.raw_payload_hash, evidence.created_at
FROM upset_factor_evidence evidence
JOIN upset_events event ON event.id = evidence.upset_event_id
JOIN official_matches match ON match.id = event.match_id
JOIN official_results result ON result.id = event.official_result_id
CROSS JOIN LATERAL (
    SELECT evidence.source_type = 'official_odds_snapshot'
           AND evidence.factor_code LIKE 'closing_probability:%' AS result_conditioned
) timing;

DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fqp') THEN
        GRANT SELECT ON upset_review_evidence TO fqp;
    END IF;
END $$;

COMMIT;
