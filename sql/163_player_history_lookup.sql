-- Resolve selected players across clubs. The primary key starts with fixture_id.
CREATE INDEX IF NOT EXISTS football_player_games_source_history
ON football_player_games (source_key, kickoff, fixture_id)
INCLUDE (team_id) WHERE started OR minutes > 0;
