-- Positive observations only. Missing events do not imply zero totals.
CREATE TABLE IF NOT EXISTS football_player_events (
 fixture_id bigint NOT NULL REFERENCES football_fixtures(id),
 source_key text NOT NULL REFERENCES football_player_sources(source_key),
 side text NOT NULL CHECK(side in ('home','away')),
 event_ref text NOT NULL,
 kind text NOT NULL,
 source_sha256 text NOT NULL,
 PRIMARY KEY(fixture_id,event_ref)
);
DO $$ BEGIN
 IF EXISTS (SELECT FROM pg_roles WHERE rolname='fqp') THEN
 GRANT SELECT ON football_player_events TO fqp;
 END IF;
END $$;
