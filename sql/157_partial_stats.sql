CREATE TABLE IF NOT EXISTS football_stat_evidence(
 fixture_id bigint NOT NULL REFERENCES football_fixtures(id),
 metric text NOT NULL, home smallint NOT NULL CHECK(home>=0),
 away smallint NOT NULL CHECK(away>=0),source_url text NOT NULL,source_sha256 text NOT NULL,
 observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(fixture_id,metric,source_url)
);
DO $$ BEGIN
 IF EXISTS (SELECT FROM pg_roles WHERE rolname='fqp') THEN
 GRANT SELECT ON football_stat_evidence TO fqp;
 END IF;
END $$;
