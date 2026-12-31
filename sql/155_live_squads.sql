-- Keep provider observations separate from historical match results.
CREATE TABLE IF NOT EXISTS football_live_squads (
 provider text NOT NULL, ref text NOT NULL, team_id bigint NOT NULL REFERENCES teams(id),
 kickoff timestamptz, observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 payload jsonb NOT NULL, digest text NOT NULL,
 CHECK (kickoff IS NULL OR observed_at < kickoff),
 PRIMARY KEY(provider,ref,team_id,observed_at)
);
CREATE INDEX IF NOT EXISTS live_squads_lookup ON football_live_squads(team_id,provider,observed_at DESC);
DO $$ BEGIN
 IF EXISTS (SELECT FROM pg_roles WHERE rolname='fqp') THEN
 GRANT SELECT ON football_live_squads TO fqp;
 END IF;
END $$;
