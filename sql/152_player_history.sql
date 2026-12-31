CREATE TABLE IF NOT EXISTS football_player_transfers (
 source_key text NOT NULL REFERENCES football_player_sources,
 moved_on date NOT NULL,
 from_id bigint NOT NULL, to_id bigint NOT NULL,
 from_name text NOT NULL, to_name text NOT NULL,
 source text NOT NULL,
 PRIMARY KEY(source_key,moved_on,from_id,to_id)
);
CREATE TABLE IF NOT EXISTS football_absence_sheets (
 fixture_id bigint NOT NULL REFERENCES football_fixtures,
 tm_id text NOT NULL,
 source_game text NOT NULL,
 listed boolean NOT NULL,
 PRIMARY KEY(fixture_id,tm_id)
);
COMMENT ON TABLE football_absence_sheets IS 'GB1 source match sheet check only. Omission does not establish legal suspension scope.';
DO $$ BEGIN
 IF EXISTS (SELECT FROM pg_roles WHERE rolname='fqp') THEN
 GRANT SELECT ON football_player_transfers,football_absence_sheets TO fqp;
 END IF;
END $$;
