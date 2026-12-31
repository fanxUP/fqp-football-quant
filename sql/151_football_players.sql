CREATE TABLE IF NOT EXISTS football_players (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS football_player_sources (
 source_key text PRIMARY KEY,
 player_id uuid NOT NULL REFERENCES football_players,
 evidence text NOT NULL
);
CREATE INDEX IF NOT EXISTS football_player_sources_pid ON football_player_sources(player_id);
CREATE TABLE IF NOT EXISTS football_player_games (
 fixture_id bigint NOT NULL REFERENCES football_fixtures,
 team_id bigint NOT NULL REFERENCES teams,
 source_key text NOT NULL REFERENCES football_player_sources,
 kickoff timestamp NOT NULL,
 player_name text NOT NULL,
 started boolean NOT NULL,
 minutes integer CHECK(minutes>=0),
 PRIMARY KEY(fixture_id,source_key)
);
CREATE OR REPLACE VIEW football_player_appearances AS
SELECT player_id,fixture_id,team_id,kickoff,bool_or(started) AS started,max(minutes) AS minutes
FROM football_player_games JOIN football_player_sources USING(source_key)
GROUP BY player_id,fixture_id,team_id,kickoff;
CREATE OR REPLACE VIEW football_player_spells AS
WITH played AS (
 SELECT g.*,
 lag(team_id) OVER (PARTITION BY player_id ORDER BY kickoff,fixture_id) AS prior
 FROM football_player_appearances g
 WHERE started OR minutes>0
), changes AS (
 SELECT *,sum((prior IS DISTINCT FROM team_id)::int) OVER (PARTITION BY player_id ORDER BY kickoff,fixture_id) AS stint
 FROM played
)
SELECT player_id,stint,team_id,min(kickoff) AS first_seen,max(kickoff) AS last_seen,
 count(distinct fixture_id) AS matches
FROM changes GROUP BY player_id,stint,team_id;
CREATE OR REPLACE VIEW football_player_moves AS
SELECT player_id,team_id AS from_team,last_seen, to_team, first_at_new_club
FROM (SELECT *,lead(team_id) OVER w AS to_team,lead(first_seen) OVER w AS first_at_new_club
 FROM football_player_spells WINDOW w AS (PARTITION BY player_id ORDER BY stint)) s
WHERE to_team IS NOT NULL;
COMMENT ON VIEW football_player_moves IS 'Observed club changes, not confirmed transfer dates or loan types.';
DO $$ BEGIN
 IF EXISTS (SELECT FROM pg_roles WHERE rolname='fqp') THEN
 GRANT SELECT ON football_players,football_player_sources,football_player_games,football_player_appearances,football_player_spells,football_player_moves TO fqp;
 END IF;
END $$;
