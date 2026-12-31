CREATE TABLE IF NOT EXISTS football_player_performance (
 fixture_id bigint REFERENCES football_fixtures(id), source_key text NOT NULL,
 side text NOT NULL CHECK(side IN ('home','away')), player_name text NOT NULL,
 minutes smallint NOT NULL CHECK(minutes BETWEEN 0 AND 90),
 shots smallint NOT NULL CHECK(shots >= 0), on_target smallint NOT NULL CHECK(on_target BETWEEN 0 AND shots),
 goals smallint NOT NULL CHECK(goals >= 0), assists smallint NOT NULL CHECK(assists >= 0),
 passes smallint, accurate smallint, tackles smallint, interceptions smallint, saves smallint,
 match_ref text NOT NULL, source_sha256 text NOT NULL,
 PRIMARY KEY(fixture_id,source_key)
);
DO $$ BEGIN
 IF EXISTS (SELECT FROM pg_roles WHERE rolname='fqp') THEN
 GRANT SELECT ON football_player_performance TO fqp;
 END IF;
END $$;
