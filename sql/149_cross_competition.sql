CREATE TABLE IF NOT EXISTS football_cross_results (
 fixture_id bigint PRIMARY KEY REFERENCES football_fixtures,
 titan text UNIQUE NOT NULL,
 competition text NOT NULL, source_file text NOT NULL,
 kickoff timestamp NOT NULL,
 home bigint NOT NULL REFERENCES teams, away bigint NOT NULL REFERENCES teams,
 home_name text NOT NULL, away_name text NOT NULL,
 hg int NOT NULL, ag int NOT NULL, hh int NOT NULL, ah int NOT NULL,
 neutral boolean NOT NULL,
 CHECK (home<>away AND hh BETWEEN 0 AND hg AND ah BETWEEN 0 AND ag),
 UNIQUE(home,away,kickoff)
);
CREATE TABLE IF NOT EXISTS football_match_details (
 fixture_id bigint REFERENCES football_fixtures,
 section text CHECK(section IN ('stats','events','lineups','appearances','injuries')),
 payload jsonb NOT NULL, source_url text NOT NULL, source_sha256 text NOT NULL,
 imported_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(fixture_id,section)
);
DO $$
BEGIN
 IF EXISTS (SELECT FROM pg_roles WHERE rolname='fqp') THEN
   GRANT SELECT ON football_cross_results,football_match_details TO fqp;
 END IF;
END $$;

-- Unplayed fixtures are planning information only, never completed form.
CREATE TABLE IF NOT EXISTS football_cross_schedule (
 titan text PRIMARY KEY, kickoff timestamp NOT NULL,
 home_source text NOT NULL, away_source text NOT NULL,
 source_file text NOT NULL, CHECK (home_source<>away_source)
);
DO $$
BEGIN
 IF EXISTS (SELECT FROM pg_roles WHERE rolname='fqp') THEN
   GRANT SELECT ON football_cross_schedule TO fqp;
 END IF;
END $$;
