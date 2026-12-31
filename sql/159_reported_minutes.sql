-- Supplemental provider observations. Keep original estimates intact.
CREATE TABLE IF NOT EXISTS football_reported_minutes (
 fixture_id bigint NOT NULL REFERENCES football_fixtures(id),
 source_key text NOT NULL REFERENCES football_player_sources(source_key),
 provider_key text NOT NULL CHECK (provider_key LIKE 'tm:%' OR provider_key LIKE 'opta:%'),
 side text NOT NULL CHECK(side IN ('home','away')),
 minutes smallint NOT NULL CHECK(minutes BETWEEN 0 AND 90),
 game_id text NOT NULL,
 evidence text NOT NULL,
 source_sha256 text NOT NULL,
 observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(fixture_id,source_key),
 UNIQUE(fixture_id,provider_key)
);
DO $$ BEGIN
 IF EXISTS (SELECT FROM pg_roles WHERE rolname='fqp') THEN
 GRANT SELECT ON football_reported_minutes TO fqp;
 END IF;
END $$;
