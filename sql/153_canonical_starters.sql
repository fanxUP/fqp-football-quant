-- Earlier mixed-source imports used the minute provider's starter flags too.
-- Keep the raw payload, minutes and aliases, count starts from the lineup only.
SET LOCAL lock_timeout='500ms';
SET LOCAL statement_timeout='15s';
UPDATE football_player_games g SET started=false
FROM football_match_details l, football_match_details a
WHERE l.fixture_id=g.fixture_id AND l.section='lineups'
AND a.fixture_id=g.fixture_id AND a.section='appearances'
AND a.payload->>'method'='opta_reported'
AND g.started AND g.source_key LIKE 'opta:%'
AND NOT EXISTS (SELECT FROM jsonb_array_elements(l.payload) p
                WHERE p->>'player_id'=g.source_key)
AND (SELECT count(*) FROM jsonb_array_elements(l.payload) p WHERE p->>'starter'='1')=22;
