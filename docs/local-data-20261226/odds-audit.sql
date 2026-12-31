BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'Asia/Shanghai';
SELECT now() AS audited_at, count(*) AS matches, count(sale_stop_time) AS explicit_stops
FROM official_matches;

-- A collector clock is shared by all options from one response.
WITH observations AS (
    SELECT s.match_id, s.snapshot_time, m.kickoff_time, m.sale_stop_time,
           count(*) AS items,
           count(*) - count(DISTINCT (s.play_type, s.option_code)) AS duplicates,
           bool_and(coalesce(
               s.raw_json->>'_collector_timezone' = 'Asia/Shanghai'
               AND s.raw_json->>'_sporttery_match_id' = m.source_match_id::text
               AND s.raw_json->>'_scheduled_kickoff' = to_char(m.kickoff_time,'YYYY-MM-DD"T"HH24:MI:SS')
               AND s.raw_json->>'_capture_purpose' IS DISTINCT FROM 'prediction_quote'
               AND s.snapshot_label NOT LIKE 'official_history:%'
               AND s.is_open AND s.raw_hash IS NOT NULL, false)) AS live,
           max(s.created_at AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Shanghai') AS written
    FROM official_odds_snapshots s JOIN official_matches m ON m.id = s.match_id
    GROUP BY 1,2,3,4
)
SELECT live, count(DISTINCT match_id) AS fixtures, count(*) AS batches, sum(items) AS options,
       sum(duplicates) AS duplicate_keys,
       count(*) FILTER (WHERE snapshot_time < kickoff_time AND written < kickoff_time) AS pre,
       count(*) FILTER (WHERE snapshot_time >= kickoff_time) AS late,
       count(*) FILTER (WHERE live AND snapshot_time < kickoff_time AND written < kickoff_time
                        AND snapshot_time < sale_stop_time AND written < sale_stop_time) AS before_stop_candidates
FROM observations GROUP BY live;

SELECT capture_kind, status, count(*), sum(snapshot_count) AS items
FROM official_odds_capture_batches GROUP BY 1,2 ORDER BY 1,2;
WITH gaps AS (
    SELECT attempted_at - lag(attempted_at) OVER (PARTITION BY match_id ORDER BY attempted_at) AS gap
    FROM official_odds_capture_batches WHERE capture_kind <> 'final'
)
SELECT count(gap), min(gap), max(gap) FROM gaps;

SELECT m.source_match_id, m.kickoff_time, b.status, b.snapshot_count,
       max(s.snapshot_time) FILTER (WHERE s.snapshot_time < m.kickoff_time) AS last_pre,
       max(s.snapshot_time) AS last_seen
FROM official_odds_capture_batches b JOIN official_matches m ON m.id=b.match_id
LEFT JOIN official_odds_snapshots s ON s.match_id=m.id
    AND s.raw_json->>'_collector_timezone'='Asia/Shanghai'
    AND s.raw_json->>'_capture_purpose' IS DISTINCT FROM 'prediction_quote'
WHERE b.capture_kind='final'
GROUP BY b.id,m.source_match_id,m.kickoff_time ORDER BY 1;
-- No foreign key from snapshots to receipts. Check time-window attribution separately.
WITH observed AS (
    SELECT match_id, snapshot_time AT TIME ZONE 'Asia/Shanghai' AS received, count(*) AS items
    FROM official_odds_snapshots
    WHERE raw_json->>'_collector_timezone'='Asia/Shanghai'
      AND raw_json->>'_capture_purpose' IS DISTINCT FROM 'prediction_quote'
    GROUP BY 1,2
), attributed AS (
    SELECT o.match_id,o.received,o.items,count(b.id) AS receipts,max(b.snapshot_count) AS claimed
    FROM observed o LEFT JOIN official_odds_capture_batches b ON b.match_id=o.match_id
      AND o.received BETWEEN b.attempted_at AND b.completed_at
    GROUP BY 1,2,3
)
SELECT count(*) AS observed, count(*) FILTER (WHERE receipts=1 AND items=claimed) AS aligned
FROM attributed;
ROLLBACK;
