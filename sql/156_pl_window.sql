-- One announcement per club. A window is not an effective transfer date.
CREATE TABLE IF NOT EXISTS football_window_announcements(
 season text NOT NULL, club_id bigint NOT NULL REFERENCES teams(id),
 direction text NOT NULL, player_name text NOT NULL, other_club text NOT NULL,
 article text NOT NULL, source_sha256 text NOT NULL,
 acquired_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(season,club_id,direction,player_name,other_club)
);
CREATE TABLE IF NOT EXISTS football_window_players(
 season text NOT NULL, club_id bigint NOT NULL, direction text NOT NULL, player_name text NOT NULL,
 other_club text NOT NULL, player_id uuid NOT NULL REFERENCES football_players(id),
 PRIMARY KEY(season,club_id,direction,player_name,other_club),
 FOREIGN KEY(season,club_id,direction,player_name,other_club) REFERENCES football_window_announcements
);
DO $$ BEGIN
 IF EXISTS (SELECT FROM pg_roles WHERE rolname='fqp') THEN
 GRANT SELECT ON football_window_announcements,football_window_players TO fqp;
 END IF;
END $$;
