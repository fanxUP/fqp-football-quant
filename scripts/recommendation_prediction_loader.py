"""Actionable prediction loader for the recommendation agent."""

from __future__ import annotations

from typing import Any

from scripts.prediction_input_fence import CURRENT_PREDICTION_INPUT_SQL
from scripts.prediction_statistics import canonical_prediction_rows_ctes
from scripts.prematch_schedule import JC_FIXTURE_NOTICE_SUPERSEDED_SQL
from scripts.result_codes import odds_option_sql, recorded_handicap_matches_sql
from scripts.sporttery_sales import (
    LIVE_STATUS_MAX_AGE,
    MISSING_OFFICIAL_CUTOFF_SQL,
    fresh_official_quote_sql,
    live_official_status_sql,
    missing_cutoff_quote_sql,
)

_LOCAL_NOW = "timezone('Asia/Shanghai', statement_timestamp())"
_UTC_NOW = "timezone('UTC', statement_timestamp())"
_STATUS_SINCE = f"{_UTC_NOW} - interval '{int(LIVE_STATUS_MAX_AGE.total_seconds())} seconds'"
_SELLABLE_MATCH = f"""
    m.sale_status = 'selling'
    AND LOWER(COALESCE(m.match_status, '')) IN ('scheduled', 'selling', 'not_started')
    AND m.kickoff_time > {_LOCAL_NOW}
    AND (
        m.sale_stop_time > {_LOCAL_NOW}
        OR (({MISSING_OFFICIAL_CUTOFF_SQL})
            AND ({live_official_status_sql(_STATUS_SINCE, _UTC_NOW)}))
    )
    AND NOT ({JC_FIXTURE_NOTICE_SUPERSEDED_SQL})
"""
_RECOMMENDATION_MARKETS = "('spf', 'rqspf', 'bf', 'zjq', 'bqc')"


def _actionable_quote_sql(quote: str) -> str:
    return f"""
        (m.sale_stop_time IS NOT NULL AND ({fresh_official_quote_sql(quote, _LOCAL_NOW)}))
        OR (m.sale_stop_time IS NULL AND ({missing_cutoff_quote_sql(quote, _LOCAL_NOW)}))
    """


def has_sellable_recommendation_markets(conn: Any) -> bool:
    """Distinguish missing predictions from an empty eligible market."""
    with conn.cursor() as cur:
        cur.execute(
            f"""SELECT EXISTS (
                SELECT 1 FROM official_matches m
                JOIN official_markets market ON market.match_id = m.id
                WHERE {_SELLABLE_MATCH}
                  AND market.play_type IN {_RECOMMENDATION_MARKETS}
                  AND market.is_open = true
                  AND EXISTS (
                      SELECT 1
                      FROM (
                          SELECT DISTINCT ON (os.option_code)
                              os.is_open, os.sp_value, os.snapshot_time, os.raw_json
                          FROM official_odds_snapshots os
                          WHERE os.match_id = m.id
                            AND os.play_type = market.play_type
                            AND os.snapshot_time < m.kickoff_time
                            AND os.snapshot_time <= {_LOCAL_NOW}
                          ORDER BY os.option_code, os.snapshot_time DESC, os.id DESC
                      ) quote
                      WHERE quote.is_open AND quote.sp_value > 1
                        AND ({_actionable_quote_sql("quote")})
                  )
            )"""
        )
        return bool(cur.fetchone()[0])


def load_actionable_predictions(conn: Any, model_names: list[str]) -> list[tuple]:
    """Load the latest evidence-complete pre-match prediction per decision key."""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            WITH RECURSIVE recommendation_matches AS MATERIALIZED (
                SELECT m.id AS match_id
                FROM official_matches m
                WHERE {_SELLABLE_MATCH}
            ), {canonical_prediction_rows_ctes(match_scope="recommendation_matches")},
            latest_prediction_ids AS (
                SELECT DISTINCT ON (
                    mp.match_id, mp.model_version_id, mp.play_type, mp.option_code
                ) mp.id
                FROM canonical_prediction_rows mp
                JOIN official_matches m ON m.id = mp.match_id
                JOIN model_versions mv ON mv.id = mp.model_version_id
                WHERE mp.play_type IN {_RECOMMENDATION_MARKETS}
                  AND mv.model_name = ANY(%s)
                  AND mv.is_active = true
                  AND mp.odds_snapshot_id IS NOT NULL
                  AND mp.feature_snapshot_id IS NOT NULL
                  AND mp.validation_status = 'valid'
                  AND ({CURRENT_PREDICTION_INPUT_SQL})
                  AND COALESCE(
                      (mp.uncertainty_reason->>'model_independent')::boolean,
                      false
                  ) = true
                  AND mp.predict_time < m.kickoff_time
                ORDER BY mp.match_id, mp.model_version_id, mp.play_type,
                         mp.option_code, mp.predict_time DESC, mp.id DESC
            )
            SELECT
                mp.id, mp.match_id, mp.model_version_id,
                mp.play_type, mp.option_code,
                mp.model_probability, mp.market_probability,
                CASE
                    WHEN latest_os.is_open AND latest_os.sp_value > 1
                    THEN mp.model_probability * latest_os.sp_value - 1
                END AS ev,
                mp.confidence_score, mp.risk_score,
                latest_os.id AS odds_snapshot_id, mp.feature_snapshot_id,
                m.home_team_name, m.away_team_name, m.league_name,
                m.kickoff_time,
                CASE WHEN latest_os.is_open AND latest_os.sp_value > 1
                     THEN latest_os.sp_value ELSE 0 END AS sp_value,
                mv.model_name, latest_os.handicap
            FROM latest_prediction_ids latest
            JOIN model_predictions mp ON mp.id = latest.id
            JOIN official_matches m ON m.id = mp.match_id
            JOIN model_versions mv ON mv.id = mp.model_version_id
            LEFT JOIN official_odds_snapshots bound_quote
              ON mp.play_type = 'rqspf' AND bound_quote.id = mp.odds_snapshot_id
             AND bound_quote.match_id = mp.match_id AND bound_quote.play_type = mp.play_type
             AND bound_quote.snapshot_time <= mp.predict_time
             AND ({recorded_handicap_matches_sql("mp", "bound_quote")})
            LEFT JOIN LATERAL (
                SELECT os.id, os.sp_value, os.is_open, os.handicap,
                       os.snapshot_time, os.raw_json
                FROM official_odds_snapshots os
                WHERE os.match_id = mp.match_id
                  AND os.play_type = mp.play_type
                  AND os.option_code = {odds_option_sql("mp.play_type", "mp.option_code")}
                  AND os.snapshot_time < m.kickoff_time
                  AND os.snapshot_time <= {_LOCAL_NOW}
                ORDER BY os.snapshot_time DESC, os.id DESC
                LIMIT 1
            ) latest_os ON mp.play_type <> 'rqspf' OR latest_os.handicap = bound_quote.handicap
            WHERE ({_actionable_quote_sql("latest_os")})
              AND (m.sale_stop_time IS NOT NULL OR (latest_os.is_open AND latest_os.sp_value > 1))
            ORDER BY ev DESC NULLS LAST
            """,
            (model_names,),
        )
        rows = cur.fetchall()
    from scripts.news_release_gate import apply_approved_news_overlay

    return apply_approved_news_overlay(conn, rows)
