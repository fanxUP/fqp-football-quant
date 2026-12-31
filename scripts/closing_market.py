"""Shared last complete live market before documented sales close and kickoff."""


def live_quote_sql(alias: str, prediction: str | None = None) -> str:
    """SQL aliases come from internal queries. The fixture is always joined as m."""
    price = f"AND {alias}.sp_value>1 AND {alias}.sp_value<'Infinity'::numeric" if prediction else ""
    available = (
        f"AND {alias}.created_at <= timezone('UTC', {prediction}.predict_time AT TIME ZONE 'Asia/Shanghai')"
        if prediction
        else ""
    )
    return f"""{alias}.is_open AND {alias}.raw_hash IS NOT NULL
              AND m.sale_stop_time IS NOT NULL
              AND {alias}.snapshot_time<m.kickoff_time AND {alias}.snapshot_time<m.sale_stop_time
              AND {alias}.created_at < timezone('UTC', LEAST(m.kickoff_time,m.sale_stop_time)
                                          AT TIME ZONE 'Asia/Shanghai')
              AND {alias}.raw_json->>'_collector_timezone'='Asia/Shanghai'
              AND {alias}.raw_json->>'_sporttery_match_id'=m.source_match_id::text
              AND {alias}.raw_json->>'_scheduled_kickoff'=to_char(m.kickoff_time,'YYYY-MM-DD"T"HH24:MI:SS')
              AND {alias}.raw_json->>'_capture_purpose' IS DISTINCT FROM 'prediction_quote'
              AND {alias}.snapshot_label NOT LIKE 'official_history:%%'
              {price}
              {available}"""


def closing_market_ctes(*, review: bool) -> str:
    scope = "o.match_id=ANY(%s)" if review else "o.play_type='spf' AND m.match_status='Settled'"
    name = "o.option_name," if review else ""
    return f"""
        eligible AS MATERIALIZED (
            SELECT DISTINCT ON (o.match_id,o.play_type,o.snapshot_time,o.handicap,o.raw_hash,o.option_code)
                   o.match_id,o.play_type,o.option_code,{name}o.sp_value,
                   o.handicap,o.snapshot_time,o.id,o.raw_hash
            FROM official_odds_snapshots o JOIN official_matches m ON m.id=o.match_id
            WHERE {scope} AND {live_quote_sql("o")}
              AND (o.play_type NOT IN ('spf','rqspf') OR o.option_code IN ('h','d','a'))
              AND ((o.play_type='rqspf' AND o.handicap=trunc(o.handicap))
                   OR (o.play_type<>'rqspf' AND o.handicap IS NULL))
            ORDER BY o.match_id,o.play_type,o.snapshot_time,o.handicap,o.raw_hash,o.option_code,o.id DESC
        ), latest AS (
            SELECT DISTINCT ON (match_id,play_type) match_id,play_type,snapshot_time,handicap,raw_hash,
                   bool_and(sp_value>1 AND sp_value<'Infinity'::numeric) AS valid_prices
            FROM eligible GROUP BY match_id,play_type,snapshot_time,handicap,raw_hash
            HAVING count(*)=CASE play_type WHEN 'spf' THEN 3 WHEN 'rqspf' THEN 3
               WHEN 'bf' THEN 31 WHEN 'zjq' THEN 8 WHEN 'bqc' THEN 9 END
            ORDER BY match_id,play_type,snapshot_time DESC,max(id) DESC
        ), closing_odds AS (
            SELECT o.* FROM eligible o JOIN latest l USING (match_id,play_type,snapshot_time,raw_hash)
            WHERE l.valid_prices AND o.handicap IS NOT DISTINCT FROM l.handicap
        )"""
