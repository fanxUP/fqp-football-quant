"""Classify recorded evidence without inferring origin from equal probabilities."""

SOURCE_SQL = """
CASE
 WHEN mp.uncertainty_reason->>'model_independent' = 'true'
      AND mp.uncertainty_reason->>'signal_kind' = 'independent_signal' THEN 'independent'
 WHEN mp.uncertainty_reason->>'model_independent' IS DISTINCT FROM 'false' THEN 'unknown'
 WHEN mp.uncertainty_reason->>'signal_kind' = 'market_baseline' THEN 'baseline'
 WHEN mp.uncertainty_reason->>'signal_kind' = 'market_fallback' THEN 'fallback'
 WHEN mp.uncertainty_reason->>'signal_kind' = 'non_independent_score_projection' THEN 'projection'
 WHEN mp.uncertainty_reason->>'signal_kind' IS NULL
      AND mp.uncertainty_reason->>'derived_from' = 'official_market' THEN 'derived'
 ELSE 'unknown' END
"""

# One bucket per match. Keep derived-only and mixed outputs out of pure baseline.
TODAY_SQL = f"""
SELECT d.match_count, d.predicted_match_count, d.ai_stake_today,
       d.pending_settlement_count, d.business_date, counts.*
FROM v_dashboard_today_summary d
CROSS JOIN LATERAL (
 SELECT count(*) FILTER (WHERE category = 'baseline') AS baseline_count,
        count(*) FILTER (WHERE category = 'independent') AS independent_count,
        count(*) FILTER (WHERE category = 'other') AS non_independent_count,
        count(*) FILTER (WHERE category = 'unknown') AS unknown_count
 FROM (
   SELECT match_id, CASE
     WHEN bool_or(source = 'independent') THEN 'independent'
     WHEN bool_or(source = 'unknown') THEN 'unknown'
     WHEN bool_and(source = 'baseline') THEN 'baseline'
     ELSE 'other' END AS category
   FROM (
     SELECT mp.match_id, {SOURCE_SQL} AS source
     FROM model_predictions mp JOIN official_matches m ON m.id = mp.match_id
     WHERE m.business_date = d.business_date
   ) options
   GROUP BY match_id
 ) matches
) counts
"""
