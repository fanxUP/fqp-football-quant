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

# Target-team ESPN results are admitted only as append-only match facts already
# bound to a shared fixture. They never become league standings or sales rows.
TEAM_FORM_FIXTURES = f"""
WITH base AS ({FORM_FIXTURES}), espn AS (
    SELECT DISTINCT ON (r.fixture_id)
           r.fixture_id,
           'espn:' || r.source_match_id AS titan,
           j.source_match_id AS jc,
           m.id AS official_id,
           l.evidence->>'league_name' AS source_competition_id,
           l.evidence->>'season' AS source_season,
           NULL::bigint AS batch_id,
           (l.evidence->'team_ids'->>0)::bigint AS home,
           (l.evidence->'team_ids'->>1)::bigint AS away,
           ht.team_name_cn AS home_name,
           at.team_name_cn AS away_name,
           r.actual_kickoff_at AT TIME ZONE 'Asia/Shanghai' AS kickoff,
           r.actual_kickoff_at AT TIME ZONE 'Asia/Shanghai' AS start,
           r.full_home_goals AS hg,
           r.full_away_goals AS ag,
           'espn:' || r.source_match_id AS ref,
           true AS timing_verified
    FROM football_fixture_model_result_facts r
    JOIN football_fixture_source_links l
      ON l.source_name=r.source_name AND l.id_system=r.id_system
     AND l.source_match_id=r.source_match_id AND l.fixture_id=r.fixture_id
    JOIN teams ht ON ht.id=CASE
        WHEN l.evidence->'team_ids'->>0 ~ '^[1-9][0-9]*$'
        THEN (l.evidence->'team_ids'->>0)::bigint END
    JOIN teams at ON at.id=CASE
        WHEN l.evidence->'team_ids'->>1 ~ '^[1-9][0-9]*$'
        THEN (l.evidence->'team_ids'->>1)::bigint END
    LEFT JOIN football_fixture_source_links j
      ON j.fixture_id=r.fixture_id AND j.source_name='sporttery' AND j.id_system='jc.matchId'
    LEFT JOIN official_matches m ON m.source_match_id=j.source_match_id AND m.sport_type='football'
    WHERE r.source_name='espn' AND r.id_system='event'
      AND l.evidence->>'league_name'='eng.4'
    ORDER BY r.fixture_id,r.recorded_at DESC,r.id DESC
), conflicts AS (
    SELECT DISTINCT b.fixture_id
    FROM base b JOIN espn e USING (fixture_id)
    WHERE b.home<>e.home OR b.away<>e.away
       OR abs(extract(epoch FROM (b.start-e.start)))>1800
       OR (b.hg IS NOT NULL AND b.hg<>e.hg)
       OR (b.ag IS NOT NULL AND b.ag<>e.ag)
)
SELECT b.* FROM base b
WHERE NOT EXISTS (SELECT 1 FROM conflicts c WHERE c.fixture_id=b.fixture_id)
  AND NOT EXISTS (
      SELECT 1 FROM espn e WHERE e.fixture_id=b.fixture_id
        AND (b.hg IS NULL OR b.ag IS NULL)
  )
UNION ALL
SELECT e.* FROM espn e
WHERE NOT EXISTS (
    SELECT 1 FROM base b WHERE b.fixture_id=e.fixture_id
      AND b.hg IS NOT NULL AND b.ag IS NOT NULL
)
"""
