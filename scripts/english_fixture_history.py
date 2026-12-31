"""Current English schedule and results. Historical batches themselves stay immutable."""

# Select a single published revision per season before inspecting the match
# status. Resolve source namespaces separately, including matches with no JC ID.
ENGLISH_FIXTURES = """
WITH latest AS (
 SELECT DISTINCT ON (competition_season_id) id, source_competition_id,source_season,
        raw_payload->>'history_batch' AS history_batch
 FROM league_reference_batches
 WHERE state='published' AND source_name='titan007' AND source_competition_id IN ('36','37')
 ORDER BY competition_season_id,source_as_of DESC NULLS LAST,imported_at DESC,id DESC
)
SELECT l.fixture_id,f.source_match_id AS titan,j.source_match_id AS jc,m.id AS official_id,
       b.source_competition_id,b.source_season,f.batch_id,
       f.home_team_id AS home,f.away_team_id AS away,h.home_name,h.away_name,
       f.kickoff AT TIME ZONE 'Asia/Shanghai' AS kickoff,
       greatest(f.kickoff AT TIME ZONE 'Asia/Shanghai',m.kickoff_time) AS start,
       CASE WHEN f.status='finished' THEN f.home_goals ELSE r.full_home_goals END AS hg,
       CASE WHEN f.status='finished' THEN f.away_goals ELSE r.full_away_goals END AS ag,
       CASE WHEN f.status='finished' AND h.match_status='finished' THEN 'titan007:' || f.source_match_id
            WHEN f.status='finished' OR r.match_id IS NOT NULL THEN 'sporttery:' || j.source_match_id END AS ref,
       (f.source_match_id <> '2798225' OR
        (f.kickoff AT TIME ZONE 'Asia/Shanghai'=timestamp '2026-02-18 03:45'
         AND h.home_name='查尔顿' AND h.away_name='朴茨茅斯' AND f.status='finished'
         AND f.home_goals=1 AND f.away_goals=3 AND j.fixture_id IS NULL)) AS timing_verified
FROM latest b
JOIN league_reference_fixtures f ON f.batch_id=b.id
JOIN football_history_matches h ON h.batch_id=CASE WHEN b.history_batch ~ '^[0-9]+$' THEN b.history_batch::bigint END
    AND h.source_match_id=CASE WHEN f.source_match_id ~ '^[0-9]+$' THEN f.source_match_id::bigint END AND h.source_season=b.source_season
    AND h.source_competition_id::text=b.source_competition_id
JOIN football_fixture_source_links l ON l.source_name='titan007'
    AND l.id_system='matchId' AND l.source_match_id=f.source_match_id
LEFT JOIN football_fixture_source_links j ON j.fixture_id=l.fixture_id
    AND j.source_name='sporttery' AND j.id_system='jc.matchId'
LEFT JOIN official_matches m ON m.source_match_id=j.source_match_id AND m.sport_type='football'
LEFT JOIN official_results r ON r.match_id=m.id AND r.result_status IN ('final','confirmed')
    AND r.full_home_goals>=0 AND r.full_away_goals>=0
"""

# Keep supplemental results out of the league table and target population.
CROSS_FIXTURES = """
SELECT c.fixture_id,c.titan,j.source_match_id AS jc,m.id AS official_id,
       c.competition AS source_competition_id, c.source_file AS source_season,
       NULL::bigint AS batch_id,c.home,c.away,c.home_name,c.away_name,c.kickoff,
       greatest(c.kickoff,m.kickoff_time) AS start,c.hg,c.ag,'titan007:'||c.titan AS ref,
       true AS timing_verified,c.hh,c.ah,c.neutral
FROM football_cross_results c
LEFT JOIN football_fixture_source_links j ON j.fixture_id=c.fixture_id
    AND j.source_name='sporttery' AND j.id_system='jc.matchId'
LEFT JOIN official_matches m ON m.source_match_id=j.source_match_id AND m.sport_type='football'
"""

FORM_FIXTURES = f"""
({ENGLISH_FIXTURES})
UNION ALL
SELECT fixture_id,titan,jc,official_id,source_competition_id,source_season,batch_id,
       home,away,home_name,away_name,kickoff,start,hg,ag,ref,timing_verified
FROM ({CROSS_FIXTURES}) supplemental
"""
