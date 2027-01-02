"""Model predictions and simulation tickets endpoints (Stage 4)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BeforeValidator

from apps.backend.src.db import get_db
from apps.backend.src.model_catalog import CATALOG_VERSION, MODEL_CODES, public_metadata
from apps.backend.src.services.prediction_source import SOURCE_SQL
from scripts.business_time import business_timezone, business_today
from scripts.calibration_review import (
    MANUAL_REVIEW_IMPROVEMENT_THRESHOLD,
    MANUAL_REVIEW_SAMPLE_THRESHOLD,
    review_calibration_profile,
    review_calibration_trend,
)
from scripts.daily_decision_storage import (
    RECOMMENDATION_START_HOUR,
    formal_recommendation_ticket_sql,
    read_daily_recommendation_summary,
)
from scripts.model_prediction_run_loader import load_prediction_group_by_id
from scripts.odds_capture_policy import EXPECTED_OPTION_COUNTS
from scripts.prediction_statistics import (
    canonical_prediction_rows_ctes,
    get_prediction_summary_snapshot,
    latest_prediction_ctes,
    recent_prediction_rows_ctes,
)
from scripts.result_codes import odds_option_sql, recorded_handicap_matches_sql
from scripts.sporttery_collection_health import get_sporttery_collection_issues
from scripts.sporttery_sales import (
    LIVE_STATUS_MAX_AGE,
    SportterySalesWindow,
    get_sporttery_sales_window,
    live_match_quote_sql,
    live_match_sale_sql,
)

router = APIRouter(tags=["predictions"])

# Play type display names
PLAY_TYPE_NAMES: dict[str, str] = {
    "spf": "胜平负",
    "rqspf": "让球胜平负",
    "zjq": "总进球数",
    "bf": "比分",
    "bqc": "半全场",
    # Legacy aliases
    "total_goals": "总进球数",
    "score": "比分",
    "half_full": "半全场",
}

OPTION_NAMES: dict[str, str] = {
    "3": "主胜",
    "1": "平局",
    "0": "客胜",
}

RQSPF_OPTION_NAMES: dict[str, str] = {
    "3": "让胜",
    "1": "让平",
    "0": "让负",
}

# BQC semi-full mapping
BQC_HT = {"3": "胜", "1": "平", "0": "负"}
BQC_FT = {"3": "胜", "1": "平", "0": "负"}

# Score-market catch-all outcomes use stable internal codes but must never
# leak those codes into user-facing Agent recommendations.
BF_OTHER_NAMES = {"other_h": "胜其他", "other_d": "平其他", "other_a": "负其他"}
_MARKET_OPTION_COUNT_SQL = " ".join(
    f"WHEN '{play_type}' THEN {count}" for play_type, count in EXPECTED_OPTION_COUNTS.items()
)
_LIVE_LOCAL_NOW = "timezone('Asia/Shanghai', statement_timestamp())"
_LIVE_UTC_NOW = "timezone('UTC', statement_timestamp())"
_LIVE_STATUS_SINCE = (
    f"{_LIVE_UTC_NOW} - interval '{int(LIVE_STATUS_MAX_AGE.total_seconds())} seconds'"
)


def _option_name(play_type: str, option_code: str, handicap: float | None = None) -> str:
    """Get option display name, respecting play type and handicap."""
    if play_type == "rqspf":
        name = RQSPF_OPTION_NAMES.get(option_code, option_code)
    elif play_type == "bqc" and len(option_code) == 2:
        name = f"{BQC_HT.get(option_code[0], option_code[0])}{BQC_FT.get(option_code[1], option_code[1])}"
    elif play_type == "bf":
        name = BF_OTHER_NAMES.get(option_code, option_code)  # e.g. "1:0", "2:1"
    elif play_type == "zjq":
        name = f"{option_code}球" if option_code != "7" else "7+球"
    else:
        name = OPTION_NAMES.get(option_code, option_code)
    if handicap is not None:
        name = f"{name}({handicap:+g})"
    return name


@router.get("/api/recommendations/live")
def get_live_recommendations(
    limit: int = Query(20),
    match_id: Annotated[int | None, Query(gt=0)] = None,
    fallback: bool = False,
    min_ev: float = Query(-1.0, description="最低展示EV，仅用于页面筛选"),
    min_confidence: float = Query(0.0, description="最低展示置信度，仅用于页面筛选"),
):
    """Return today's Agent virtual recommendations with official SP.

    During official rest time, the latest available quotes remain visible for review.
    """
    sales_window = get_sporttery_sales_window()
    # Prefer qualifying tickets before DISTINCT ON, even if a newer one has lower EV.
    expand = fallback and sales_window.is_open and min_ev > -1
    priority = (
        "(sti.model_probability * current_odds.sp_value - 1 > %(threshold)s) DESC,"
        if expand
        else ""
    )
    restriction = "AND sti.match_id = %(match_id)s AND m.id = %(match_id)s" if match_id else ""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                WITH released_items AS (
                    SELECT DISTINCT ON (sti.match_id, sti.play_type, sti.option_code)
                        mp.id AS prediction_id,
                        sti.match_id,
                        sti.play_type,
                        sti.option_code,
                        sti.model_probability,
                        (1.0 / current_odds.sp_value)
                            / current_market.implied_probability_sum
                            AS market_probability,
                        CASE WHEN sti.model_probability > 0
                             THEN 1.0 / sti.model_probability END AS fair_odds,
                        sti.model_probability * current_odds.sp_value - 1 AS current_ev,
                        sti.confidence_score,
                        mp.predict_time,
                        mv.model_name,
                        m.home_team_name,
                        m.away_team_name,
                        m.league_name,
                        m.kickoff_time,
                        m.match_status,
                        COALESCE(m.raw_json->>'matchNumStr', m.official_match_code::text)
                            AS official_match_code,
                        current_odds.sp_value,
                        current_odds.handicap,
                        current_odds.snapshot_time,
                        fs.data_completeness_score,
                        st.strategy_pool,
                        st.risk_level
                    FROM simulation_tickets st
                    JOIN simulation_ticket_items sti ON sti.ticket_id = st.id
                    JOIN model_predictions mp ON mp.id = sti.model_prediction_id
                    JOIN model_versions mv ON mv.id = mp.model_version_id
                    JOIN official_matches m ON m.id = mp.match_id
                    LEFT JOIN match_feature_snapshots fs
                           ON fs.id = mp.feature_snapshot_id
                    LEFT JOIN official_odds_snapshots bound_quote
                           ON sti.play_type = 'rqspf'
                          AND bound_quote.id = mp.odds_snapshot_id
                          AND bound_quote.match_id = sti.match_id
                          AND bound_quote.play_type = sti.play_type
                          AND bound_quote.snapshot_time <= mp.predict_time
                          AND ({recorded_handicap_matches_sql("mp", "bound_quote")})
                    JOIN LATERAL (
                        SELECT os.sp_value, os.handicap, os.snapshot_time, os.is_open, os.raw_json
                        FROM official_odds_snapshots os
                        WHERE os.match_id = sti.match_id
                          AND os.play_type = sti.play_type
                          AND os.option_code = {odds_option_sql("sti.play_type", "sti.option_code")}
                          AND os.snapshot_time <= {_LIVE_LOCAL_NOW}
                        ORDER BY os.snapshot_time DESC, os.id DESC
                        LIMIT 1
                    ) current_odds ON current_odds.is_open AND current_odds.sp_value > 1
                      AND (sti.play_type <> 'rqspf' OR current_odds.handicap = bound_quote.handicap)
                      AND (NOT %(sales_open)s OR ({
                    live_match_quote_sql("current_odds", _LIVE_LOCAL_NOW)
                }))
                    JOIN LATERAL (
                        SELECT SUM(1.0 / latest.sp_value)
                                   AS implied_probability_sum
                        FROM (
                            SELECT DISTINCT ON (os.option_code)
                                os.option_code, os.sp_value, os.is_open, os.handicap,
                                os.snapshot_time, os.raw_json
                            FROM official_odds_snapshots os
                            WHERE os.match_id = sti.match_id
                              AND os.play_type = sti.play_type
                              AND os.snapshot_time <= {_LIVE_LOCAL_NOW}
                            ORDER BY os.option_code,
                                     os.snapshot_time DESC, os.id DESC
                        ) latest
                        WHERE latest.is_open AND latest.sp_value > 1
                          AND (NOT %(sales_open)s OR ({
                    live_match_quote_sql("latest", _LIVE_LOCAL_NOW)
                }))
                          AND (sti.play_type NOT IN ('spf', 'rqspf')
                               OR latest.option_code IN ('h', 'd', 'a'))
                          AND (sti.play_type <> 'rqspf' OR latest.handicap = current_odds.handicap)
                        HAVING COUNT(*) = CASE sti.play_type {_MARKET_OPTION_COUNT_SQL} END
                    ) current_market ON current_market.implied_probability_sum > 0
                    WHERE st.created_at >= timezone('UTC', {
                    _LIVE_LOCAL_NOW
                }::date::timestamp AT TIME ZONE 'Asia/Shanghai')
                      AND st.created_at < timezone('UTC', ({
                    _LIVE_LOCAL_NOW
                }::date + 1)::timestamp AT TIME ZONE 'Asia/Shanghai')
                      {restriction}
                      AND st.ticket_status IN ('generated', 'activated', 'purchased')
                      AND ({formal_recommendation_ticket_sql("st")})
                      AND mp.odds_snapshot_id IS NOT NULL
                      AND mp.feature_snapshot_id IS NOT NULL
                      AND mp.validation_status = 'valid'
                      AND COALESCE(
                          (mp.uncertainty_reason->>'model_independent')::boolean,
                          false
                      ) = true
                      AND LOWER(COALESCE(m.match_status, '')) IN ('scheduled', 'selling', 'not_started')
                      AND m.kickoff_time > {_LIVE_LOCAL_NOW}
                      AND (NOT %(sales_open)s OR ({
                    live_match_sale_sql(_LIVE_LOCAL_NOW, _LIVE_STATUS_SINCE, _LIVE_UTC_NOW)
                }))
                      AND mp.predict_time < m.kickoff_time
                      AND EXISTS (
                          SELECT 1
                          FROM official_markets market
                          WHERE market.match_id = m.id
                            AND market.play_type = mp.play_type
                            AND market.is_open = true
                      )
                      AND sti.model_probability * current_odds.sp_value - 1 > %(min_ev)s
                      AND (%(min_confidence)s <= 0 OR sti.confidence_score >= %(min_confidence)s)
                    ORDER BY sti.match_id, sti.play_type, sti.option_code,
                             {priority} st.created_at DESC, sti.id DESC
                )
                SELECT prediction_id, match_id, play_type, option_code,
                       model_probability, market_probability, fair_odds, current_ev,
                       confidence_score, predict_time, model_name,
                       home_team_name, away_team_name, league_name,
                       kickoff_time, match_status, handicap,
                       official_match_code, sp_value,
                       snapshot_time, data_completeness_score,
                       strategy_pool, risk_level
                       {", current_ev > %(threshold)s AS qualifies" if expand else ""}
                FROM released_items
                ORDER BY current_ev DESC, confidence_score DESC
                LIMIT %(limit)s
                """,
                {
                    "threshold": min_ev,
                    "match_id": match_id,
                    "min_ev": -1 if expand else min_ev,
                    "min_confidence": min_confidence,
                    "limit": limit,
                    "sales_open": sales_window.is_open,
                },
            )
            rows = cur.fetchall()

    # EV descending places every qualifying row before any fallback row.
    baseline = bool(expand and rows and not rows[0][23])
    if expand and not baseline:
        rows = [row for row in rows if row[23]]
    recommendations = []
    for r in rows:
        model_prob = float(r[4]) if r[4] else 0
        market_prob = float(r[5]) if r[5] else 0
        fair_odds = float(r[6]) if r[6] else 0
        ev = float(r[7]) if r[7] else 0
        confidence = float(r[8]) if r[8] is not None else None
        edge = model_prob - market_prob if market_prob > 0 else 0
        handicap = float(r[16]) if r[16] is not None else None
        official_match_code = r[17]
        sp_value = float(r[18])
        break_even_probability = 1.0 / sp_value
        breakeven_edge = model_prob - break_even_probability
        odds_snapshot_time = r[19]
        data_completeness = float(r[20]) if r[20] is not None else None

        recommendations.append(
            {
                "prediction_id": r[0],
                "match_id": r[1],
                "play_type": r[2],
                "play_type_name": PLAY_TYPE_NAMES.get(r[2], r[2]),
                "option_code": r[3],
                "option_name": _option_name(r[2], r[3], handicap),
                "model_probability": round(model_prob, 4),
                "market_probability": round(market_prob, 4),
                "sp_value": round(sp_value, 2),
                "fair_odds": round(fair_odds, 2),
                "ev": round(ev, 4),
                "edge": round(edge, 4),
                "market_edge": round(edge, 4),
                "break_even_probability": round(break_even_probability, 4),
                "breakeven_edge": round(breakeven_edge, 4),
                "confidence": round(confidence, 4) if confidence is not None else None,
                "odds_snapshot_time": odds_snapshot_time.isoformat()
                if hasattr(odds_snapshot_time, "isoformat")
                else str(odds_snapshot_time),
                "data_completeness": round(data_completeness, 1)
                if data_completeness is not None
                else None,
                "validation_status": "valid",
                "model_independent": True,
                "strategy_pool": r[21],
                "risk_level": r[22],
                "predict_time": r[9].isoformat() if hasattr(r[9], "isoformat") else str(r[9]),
                "model_name": r[10],
                "home_team": r[11],
                "away_team": r[12],
                "league": r[13],
                "kickoff_time": r[14].isoformat()
                if hasattr(r[14], "isoformat")
                else str(r[14])
                if r[14]
                else None,
                "match_status": r[15],
                "match_num_str": official_match_code,
                "ht_home_goals": None,
                "ht_away_goals": None,
                "ft_home_goals": None,
                "ft_away_goals": None,
                "et_home_goals": None,
                "et_away_goals": None,
                "pk_home_goals": None,
                "pk_away_goals": None,
                "spf_result": None,
                "rqspf_result": None,
                "total_goals_result": None,
                "score_result": None,
                "half_full_result": None,
            }
        )

    return {
        "status": "ok",
        **({"baseline": baseline} if fallback else {}),
        "recommendations": recommendations,
        "total": len(recommendations),
        "sales_window": sales_window.as_dict(),
    }


def _parse_iso_date(value: str) -> date:
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("日期格式必须为 YYYY-MM-DD")
    return day


_IsoDate = Annotated[date, BeforeValidator(_parse_iso_date)]


def _require_current_date(requested: date | None, today: date) -> None:
    if requested is not None and requested != today:
        raise HTTPException(422, detail=f"仅支持当前业务日 {today.isoformat()}")


@router.post("/api/models/predict/date/{date}")
def predict_models_for_date(date: _IsoDate, dry_run: bool = Query(True)):
    """Run due predictions only for fixtures on today's official business date."""
    _require_current_date(date, business_today())
    if dry_run:
        return {"status": "dry_run", "date": date.isoformat()}
    from scripts.jobs.run_model_prediction import run_due

    return {**run_due(fixture_date=date), "date": date.isoformat()}


def _read_prediction_summary(
    cur: Any, latest_ctes: str, params: dict[str, Any]
) -> dict[str, Any] | None:
    cur.execute(
        f"""
        WITH RECURSIVE {latest_ctes}, latest_ids AS (
            SELECT mapped.prediction_id AS id FROM latest_groups g
            JOIN model_prediction_group_options mapped ON mapped.group_id = g.group_id
            UNION ALL
            SELECT id FROM legacy_latest
        )
        SELECT
            COUNT(*) AS total,
            COUNT(*) FILTER (WHERE mp.ev > 0) AS positive_ev_count,
            AVG(mp.confidence_score) AS avg_confidence,
            COUNT(DISTINCT mv.model_name) AS model_count,
            MAX(mp.predict_time) AS latest_predict_time
        FROM latest_ids latest
        JOIN LATERAL (
            SELECT p.* FROM model_predictions p WHERE p.id = latest.id OFFSET 0
        ) mp ON true
        JOIN model_versions mv ON mv.id = mp.model_version_id
        JOIN official_matches m ON m.id = mp.match_id
        WHERE mp.validation_status = 'valid'
          AND mp.predict_time < m.kickoff_time
        """,
        params,
    )
    row = cur.fetchone()
    if row is None:
        return None
    return {
        "total": int(row[0] or 0),
        "positive_ev_count": int(row[1] or 0),
        "avg_confidence": float(row[2]) if row[2] is not None else None,
        "model_count": int(row[3] or 0),
        "latest_predict_time": (
            row[4].isoformat()
            if row[4] is not None and hasattr(row[4], "isoformat")
            else str(row[4])
            if row[4] is not None
            else None
        ),
    }


def _read_prediction_rows(
    cur: Any, recent_ctes: str, params: dict[str, Any], *, research_details: bool = False
) -> list[dict[str, Any]]:
    research_columns = (
        """,
        CASE WHEN mp.uncertainty_reason->>'signal_kind' IN (
            'market_baseline', 'market_fallback', 'non_independent_score_projection', 'independent_signal'
        ) THEN mp.uncertainty_reason->>'signal_kind' END,
        prediction_group.market_variant,
        CASE WHEN prediction_group.group_status = 'complete'
             THEN jsonb_array_length(prediction_group.expected_options) END,
        COALESCE(mp.validation_status = 'valid' AND mp.predict_time < m.kickoff_time, false)
        """
        if research_details
        else ""
    )
    cur.execute(
        f"""
        {recent_ctes}
        SELECT mp.id, mp.match_id, mp.predict_time,
           mv.model_name, mp.play_type, mp.option_code,
           COALESCE(mp.raw_model_probability, mp.model_probability),
           mp.model_probability, mp.market_probability,
           mp.fair_odds, mp.ev, mp.confidence_score,
           m.home_team_name, m.away_team_name,
           mv.id, mv.version, mv.model_type, mv.feature_set_version,
           fs.id, fs.snapshot_time, fs.feature_version,
           jsonb_build_object(
               'strength', (fs.home_team_market_value IS NOT NULL
                       OR fs.away_team_market_value IS NOT NULL
                       OR fs.team_market_value_diff IS NOT NULL
                       OR fs.team_market_value_ratio IS NOT NULL
                       OR fs.home_attack_strength_score IS NOT NULL
                       OR fs.away_attack_strength_score IS NOT NULL
                       OR fs.home_defense_strength_score IS NOT NULL
                       OR fs.away_defense_strength_score IS NOT NULL),
               'lineup', (fs.home_lineup_confirmed IS NOT NULL
                       OR fs.away_lineup_confirmed IS NOT NULL
                       OR fs.home_starting_11_value IS NOT NULL
                       OR fs.away_starting_11_value IS NOT NULL
                       OR fs.starting_11_value_diff IS NOT NULL
                       OR fs.home_lineup_strength_score IS NOT NULL
                       OR fs.away_lineup_strength_score IS NOT NULL
                       OR fs.lineup_strength_diff IS NOT NULL),
               'absence', (fs.home_absence_impact_score IS NOT NULL
                       OR fs.away_absence_impact_score IS NOT NULL
                       OR fs.absence_impact_diff IS NOT NULL
                       OR fs.home_key_absence_count IS NOT NULL
                       OR fs.away_key_absence_count IS NOT NULL),
               'rest', (fs.home_rotation_risk_score IS NOT NULL
                       OR fs.away_rotation_risk_score IS NOT NULL
                       OR fs.rotation_risk_diff IS NOT NULL
                       OR fs.home_rest_days IS NOT NULL
                       OR fs.away_rest_days IS NOT NULL
                       OR fs.rest_days_diff IS NOT NULL),
               'travel', (fs.stadium_id IS NOT NULL
                       OR fs.away_travel_distance_km IS NOT NULL
                       OR fs.timezone_diff IS NOT NULL
                       OR fs.altitude_m IS NOT NULL
                       OR fs.away_travel_fatigue_score IS NOT NULL),
               'weather', (fs.temperature_2m IS NOT NULL
                       OR fs.precipitation IS NOT NULL
                       OR fs.wind_speed_10m IS NOT NULL
                       OR fs.weather_impact_score IS NOT NULL
                       OR fs.goal_expectation_weather_adjustment IS NOT NULL),
               'motivation', (fs.home_motivation_score IS NOT NULL
                       OR fs.away_motivation_score IS NOT NULL
                       OR fs.motivation_diff IS NOT NULL
                       OR fs.home_must_win IS NOT NULL
                       OR fs.away_must_win IS NOT NULL
                       OR fs.home_draw_enough IS NOT NULL
                       OR fs.away_draw_enough IS NOT NULL),
               'tournament', (fs.home_avoid_strong_opponent_score IS NOT NULL
                       OR fs.away_avoid_strong_opponent_score IS NOT NULL
                       OR fs.home_tanking_risk_score IS NOT NULL
                       OR fs.away_tanking_risk_score IS NOT NULL
                       OR fs.tournament_incentive_risk_score IS NOT NULL)
           ), od.id, od.snapshot_time, prediction_group.id{research_columns},
           {SOURCE_SQL}, od.sp_value, od.handicap
        FROM recent mp
        JOIN model_versions mv ON mv.id = mp.model_version_id
        JOIN official_matches m ON m.id = mp.match_id
        LEFT JOIN match_feature_snapshots fs
          ON fs.id = mp.feature_snapshot_id AND fs.match_id = mp.match_id
         AND fs.snapshot_time <= mp.predict_time
        LEFT JOIN official_odds_snapshots od
          ON od.id = mp.odds_snapshot_id AND od.match_id = mp.match_id
         AND od.play_type = mp.play_type
         AND od.option_code = CASE WHEN mp.play_type IN ('spf', 'rqspf') THEN CASE mp.option_code
             WHEN '3' THEN 'h' WHEN '1' THEN 'd' WHEN '0' THEN 'a'
             ELSE mp.option_code END ELSE mp.option_code END
         AND (mp.play_type <> 'rqspf' OR (od.handicap IS NOT NULL
              AND {recorded_handicap_matches_sql("mp", "od")}))
         AND od.snapshot_time <= mp.predict_time
        LEFT JOIN model_prediction_group_options prediction_group_option
          ON prediction_group_option.prediction_id = mp.id
        LEFT JOIN model_prediction_groups prediction_group
          ON prediction_group.id = prediction_group_option.group_id
        ORDER BY mp.predict_time DESC, mp.ev DESC, mp.id DESC
        """,
        params,
    )
    rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "match_id": r[1],
            "predict_time": r[2].isoformat() if hasattr(r[2], "isoformat") else str(r[2]),
            "model_name": r[3],
            "play_type": r[4],
            "option_code": r[5],
            "raw_model_probability": float(r[6]) if r[6] is not None else None,
            "model_probability": float(r[7]) if r[7] is not None else None,
            "feature_adjusted": (
                r[6] is not None and r[7] is not None and abs(float(r[7]) - float(r[6])) > 1e-9
            ),
            "market_probability": float(r[8]) if r[8] is not None else None,
            "fair_odds": float(r[9]) if r[9] is not None else None,
            "ev": float(r[10]) if r[10] is not None else None,
            "confidence": float(r[11]) if r[11] is not None else None,
            "home_team": r[12],
            "away_team": r[13],
            "research_evidence": {
                **(
                    {
                        "source_category": r[-3],
                        "bound_sp": float(r[-2]) if r[-2] is not None else None,
                        "bound_handicap": float(r[-1]) if r[-1] is not None else None,
                    }
                    if len(r) == (32 if research_details else 28)
                    else {}
                ),
                "model_version_id": r[14],
                "model_version": r[15],
                "model_type": r[16],
                "feature_set_version": r[17],
                "feature_snapshot_id": r[18],
                "feature_snapshot_time": r[19].isoformat() if r[19] else None,
                "feature_version": r[20],
                "feature_categories": [
                    key for key, present in (r[21] or {}).items() if present is True
                ],
                "odds_snapshot_id": r[22],
                "odds_snapshot_time": r[23].isoformat() if r[23] else None,
                "prediction_group_id": str(r[24]) if len(r) > 24 and r[24] else None,
                **(
                    {
                        "signal_kind": r[25],
                        "market_variant": r[26],
                        "group_option_count": r[27],
                        "valid_prematch": r[28],
                    }
                    if research_details
                    else {}
                ),
            },
        }
        for r in rows
    ]


@router.get("/api/models/predictions")
@router.get("/api/predictions")
def list_predictions(
    match_id: int | None = Query(None, ge=1),
    limit: int = Query(20, ge=1, le=500),
    include_summary: bool = True,
    summary_only: bool = False,
):
    """List recent predictions and optionally attach a cached full-scope summary."""
    summary = None
    summary_meta = None
    with get_db() as conn:
        with conn.cursor() as cur:
            # JIT compilation dominates these index-seek plans at real catalog
            # sizes. Limit the setting to this read transaction; pooled sessions
            # return to their normal settings on commit/rollback.
            cur.execute("SET LOCAL jit = off")
            latest_ctes = (
                latest_prediction_ctes(filter_match=True) if match_id is not None else None
            )
            params = {"match_id": match_id, "limit": limit}
            if summary_only:
                if match_id is None:
                    snapshot = get_prediction_summary_snapshot(conn)
                    summary, summary_meta = snapshot["summary"], snapshot["meta"]
                else:
                    assert latest_ctes is not None
                    summary = _read_prediction_summary(cur, latest_ctes, params)
                    summary_meta = {
                        "status": "live",
                        "data_as_of": None,
                        "last_success_at": None,
                        "last_attempt_at": None,
                        "age_seconds": 0,
                        "stale_after_seconds": None,
                        "is_stale": False,
                    }
                return {
                    "predictions": [],
                    "total": summary["total"] if summary is not None else None,
                    "summary": summary,
                    "summary_meta": summary_meta,
                }
            recent_ctes = (
                f"""
                WITH RECURSIVE {latest_ctes}, latest_ids AS (
                    SELECT mapped.prediction_id AS id FROM latest_groups g
                    JOIN model_prediction_group_options mapped ON mapped.group_id = g.group_id
                    UNION ALL
                    SELECT id FROM legacy_latest
                ), recent AS MATERIALIZED (
                    SELECT mp.* FROM latest_ids latest
                    JOIN LATERAL (
                        SELECT p.* FROM model_predictions p WHERE p.id = latest.id OFFSET 0
                    ) mp ON true
                    JOIN model_versions mv ON mv.id = mp.model_version_id
                    JOIN official_matches m ON m.id = mp.match_id
                    WHERE mp.validation_status = 'valid'
                      AND mp.predict_time < m.kickoff_time
                    ORDER BY mp.predict_time DESC, mp.ev DESC, mp.id DESC
                    LIMIT %(limit)s
                )
            """
                if match_id is not None
                else recent_prediction_rows_ctes()
            )
            predictions = _read_prediction_rows(
                cur,
                recent_ctes,
                {**params, "seed_limit": max(1000, limit * 4)} if match_id is None else params,
            )
            if include_summary:
                if match_id is None:
                    snapshot = get_prediction_summary_snapshot(conn)
                    summary, summary_meta = snapshot["summary"], snapshot["meta"]
                else:
                    assert latest_ctes is not None
                    summary = _read_prediction_summary(cur, latest_ctes, params)
                    summary_meta = {
                        "status": "live",
                        "data_as_of": None,
                        "last_success_at": None,
                        "last_attempt_at": None,
                        "age_seconds": 0,
                        "stale_after_seconds": None,
                        "is_stale": False,
                    }
    return {
        "predictions": predictions,
        "total": summary["total"] if summary is not None else None,
        "summary": summary,
        "summary_meta": summary_meta,
    }


@router.get("/api/models/research-predictions")
def list_research_predictions(
    prediction_id: Annotated[int | None, Query(ge=1)] = None,
    model_version_id: Annotated[int | None, Query(ge=1)] = None,
    predict_time: datetime | None = None,
):
    """Read a few entire recent matches, or the original history for a narrow lookup."""
    filters = []
    if prediction_id is not None:
        filters.append("p.id = %(prediction_id)s")
    if model_version_id is not None:
        filters.append("p.model_version_id = %(model_version_id)s")
    if predict_time is not None:
        if predict_time.tzinfo is not None:
            predict_time = predict_time.astimezone(business_timezone()).replace(tzinfo=None)
        filters.append("""
            p.predict_time >= date_trunc('minute', %(predict_time)s::timestamp)
            AND p.predict_time < date_trunc('minute', %(predict_time)s::timestamp) + interval '1 minute'
        """)

    if filters:
        if prediction_id is None:
            # Time/variant searches use the existing valid-history index. An
            # exact ID still opens invalid or post-kickoff rows for audit.
            filters.append("p.validation_status = 'valid'")
        # Match stored identities first, then load every option of any matched group.
        # A raw lookup by ID also reaches superseded and invalidated evidence.
        recent_ctes = f"""
            WITH history_seeds AS MATERIALIZED (
                SELECT p.id
                FROM model_predictions p
                WHERE {" AND ".join(filters)}
                ORDER BY p.predict_time DESC, p.ev DESC, p.id DESC LIMIT 50
            ), history_ids AS (
                SELECT siblings.prediction_id AS id
                FROM history_seeds seed
                JOIN model_prediction_group_options original ON original.prediction_id = seed.id
                JOIN model_prediction_group_options siblings ON siblings.group_id = original.group_id
                UNION
                SELECT id FROM history_seeds
            ), recent AS (
                SELECT p.* FROM history_ids ids
                JOIN model_predictions p ON p.id = ids.id
            )
        """
    else:
        canonical = canonical_prediction_rows_ctes(
            match_scope="research_match_scope", active_versions_only=True
        )
        recent_ctes = f"""
            WITH RECURSIVE research_match_scope AS MATERIALIZED (
                SELECT m.id AS match_id
                FROM official_matches m
                WHERE EXISTS (
                    SELECT 1 FROM model_predictions p
                    JOIN model_versions mv ON mv.id = p.model_version_id
                    WHERE p.match_id = m.id AND mv.is_active
                      AND p.validation_status = 'valid' AND p.predict_time < m.kickoff_time
                )
                ORDER BY m.kickoff_time DESC, m.id DESC LIMIT 6
            ), {canonical}, recent AS (
                SELECT p.* FROM canonical_prediction_rows p
                JOIN official_matches m ON m.id = p.match_id
                WHERE p.validation_status = 'valid' AND p.predict_time < m.kickoff_time
            )
        """

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL jit = off")
            return {
                "predictions": _read_prediction_rows(
                    cur,
                    recent_ctes,
                    {
                        "prediction_id": prediction_id,
                        "model_version_id": model_version_id,
                        "predict_time": predict_time,
                    },
                    research_details=True,
                )
            }


@router.get("/api/models/prediction-groups/{group_id}/feature-context")
def get_prediction_group_feature_context(
    group_id: Annotated[UUID, Path(description="Immutable prediction group ID")],
):
    """Return only the integrity-checked input context for one output group."""
    with get_db() as conn:
        group = load_prediction_group_by_id(conn, group_id=group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Prediction group not found")

    context = group.get("feature_context") if group.get("status") == "complete" else None
    context_status = (
        "invalid_integrity"
        if group.get("status") != "complete"
        else "recorded"
        if context is not None
        else "not_recorded"
    )
    predict_time = group.get("predict_time")
    return {
        "group_id": str(group["group_id"]),
        "run_id": str(group["run_id"]),
        "match_id": group["match_id"],
        "model_version_id": group["model_version_id"],
        "play_type": group["play_type"],
        "predict_time": predict_time.isoformat()
        if predict_time is not None and hasattr(predict_time, "isoformat")
        else str(predict_time)
        if predict_time is not None
        else None,
        "context_status": context_status,
        "feature_context": context,
    }


@router.get("/api/models/versions")
def list_model_versions(limit: int = Query(50)):
    """List model versions for API contract compatibility."""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, model_name, version, parameters_json, training_start_date,
                       training_end_date, is_active, created_at
                FROM model_versions
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (limit,),
            )
            rows = cur.fetchall()
    return {
        "versions": [
            {
                "id": row[0],
                "model_name": row[1],
                "version": row[2],
                "parameters_json": row[3],
                "training_start_date": str(row[4]) if row[4] else None,
                "training_end_date": str(row[5]) if row[5] else None,
                # Compatibility aliases retained for existing API consumers.
                "training_window_start": str(row[4]) if row[4] else None,
                "training_window_end": str(row[5]) if row[5] else None,
                "is_active": row[6],
                "created_at": row[7].isoformat() if hasattr(row[7], "isoformat") else str(row[7]),
            }
            for row in rows
        ],
        "total": len(rows),
    }


@router.get("/api/models/overview")
def get_prediction_model_overview():
    """Return read-only runtime state for the supported prediction models."""
    with get_db() as conn:
        with conn.cursor() as cur:
            # Match the indexed latest-identity read used by prediction summaries.
            # The compatibility view ranks the entire legacy history before this
            # endpoint can aggregate its few supported model versions.
            cur.execute("SET LOCAL jit = off")
            latest_ctes = latest_prediction_ctes(
                filter_match=False, match_scope="overview_match_scope"
            )
            cur.execute(
                f"""
                WITH RECURSIVE current_versions AS (
                    SELECT DISTINCT ON (model_name)
                           id, model_name, version, is_active,
                           training_start_date, training_end_date, created_at
                    FROM model_versions
                    WHERE model_name = ANY(%(model_names)s)
                    ORDER BY model_name, is_active DESC, created_at DESC, id DESC
                ), current_calibrations AS (
                    SELECT DISTINCT ON (model_name, play_type)
                           model_name, play_type, method_name, sample_count,
                           log_loss_before, log_loss_after,
                           (parameters_json ->> 'temperature')::numeric AS temperature,
                           training_end_date
                    FROM probability_calibration_profiles
                    WHERE is_active = true
                    ORDER BY model_name, play_type, created_at DESC, id DESC
                ), overview_match_scope AS MATERIALIZED (
                    SELECT m.id AS match_id FROM official_matches m
                    WHERE EXISTS (
                        SELECT 1 FROM model_predictions p
                        WHERE p.match_id = m.id
                          AND p.model_version_id = ANY(ARRAY(SELECT id FROM current_versions))
                    )
                ), {latest_ctes}, latest_prediction_ids AS (
                    SELECT mapped.prediction_id AS id
                    FROM latest_groups groups
                    JOIN model_prediction_group_options mapped
                      ON mapped.group_id = groups.group_id
                    UNION ALL
                    SELECT id FROM legacy_latest
                ), prediction_stats AS MATERIALIZED (
                    SELECT mp.model_version_id,
                           COUNT(DISTINCT mp.match_id) AS valid_prediction_match_count,
                           MAX(mp.predict_time) AS latest_prediction_at
                    FROM latest_prediction_ids latest
                    JOIN LATERAL (
                        SELECT p.model_version_id, p.match_id, p.predict_time,
                               p.validation_status
                        FROM model_predictions p
                        WHERE p.id = latest.id OFFSET 0
                    ) mp ON true
                    JOIN current_versions cv ON cv.id = mp.model_version_id
                    WHERE mp.validation_status = 'valid'
                    GROUP BY mp.model_version_id
                )
                SELECT cv.model_name, cv.id, cv.version, cv.is_active,
                       cv.training_start_date, cv.training_end_date, cv.created_at,
                       COALESCE(prediction_stats.valid_prediction_match_count, 0),
                       prediction_stats.latest_prediction_at,
                       cp.method_name, cp.sample_count, cp.log_loss_before,
                       cp.log_loss_after, cp.temperature, cp.training_end_date
                FROM current_versions cv
                LEFT JOIN prediction_stats ON prediction_stats.model_version_id = cv.id
                LEFT JOIN current_calibrations cp
                  ON cp.model_name = cv.model_name AND cp.play_type = 'spf'
                """,
                {"model_names": list(MODEL_CODES)},
            )
            rows = cur.fetchall()

    states = {
        row[0]: {
            "code": row[0],
            "isActive": bool(row[3]),
            "version": row[2],
            "versionCreatedAt": row[6].isoformat() if row[6] else None,
            "trainingStartDate": str(row[4]) if row[4] else None,
            "trainingEndDate": str(row[5]) if row[5] else None,
            "validPredictionMatchCount": int(row[7] or 0),
            "latestPredictionAt": row[8].isoformat() if row[8] else None,
            "calibration": (
                {
                    "methodName": row[9],
                    "sampleCount": int(row[10]),
                    "logLossBefore": float(row[11]),
                    "logLossAfter": float(row[12]),
                    "temperature": float(row[13]),
                    "trainingEndDate": str(row[14]) if row[14] else None,
                    "rolloutMode": "shadow",
                }
                if len(row) > 14 and row[9] is not None
                else None
            ),
        }
        for row in rows
    }
    models = [
        states.get(
            code,
            {
                "code": code,
                "isActive": False,
                "version": None,
                "versionCreatedAt": None,
                "trainingStartDate": None,
                "trainingEndDate": None,
                "validPredictionMatchCount": 0,
                "latestPredictionAt": None,
                "calibration": None,
            },
        )
        for code in MODEL_CODES
    ]
    for model in models:
        model["metadata"] = public_metadata(model["code"])
    return {"models": models, "total": len(models), "catalogVersion": CATALOG_VERSION}


@router.get("/api/models/calibration-profiles")
def get_calibration_profiles(limit: int = Query(12, ge=1, le=60)):
    """Return calibration history and advisory review status without promotion."""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT model_name, play_type, method_name, calibration_version,
                       parameters_json, sample_count, log_loss_before, log_loss_after,
                       training_end_date, is_active, created_at
                FROM probability_calibration_profiles
                WHERE play_type = 'spf'
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,
                (limit,),
            )
            rows = cur.fetchall()

    profiles = []
    profiles_by_model: dict[str, list[dict[str, object]]] = {}
    for row in rows:
        raw = {
            "sample_count": int(row[5]),
            "log_loss_before": float(row[6]),
            "log_loss_after": float(row[7]),
        }
        parameters = row[4] or {}
        profile = {
            "modelCode": row[0],
            "playType": row[1],
            "methodName": row[2],
            "version": row[3],
            "temperature": float(parameters["temperature"]),
            "sampleCount": raw["sample_count"],
            "logLossBefore": raw["log_loss_before"],
            "logLossAfter": raw["log_loss_after"],
            "trainingEndDate": str(row[8]) if row[8] else None,
            "isActive": bool(row[9]),
            "createdAt": row[10].isoformat() if row[10] else None,
            "review": review_calibration_profile(raw),
        }
        profiles.append(profile)
        profiles_by_model.setdefault(row[0], []).append(
            {
                "created_at": profile["createdAt"],
                "log_loss_after": raw["log_loss_after"],
                "sample_count": raw["sample_count"],
            }
        )
    trends = [
        {"modelCode": model_code, **review_calibration_trend(model_profiles)}
        for model_code, model_profiles in profiles_by_model.items()
    ]
    return {
        "profiles": profiles,
        "trends": trends,
        "policy": {
            "sampleThreshold": MANUAL_REVIEW_SAMPLE_THRESHOLD,
            "improvementThreshold": MANUAL_REVIEW_IMPROVEMENT_THRESHOLD,
            "affectsDecisionPath": False,
        },
    }


@router.get("/api/recommendations/screening-summary")
def get_screening_summary(
    day: date | None = None,
    days: Annotated[int, Query(ge=1, le=90)] = 30,
):
    from scripts.recommendation_checks import read_screening_summary

    with get_db() as conn:
        return read_screening_summary(conn, day or business_today(), days)


@router.get("/api/recommendations/checks")
def get_recommendation_checks(day: date, check_id: Annotated[int | None, Query(gt=0)] = None):
    from scripts.recommendation_checks import read_checks

    with get_db() as conn:
        return read_checks(conn, day, check_id)


@router.get("/api/recommendations/candidates")
def get_recommendation_candidates(
    limit: int = Query(100, ge=1, le=500),
    match_id: Annotated[int | None, Query(gt=0)] = None,
):
    """Return read-only candidates backed by the latest qualifying predictions."""
    from scripts.betting_ledger import read_match_recommendation_counts
    from scripts.jobs.run_recommendation_candidate import (
        CandidatePool,
        load_recommendation_candidates,
    )

    sales_window = get_sporttery_sales_window()
    day = sales_window.current_time.date()
    with get_db() as conn:
        context = {}
        if match_id is not None:
            from scripts.recommendation_checks import match_archive_context

            found = match_archive_context(conn, match_id, sales_window.current_time)
            if found:
                target, context = found
                if context["historical"]:
                    total, included = read_match_recommendation_counts(conn, target, match_id)
                    return {
                        "match_check": {
                            **context,
                            "match_id": match_id,
                            "date": target.isoformat(),
                            "total": total,
                            "included": included,
                            "current": "仅回看存档",
                        },
                        "status": "not_due",
                        "candidates": [],
                        "total": 0,
                        "note": "仅回看存档",
                    }
        decision_status, decision_reason, ticket_total = read_daily_recommendation_summary(
            conn, day
        )
        issues = get_sporttery_collection_issues(conn, sales_window)
        pool = (
            load_recommendation_candidates(
                conn,
                sales_window=sales_window,
                collection_issues=issues,
                explain_match_id=match_id,
            )
            if sales_window.is_open
            else CandidatePool("not_due", sales_window.message)
        )
        extra = {}
        if match_id is not None:
            total, included = read_match_recommendation_counts(conn, day, match_id)
            extra["match_check"] = {
                **context,
                "match_id": match_id,
                "date": day.isoformat(),
                "total": total,
                "included": included,
                "current": pool.match_check or pool.note,
            }
    ticket_status, ticket_reason = _recommendation_ticket_status(
        sales_window, ticket_total, decision_status, decision_reason, pool.status, pool.note
    )
    fields = (
        "match_id",
        "home_team",
        "away_team",
        "play_type",
        "option_code",
        "model_probability",
        "sp_value",
        "handicap",
    )
    return {
        **extra,
        "status": pool.status,
        "candidates": [
            {key: candidate[key] for key in fields} for candidate in pool.candidates[:limit]
        ],
        "value_candidates": [
            {key: item[key] for key in (*fields, "ev", "single_allowed")}
            for item in pool.value_candidates[:limit]
        ],
        "value_total": len(pool.value_candidates),
        "total": len(pool.candidates),
        "note": pool.note,
        "ticket_state": {
            "date": day.isoformat(),
            "total": ticket_total,
            "status": ticket_status,
            "reason": ticket_reason,
        },
        "collection_issues": issues,
    }


def _recommendation_ticket_status(
    sales_window: SportterySalesWindow,
    ticket_total: int,
    decision_status: str | None,
    decision_reason: str | None,
    candidate_status: str,
    candidate_note: str,
) -> tuple[str, str]:
    if ticket_total:
        return "generated", ""
    if decision_status == "purchased":
        return "tickets_missing", "已记录预算分配，但当前查不到推荐票单"

    now = sales_window.current_time
    if now >= sales_window.closes_at:
        if decision_status == "abstained" and decision_reason:
            reason, failure_marker, _ = decision_reason.partition("推荐任务执行失败：")
            return "sales_closed", f"{reason}推荐任务执行失败" if failure_marker else reason
        reason = "今日竞彩销售已结束，未生成模拟推荐票"
        if decision_status == "failed":
            reason += "。最近一次推荐任务执行失败"
        elif decision_reason and decision_status in {
            "collection_unavailable",
            "waiting_prediction",
            "no_sellable_matches",
            "insufficient_conditions",
        }:
            reason += f"。最后一次检查：{decision_reason}"
        return "sales_closed", reason
    if not sales_window.is_open:
        return "sales_closed", sales_window.message
    if now.hour < RECOMMENDATION_START_HOUR:
        return "not_due", f"北京时间 {RECOMMENDATION_START_HOUR}:00 起检查是否可以生成推荐票"
    if decision_status == "failed":
        return "failed", "最近一次推荐任务执行失败，等待调度重试"
    if candidate_status == "ready":
        return "waiting_generation", "候选已就绪，等待推荐任务生成票单"
    return candidate_status, candidate_note


@router.post("/api/recommendations/generate")
def generate_recommendations(date: _IsoDate | None = None, dry_run: bool = Query(True)):
    """Generate the current business day's virtual recommendations."""
    sales_window = get_sporttery_sales_window()
    today = sales_window.current_time.date()
    _require_current_date(date, today)
    if dry_run:
        return {"status": "dry_run", "date": today.isoformat()}
    from scripts.jobs.run_recommendation_candidate import run

    return {**run(dry_run=False, sales_window=sales_window), "date": today.isoformat()}


@router.get("/api/recommendations/daily")
def list_daily_recommendations(
    date: _IsoDate | None = None,
    limit: int = Query(20, ge=0),
    offset: int = Query(0, ge=0),
):
    """Read saved virtual recommendation tickets for one business date."""
    day = date or business_today()
    return {**_read_ticket_page(limit=limit, offset=offset, plan_date=day), "date": day.isoformat()}


@router.post("/api/recommendations/{ticket_id}/invalidate")
def invalidate_recommendation(ticket_id: int):
    """Invalidate a recommendation without racing its settlement."""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE simulation_tickets ticket
                SET ticket_status = 'invalidated'
                WHERE ticket.id = %s
                  AND ticket.ticket_status IS DISTINCT FROM 'settled'
                  AND NOT EXISTS (
                      SELECT 1 FROM ticket_settlements settlement
                      WHERE settlement.ticket_source = 'simulation'
                        AND settlement.ticket_id = ticket.id
                  )
                """,
                (ticket_id,),
            )
            ok = cur.rowcount > 0
            if not ok:
                cur.execute("SELECT 1 FROM simulation_tickets WHERE id = %s", (ticket_id,))
                if cur.fetchone():
                    raise HTTPException(409, "已结算的推荐票不能作废")
        conn.commit()
    return {"status": "ok" if ok else "not_found", "ticket_id": ticket_id}


@router.get("/api/tickets")
def list_tickets(
    status: str | None = Query(None),
    limit: int = Query(20, ge=0),
    offset: int = Query(0, ge=0),
):
    """Return a simulation ticket page and the total matching the status filter."""
    return _read_ticket_page(limit=limit, offset=offset, status=status)


@router.get("/api/recommendations/tickets/{ticket_id}")
def get_recommendation_ticket(ticket_id: int):
    """Read one recommendation ticket directly from the archive."""
    page = _read_ticket_page(limit=1, offset=0, ticket_id=ticket_id)
    if not page["tickets"]:
        raise HTTPException(404, "推荐票单不存在")
    return page["tickets"][0]


def _read_ticket_page(
    *,
    limit: int,
    offset: int,
    status: str | None = None,
    plan_date: date | None = None,
    ticket_id: int | None = None,
) -> dict[str, Any]:
    filters = []
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if ticket_id is not None:
        filters.append("st.id = %(ticket_id)s")
        params["ticket_id"] = ticket_id
    if status:
        filters.append("st.ticket_status = %(status)s")
        params["status"] = status
    if plan_date is not None:
        # Legacy tickets without a plan store their creation timestamp in naive UTC.
        filters.append("""
            (st.budget_plan_id = (SELECT id FROM daily_budget_plans WHERE plan_date = %(day)s)
             OR (st.budget_plan_id IS NULL
                 AND st.created_at >= timezone('UTC', %(day)s::timestamp AT TIME ZONE %(zone)s)
                 AND st.created_at < timezone('UTC', (%(day)s::date + 1)::timestamp AT TIME ZONE %(zone)s)))
        """)
        params.update(day=plan_date, zone=business_timezone().key)
    where = " AND ".join(filters) or "TRUE"
    ticket_source = f"FROM simulation_tickets st WHERE {where}"

    with get_db() as conn, conn.cursor() as cur:
        if limit == 0:
            cur.execute(f"SELECT COUNT(*) {ticket_source}", params)
            return {"tickets": [], "total": cur.fetchone()[0]}

        cur.execute(
            f"""
            WITH filtered AS NOT MATERIALIZED (SELECT st.* {ticket_source}),
            page AS (
                SELECT id, strategy_pool, pass_type, suggested_stake, estimated_return,
                       expected_value, risk_level, ticket_status, created_at
                FROM filtered
                ORDER BY created_at DESC, id DESC
                LIMIT %(limit)s OFFSET %(offset)s
            ), item_counts AS (
                SELECT i.ticket_id, COUNT(*) AS item_count
                FROM simulation_ticket_items i JOIN page p ON p.id = i.ticket_id
                GROUP BY i.ticket_id
            )
            SELECT p.*, COALESCE(i.item_count, 0), totals.matched_count
            FROM (SELECT COUNT(*) AS matched_count FROM filtered) totals
            LEFT JOIN page p ON TRUE
            LEFT JOIN item_counts i ON i.ticket_id = p.id
            ORDER BY p.created_at DESC, p.id DESC
            """,
            params,
        )
        rows = cur.fetchall()

    return {
        "tickets": [
            {
                "id": r[0],
                "strategy_pool": r[1],
                "pass_type": r[2],
                "suggested_stake": float(r[3]) if r[3] else 0,
                "estimated_return": float(r[4]) if r[4] else None,
                "expected_value": float(r[5]) if r[5] else None,
                "risk_level": r[6],
                "status": r[7],
                "created_at": r[8].isoformat() if hasattr(r[8], "isoformat") else str(r[8]),
                "item_count": r[9],
            }
            for r in rows
            if r[0] is not None
        ],
        "total": rows[0][10],
    }


@router.get("/api/fixture-reports/evaluation")
def fixture_evaluation():
    from scripts.fixture_archive import ROOT, read

    metrics = ROOT / "evaluation.json"
    return read(metrics) if metrics.is_file() else None


@router.get("/api/fixture-reports/{kind}/{record_id}")
def fixture_report(
    kind: str, record_id: int, summary: bool = False, revision: str = "", report_only: bool = False
):
    """Read only generated public projections, never raw evidence."""
    from scripts.fixture_archive import ROOT, read

    if kind not in ("fixture", "official") or record_id <= 0:
        raise HTTPException(404, "未知比赛")
    path = ROOT / f"{kind}-{record_id}.json"
    token = ""
    if summary or report_only:
        try:
            stat = path.stat()
        except FileNotFoundError:
            return {"pages": []}
        # Projections are atomically replaced. A concurrent replacement invalidates
        # the old token on the next poll, even for same-sized reports.
        token = f"{kind}-{record_id}-{stat.st_ino}-{stat.st_mtime_ns}-{stat.st_ctime_ns}"
        if not summary:
            token = "report-" + token
        if revision == token:
            return {"unchanged": True, "revision": token, "pages": []}
    result = read(path) if path.is_file() else {"pages": []}
    if result["pages"] and result.get(kind + "_id") != record_id:
        raise HTTPException(409, "报告身份冲突")
    if summary:
        return {
            "revision": token,
            "mode": result.get("mode"),
            "pages": [
                {"label": page["label"], "markdown": page["markdown"]}
                for page in result["pages"][:1]
            ],
        }
    if report_only:
        return {**result, "revision": token}
    metrics = ROOT / "evaluation.json"
    if metrics.is_file():
        result["evaluation"] = read(metrics)
    return result
