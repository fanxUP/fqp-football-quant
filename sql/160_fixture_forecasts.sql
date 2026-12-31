CREATE TABLE football_fixture_forecasts (
 fixture_id bigint NOT NULL REFERENCES football_fixtures(id),
 kickoff timestamptz NOT NULL,
 version text NOT NULL,
 saved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 prediction jsonb NOT NULL,
 PRIMARY KEY(fixture_id,version,kickoff),
 CHECK(saved_at < kickoff),
 CHECK((prediction->>'fixture_id')::bigint IS NOT DISTINCT FROM fixture_id),
 CHECK(prediction->>'version' IS NOT DISTINCT FROM version),
 CHECK(prediction->>'mode' IS NOT DISTINCT FROM 'prematch')
);
CREATE FUNCTION protect_fixture_forecasts() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'Fixture predictions are append-only';
END $$;
CREATE TRIGGER protect_fixture_forecasts BEFORE UPDATE OR DELETE OR TRUNCATE
 ON football_fixture_forecasts FOR EACH STATEMENT EXECUTE FUNCTION protect_fixture_forecasts();
