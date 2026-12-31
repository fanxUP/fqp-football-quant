BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT now() AT TIME ZONE 'Asia/Shanghai', count(*) AS fixtures,
       count(sale_stop_time) AS stored,
       count(*) FILTER (WHERE raw_json ? 'poolList') AS with_pools,
       count(*) FILTER (WHERE raw_json::text ~* '"[^"]*(stop|close|deadline|endSale|saleEnd)[^"]*"\s*:') AS possible_keys
FROM official_matches;
-- Keep one row per option here to avoid hiding inconsistent copies of the pool.
WITH nodes AS (
    SELECT k AS src, m.id AS fixture, n->>'poolCode' AS code, n AS pool
    FROM official_matches m CROSS JOIN (VALUES ('poolList'), ('oddsList')) AS keys(k)
    CROSS JOIN LATERAL jsonb_array_elements(m.raw_json->k) n
    UNION ALL
    SELECT 'market', match_id, play_type, raw_json->'_pool' FROM official_markets
    UNION ALL
    SELECT 'option', match_id, play_type, raw_json->'_pool' FROM official_odds_snapshots
    WHERE raw_json ? '_collector_timezone'
)
SELECT src,code,count(DISTINCT fixture) AS fixtures,count(*) AS rows,
       count(*) FILTER (WHERE NOT coalesce(pool ?| ARRAY['poolCloseDate','poolCloseTime'],false)) AS absent,
       count(*) FILTER (WHERE pool->>'poolCloseDate'='' AND pool->>'poolCloseTime'='') AS both_empty,
       count(*) FILTER (WHERE coalesce(pool->>'poolCloseDate','')<>'' OR coalesce(pool->>'poolCloseTime','')<>'') AS any_value
FROM nodes GROUP BY src,code ORDER BY src,code;
ROLLBACK;
