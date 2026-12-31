CREATE TABLE IF NOT EXISTS football_absence_links (
 fixture_id bigint NOT NULL REFERENCES football_fixtures(id),
 side text NOT NULL CHECK(side IN ('home','away')),
 pl_code text NOT NULL,
 tm_id text NOT NULL,
 player_name text NOT NULL,
 since date NOT NULL,
 until_date date NOT NULL CHECK(until_date>=since),
 reason text NOT NULL CHECK(reason IN ('injury','suspension')),
 details text NOT NULL,
 season text NOT NULL,
 imported_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(fixture_id, pl_code, reason, since, until_date)
);
COMMENT ON TABLE football_absence_links IS 'AIrsenal absences and FPL same-fixture non-participation. Historical association only. Suspension scope unconfirmed.';
DO $$
BEGIN
 IF EXISTS (SELECT FROM pg_roles WHERE rolname='fqp') THEN
   GRANT SELECT ON football_absence_links TO fqp;
 END IF;
END $$;
