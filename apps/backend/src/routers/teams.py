"""Teams and feature-snapshot endpoints (Stage 3)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from apps.backend.src.db import get_db
from apps.backend.src.services.english_form import english_form
from apps.backend.src.services.match_catalog import (
    MATCH_STATUS_NOTE_SQL,
    MATCH_STATUS_SQL,
    RESULT_STATUS_SQL,
    SALE_STATUS_SQL,
    match_state_params,
    read_match_catalog,
)
from apps.backend.src.services.prediction_source import SOURCE_SQL
from scripts.data_contracts import ResolutionStatus
from scripts.prediction_statistics import canonical_prediction_rows_ctes

router = APIRouter(tags=["teams"])

# team_aliases is unique on (source_name, alias_name).
_SPORTTERY_MATCH_TEAM_JOINS = """
    LEFT JOIN team_aliases ha ON ha.source_name = 'sporttery'
        AND ha.alias_name = NULLIF(BTRIM(m.home_team_name), '')
        AND m.sport_type = 'football'
        AND m.raw_json->>'source' IS DISTINCT FROM '500.com'
    LEFT JOIN team_aliases aa ON aa.source_name = 'sporttery'
        AND aa.alias_name = NULLIF(BTRIM(m.away_team_name), '')
        AND m.sport_type = 'football'
        AND m.raw_json->>'source' IS DISTINCT FROM '500.com'
"""


@router.get("/api/events/coverage")
def list_event_coverage():
    """Return source-aware data coverage for every competition season."""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT competition_season_id, competition_name, season_code,
                       total_teams, official_match_count, supplemental_match_count,
                       official_standings_snapshot_count,
                       supplemental_standings_snapshot_count,
                       latest_official_standings_at,
                       latest_supplemental_standings_at,
                       mapped_supplemental_match_count,
                       unmapped_supplemental_match_count
                FROM competition_data_coverage
                ORDER BY competition_name
                """
            )
            rows = cur.fetchall()
    return {
        "coverage": [
            {
                "competition_season_id": r[0],
                "competition_name": r[1],
                "season_code": r[2],
                "total_teams": r[3],
                "official_match_count": r[4],
                "supplemental_match_count": r[5],
                "official_standings_snapshot_count": r[6],
                "supplemental_standings_snapshot_count": r[7],
                "latest_official_standings_at": r[8].isoformat()
                if hasattr(r[8], "isoformat")
                else (str(r[8]) if r[8] else None),
                "latest_supplemental_standings_at": r[9].isoformat()
                if hasattr(r[9], "isoformat")
                else (str(r[9]) if r[9] else None),
                "mapped_supplemental_match_count": r[10],
                "unmapped_supplemental_match_count": r[11],
            }
            for r in rows
        ],
        "total": len(rows),
    }


@router.get("/api/teams")
def list_teams(count_only: bool = False):
    """List known teams with alias counts and profiles."""
    with get_db() as conn:
        with conn.cursor() as cur:
            if count_only:
                cur.execute("SELECT COUNT(*) FROM teams")
                return {"teams": [], "total": int(cur.fetchone()[0])}
            cur.execute(
                """
                SELECT
                    t.id, t.team_code, t.team_name_cn, t.team_name_en,
                    t.country, t.short_name,
                    (SELECT count(*) FROM team_aliases ta WHERE ta.team_id=t.id) AS alias_count,
                    (SELECT count(*) FROM team_season_profiles tsp WHERE tsp.team_id=t.id) AS profile_count
                FROM teams t
                ORDER BY t.team_name_cn
                """
            )
            rows = cur.fetchall()
    return {
        "teams": [
            {
                "id": r[0],
                "team_code": r[1],
                "team_name_cn": r[2],
                "team_name_en": r[3],
                "country": r[4],
                "short_name": r[5],
                "alias_count": r[6],
                "profile_count": r[7],
            }
            for r in rows
        ],
        "total": len(rows),
    }


# ── Today's matches ───────────────────────────────────────────────


@router.get("/api/matches/today")
def list_today_matches():
    """List matches on today's Asia/Shanghai business date."""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT m.id, m.league_name, m.home_team_name, m.away_team_name,
                       m.kickoff_time, {MATCH_STATUS_SQL},
                       COALESCE(m.raw_json->>'matchNumStr', m.official_match_code::text) AS match_num_str,
                       latest.data_completeness_score AS completeness,
                       (SELECT COUNT(*) FROM official_odds_snapshots os
                        WHERE os.match_id = m.id) AS odds_count,
                       {SALE_STATUS_SQL}, {RESULT_STATUS_SQL}, {MATCH_STATUS_NOTE_SQL},
                       latest.snapshot_time, latest.dimension_status
                FROM official_matches m
                LEFT JOIN official_results r ON r.match_id = m.id
                LEFT JOIN LATERAL (
                    SELECT fs.data_completeness_score, fs.snapshot_time,
                           fs.raw_feature_refs->'dimension_status' AS dimension_status
                    FROM match_feature_snapshots fs
                    WHERE fs.match_id = m.id
                    ORDER BY fs.snapshot_time DESC, fs.id DESC LIMIT 1
                ) latest ON TRUE
                WHERE m.kickoff_time::date = timezone('Asia/Shanghai', NOW())::date
                  AND m.sport_type = 'football'
                  AND m.raw_json->>'source' IS DISTINCT FROM '500.com'
                ORDER BY m.kickoff_time
                """,
                match_state_params(),
            )
            rows = cur.fetchall()
    return {
        "matches": [
            {
                "match_id": r[0],
                "league_name": r[1],
                "home_team_name": r[2],
                "away_team_name": r[3],
                "kickoff_time": r[4].isoformat() if hasattr(r[4], "isoformat") else str(r[4]),
                "match_status": r[5],
                "match_num_str": r[6],
                "completeness": float(r[7]) if r[7] is not None else None,
                "odds_count": r[8] or 0,
                "sale_status": r[9],
                "result_status": r[10],
                "status_note": r[11],
                "snapshot_time": r[12].isoformat() if r[12] else None,
                "dimension_status": r[13] if isinstance(r[13], dict) else None,
            }
            for r in rows
        ],
        "total": len(rows),
    }


@router.get("/api/matches/active")
def list_active_matches(
    limit: int = Query(500, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    scope: Literal["current", "history", "day"] = "current",
    date_from: date | None = None,
    date_to: date | None = None,
    q: str = Query("", max_length=200),
    league: str = Query("", max_length=128),
    status: str = Query("", max_length=32),
    sort: Literal["asc", "desc"] = "asc",
    selected_id: int | None = Query(None, ge=1),
    upcoming_only: bool = False,
    revision: str | None = None,
):
    """Read the current catalog or an explicitly dated historical archive.

    Current covers non-final fixtures with upcoming kickoffs or kickoffs in
    the last 48 hours. Sorting, filtering, selection and paging share one SQL
    snapshot.
    """
    if scope == "day" and (date_from is None or date_from != date_to):
        raise HTTPException(status_code=422, detail="全日比赛须指定同一业务日")
    if scope == "history" and (date_from is None or date_to is None or date_from > date_to):
        raise HTTPException(status_code=422, detail="历史查询须指定有效的业务日开始和结束日期")
    if scope == "current" and (date_from is not None or date_to is not None):
        raise HTTPException(status_code=422, detail="当前赛程不接受业务日范围")
    with get_db() as conn:
        return read_match_catalog(
            conn,
            scope=scope,
            date_from=date_from,
            date_to=date_to,
            q=q,
            league=league,
            status=status,
            sort=sort,
            limit=limit,
            offset=offset,
            selected_id=selected_id,
            upcoming_only=upcoming_only,
            revision=revision,
        )


@router.get("/api/features/snapshots")
def list_feature_snapshots(
    match_id: int | None = Query(None, ge=1),
    limit: int = Query(20, ge=1, le=100),
):
    """List bounded legacy snapshots and their latest observed-input batch."""
    with get_db() as conn:
        with conn.cursor() as cur:
            if match_id:
                cur.execute(
                    """
                    SELECT fs.id, fs.match_id, fs.snapshot_time, fs.feature_version,
                           fs.home_team_id, fs.away_team_id,
                           fs.data_completeness_score, fs.uncertainty_score,
                           fs.home_rest_days, fs.away_rest_days, fs.rest_days_diff,
                           m.home_team_name, m.away_team_name, m.league_name,
                           m.official_match_code, m.kickoff_time,
                           COALESCE(m.raw_json->>'matchNumStr', m.official_match_code::text) AS match_num_str,
                           fs.raw_feature_refs->'dimension_status' AS dimension_status
                    FROM match_feature_snapshots fs
                    JOIN official_matches m ON m.id = fs.match_id
                    WHERE fs.match_id = %s
                    ORDER BY fs.snapshot_time DESC, fs.id DESC LIMIT %s
                    """,
                    (match_id, limit),
                )
            else:
                cur.execute(
                    """
                    SELECT fs.id, fs.match_id, fs.snapshot_time, fs.feature_version,
                           fs.home_team_id, fs.away_team_id,
                           fs.data_completeness_score, fs.uncertainty_score,
                           fs.home_rest_days, fs.away_rest_days, fs.rest_days_diff,
                           m.home_team_name, m.away_team_name, m.league_name,
                           m.official_match_code, m.kickoff_time,
                           COALESCE(m.raw_json->>'matchNumStr', m.official_match_code::text) AS match_num_str,
                           fs.raw_feature_refs->'dimension_status' AS dimension_status
                    FROM match_feature_snapshots fs
                    JOIN official_matches m ON m.id = fs.match_id
                    ORDER BY fs.snapshot_time DESC, fs.id DESC LIMIT %s
                    """,
                    (limit,),
                )
            rows = cur.fetchall()
            match_ids = sorted({int(row[1]) for row in rows})
            observed_batch_rows = []
            if match_ids:
                cur.execute(
                    """
                    WITH latest AS (
                        SELECT DISTINCT ON (fb.match_id)
                               fb.id, fb.match_id, fb.cutoff_id, fb.cutoff_as_of,
                               fb.builder_version, fb.feature_schema_version,
                               fb.required_fields, fb.features, fb.status
                        FROM feature_batches fb
                        WHERE fb.match_id = ANY(%s)
                        ORDER BY fb.match_id, fb.cutoff_as_of DESC, fb.id DESC
                    )
                    SELECT latest.id, latest.match_id, latest.cutoff_id::text,
                           latest.cutoff_as_of, latest.builder_version,
                           latest.feature_schema_version, latest.status,
                           jsonb_array_length(latest.required_fields),
                           COALESCE(field_counts.feature_count, 0),
                           COALESCE(field_counts.value_fields_count, 0),
                           COALESCE(field_counts.unknown_fields_count, 0)
                    FROM latest
                    LEFT JOIN LATERAL (
                        SELECT COUNT(*) AS feature_count,
                               COUNT(*) FILTER (
                                   WHERE item.value->>'fact_status' = 'value'
                               ) AS value_fields_count,
                               COUNT(*) FILTER (
                                   WHERE item.value->>'fact_status' = 'unknown'
                               ) AS unknown_fields_count
                        FROM json_each(latest.features) AS item(key, value)
                    ) AS field_counts ON TRUE
                    ORDER BY latest.cutoff_as_of DESC, latest.id DESC
                    """,
                    (match_ids,),
                )
                observed_batch_rows = cur.fetchall()
    return {
        "snapshots": [
            {
                "id": r[0],
                "match_id": r[1],
                "snapshot_time": r[2].isoformat() if hasattr(r[2], "isoformat") else str(r[2]),
                "feature_version": r[3],
                "home_team_id": r[4],
                "away_team_id": r[5],
                "data_completeness_score": float(r[6]) if r[6] is not None else None,
                "uncertainty_score": float(r[7]) if r[7] is not None else None,
                "home_rest_days": r[8],
                "away_rest_days": r[9],
                "rest_days_diff": r[10],
                "home_team_name": r[11],
                "away_team_name": r[12],
                "league_name": r[13],
                "official_match_code": r[14],
                "kickoff_time": r[15].isoformat()
                if hasattr(r[15], "isoformat")
                else str(r[15])
                if r[15]
                else None,
                "match_num_str": r[16],
                "dimension_status": r[17] if isinstance(r[17], dict) else None,
            }
            for r in rows
        ],
        "observed_batches": [
            {
                "id": r[0],
                "match_id": r[1],
                "cutoff_id": r[2],
                "cutoff_as_of": r[3].isoformat() if hasattr(r[3], "isoformat") else str(r[3]),
                "builder_version": r[4],
                "feature_schema_version": r[5],
                "status": r[6],
                "required_fields_count": r[7],
                "feature_fields_count": r[8],
                "value_fields_count": r[9],
                "unknown_fields_count": r[10],
            }
            for r in observed_batch_rows
        ],
        "total": len(rows),
    }


# ── Events (tournament/league center) ─────────────────────────────


@router.get("/api/events")
def list_events():
    """List leagues represented by canonical Sporttery betting matches."""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT league_name, COUNT(*) AS match_count,
                       MIN(kickoff_time) AS first_match,
                       MAX(kickoff_time) AS last_match
                FROM event_match_catalog
                WHERE source = 'official'
                  AND source_match_code IS NOT NULL
                GROUP BY league_name
                ORDER BY MAX(kickoff_time) DESC
            """)
            rows = cur.fetchall()
    return {
        "events": [
            {
                "league_name": r[0],
                "match_count": r[1],
                "first_match": r[2].isoformat() if hasattr(r[2], "isoformat") else str(r[2]),
                "last_match": r[3].isoformat() if hasattr(r[3], "isoformat") else str(r[3]),
            }
            for r in rows
        ],
        "total": len(rows),
    }


@router.get("/api/events/catalog")
def list_event_catalog(
    source: str = Query("official", pattern="^official$"),
    league_name: str | None = Query(None),
    start_date: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end_date: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    limit: int = Query(500, ge=1, le=5000),
    offset: int = Query(0, ge=0),
):
    """Browse canonical Sporttery matches with ticket-visible match codes."""
    conditions = ["source = %(source)s", "source_match_code IS NOT NULL"]
    filters: dict[str, Any] = {"source": source}
    if league_name:
        conditions.append("league_name = %(league)s")
        filters["league"] = league_name
    if start_date:
        conditions.append("kickoff_time::date >= %(start_date)s")
        filters["start_date"] = start_date
    if end_date:
        conditions.append("kickoff_time::date <= %(end_date)s")
        filters["end_date"] = end_date
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT COUNT(*) FROM event_match_catalog {where}",
                filters,
            )
            total = cur.fetchone()[0]
            cur.execute(
                f"""
                SELECT page.source, page.source_row_id, page.source_match_code,
                       page.competition_season_id,
                       CASE WHEN ha.team_id IS DISTINCT FROM aa.team_id THEN ha.team_id END,
                       CASE WHEN ha.team_id IS DISTINCT FROM aa.team_id THEN aa.team_id END,
                       m.league_name, m.home_team_name, m.away_team_name, m.kickoff_time,
                       {MATCH_STATUS_SQL}, r.full_home_goals, r.full_away_goals,
                       {SALE_STATUS_SQL}, {RESULT_STATUS_SQL}, {MATCH_STATUS_NOTE_SQL}
                FROM (
                    SELECT source, source_row_id, source_match_code, competition_season_id
                    FROM event_match_catalog
                    {where}
                    ORDER BY kickoff_time DESC, source_row_id DESC
                    LIMIT %(limit)s OFFSET %(offset)s
                ) page
                JOIN official_matches m ON m.id = page.source_row_id
                LEFT JOIN official_results r ON r.match_id = m.id
                {_SPORTTERY_MATCH_TEAM_JOINS}
                ORDER BY m.kickoff_time DESC, m.id DESC
                """,
                {**match_state_params(), **filters, "limit": limit, "offset": offset},
            )
            rows = cur.fetchall()
    return {
        "source": source,
        "matches": [
            {
                "source": r[0],
                "source_row_id": r[1],
                "source_match_code": r[2],
                "competition_season_id": r[3],
                "home_team_id": r[4],
                "away_team_id": r[5],
                "league_name": r[6],
                "home_team_name": r[7],
                "away_team_name": r[8],
                "kickoff_time": r[9].isoformat() if hasattr(r[9], "isoformat") else str(r[9]),
                "match_status": r[10],
                "ft_home_goals": r[11],
                "ft_away_goals": r[12],
                "sale_status": r[13],
                "result_status": r[14],
                "status_note": r[15],
            }
            for r in rows
        ],
        "total": total,
    }


@router.get("/api/events/{league_name}")
def list_event_matches(league_name: str):
    """List all matches for a specific league (仅体彩官网数据)."""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT m.id, m.home_team_name, m.away_team_name, m.kickoff_time,
                       m.match_status,
                       COALESCE(m.raw_json->>'matchNumStr', m.official_match_code::text) AS match_num_str,
                       COALESCE(r.full_home_goals, (m.raw_json->>'hscore')::int) AS full_home_goals,
                       COALESCE(r.full_away_goals, (m.raw_json->>'gscore')::int) AS full_away_goals
                FROM official_matches m
                LEFT JOIN official_results r ON r.match_id = m.id
                WHERE m.league_name = %s
                  AND m.raw_json->>'source' IS DISTINCT FROM '500.com'
                ORDER BY m.kickoff_time DESC
            """,
                (league_name,),
            )
            rows = cur.fetchall()
    return {
        "league_name": league_name,
        "matches": [
            {
                "match_id": r[0],
                "home_team_name": r[1],
                "away_team_name": r[2],
                "kickoff_time": r[3].isoformat() if hasattr(r[3], "isoformat") else str(r[3]),
                "match_status": r[4],
                "match_num_str": r[5],
                "ft_home_goals": r[6] if len(r) > 6 else None,
                "ft_away_goals": r[7] if len(r) > 7 else None,
            }
            for r in rows
        ],
        "total": len(rows),
    }


# ── Match detail ──────────────────────────────────────────────

_MATCH_DETAIL_HISTORY_SQL = f"""
    FROM official_matches m
    JOIN official_results r ON r.match_id = m.id
    WHERE m.sport_type = 'football'
      AND m.raw_json->>'source' IS DISTINCT FROM '500.com'
      AND m.kickoff_time < %(before)s
      AND LOWER({RESULT_STATUS_SQL}) IN %(confirmed_results)s
      AND r.full_home_goals >= 0 AND r.full_away_goals >= 0
"""


@router.get("/api/matches/{match_id}/detail")
def get_match_detail(
    match_id: int,
    section: Literal["all", "core", "overview", "room", "data", "injuries", "roster"] = "all",
):
    """Keep the full default; section reads omit unrelated queries and unloaded fields."""
    state_params = match_state_params()
    with get_db() as conn:
        with conn.cursor() as cur:
            # 1. Basic match info + scores + team IDs
            cur.execute(
                f"""
                SELECT
                    m.id, m.league_name, m.home_team_name, m.away_team_name,
                    m.kickoff_time, {MATCH_STATUS_SQL}, {SALE_STATUS_SQL},
                    r.half_home_goals, r.half_away_goals,
                    r.full_home_goals, r.full_away_goals,
                    r.spf_result, {RESULT_STATUS_SQL},
                    ht.id AS home_team_id, ht.team_name_cn AS home_name_cn,
                    ht.team_name_en AS home_name_en, ht.short_name AS home_short,
                    ht.country AS home_country,
                    at.id AS away_team_id, at.team_name_cn AS away_name_cn,
                    at.team_name_en AS away_name_en, at.short_name AS away_short,
                    at.country AS away_country,
                    {MATCH_STATUS_NOTE_SQL} AS status_note
                FROM official_matches m
                LEFT JOIN official_results r ON r.match_id = m.id
                {_SPORTTERY_MATCH_TEAM_JOINS}
                LEFT JOIN teams ht ON ht.id = ha.team_id
                LEFT JOIN teams at ON at.id = aa.team_id
                WHERE m.id = %(match_id)s
            """,
                {**state_params, "match_id": match_id},
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Match not found")

            match_data = {
                "id": row[0],
                "league_name": row[1],
                "home_team_name": row[2],
                "away_team_name": row[3],
                "kickoff_time": row[4].isoformat() if hasattr(row[4], "isoformat") else str(row[4]),
                "match_status": row[5],
                "sale_status": row[6],
                "result_status": row[12],
                "status_note": row[23],
            }
            scores = None
            if any(row[i] is not None for i in (7, 8, 9, 10)):
                scores = {
                    "ht_home": row[7],
                    "ht_away": row[8],
                    "ft_home": row[9],
                    "ft_away": row[10],
                    "spf_result": row[11],
                    "result_status": row[12],
                }
            identity_conflict = row[13] is not None and row[13] == row[18]
            teams_data: dict[str, dict[str, Any]] = {}
            for side, display_name, team_attrs in (
                ("home", row[2], row[13:18]),
                ("away", row[3], row[18:23]),
            ):
                # An alias collision between the two sides cannot identify either side.
                if identity_conflict:
                    identity_status = ResolutionStatus.AMBIGUOUS
                    team_attrs = (None,) * 5
                else:
                    identity_status = (
                        ResolutionStatus.RESOLVED if team_attrs[0] else ResolutionStatus.UNRESOLVED
                    )
                team_id, name_cn, name_en, short_name, country = team_attrs
                teams_data[side] = {
                    "id": team_id,
                    "name_cn": name_cn or display_name,
                    "name_en": name_en,
                    "short_name": short_name,
                    "country": country,
                    "logo_url": "",
                    "identity_status": identity_status,
                }
            home_team_id = teams_data["home"]["id"]
            away_team_id = teams_data["away"]["id"]

            result: dict[str, Any] = {
                "match": match_data,
                "scores": scores,
                "teams": teams_data,
            }

            if section in ("all", "core"):
                # 2. Latest feature snapshot
                cur.execute(
                    """
                    SELECT data_completeness_score, uncertainty_score,
                           home_rest_days, away_rest_days, rest_days_diff,
                           home_lineup_strength_score, away_lineup_strength_score,
                           lineup_strength_diff, home_absence_impact_score,
                           away_absence_impact_score, absence_impact_diff,
                           home_motivation_score, away_motivation_score,
                           motivation_diff, temperature_2m, precipitation,
                           wind_speed_10m, weather_impact_score,
                           away_travel_distance_km, away_travel_fatigue_score,
                           stadium_id
                    FROM match_feature_snapshots
                    WHERE match_id = %s
                      AND snapshot_time < %s
                    ORDER BY snapshot_time DESC LIMIT 1
                """,
                    (match_id, row[4]),
                )
                fs = cur.fetchone()
                feature_snapshot = None
                if fs:
                    feature_snapshot = {
                        "completeness_score": float(fs[0]) if fs[0] is not None else None,
                        "uncertainty_score": float(fs[1]) if fs[1] is not None else None,
                        "home_rest_days": fs[2],
                        "away_rest_days": fs[3],
                        "rest_days_diff": fs[4],
                        "home_lineup_strength": float(fs[5]) if fs[5] is not None else None,
                        "away_lineup_strength": float(fs[6]) if fs[6] is not None else None,
                        "lineup_strength_diff": float(fs[7]) if fs[7] is not None else None,
                        "home_absence_impact": float(fs[8]) if fs[8] is not None else None,
                        "away_absence_impact": float(fs[9]) if fs[9] is not None else None,
                        "absence_impact_diff": float(fs[10]) if fs[10] is not None else None,
                        "home_motivation": float(fs[11]) if fs[11] is not None else None,
                        "away_motivation": float(fs[12]) if fs[12] is not None else None,
                        "motivation_diff": float(fs[13]) if fs[13] is not None else None,
                        "temperature": float(fs[14]) if fs[14] is not None else None,
                        "precipitation": float(fs[15]) if fs[15] is not None else None,
                        "wind_speed": float(fs[16]) if fs[16] is not None else None,
                        "weather_impact": float(fs[17]) if fs[17] is not None else None,
                        "travel_distance_km": float(fs[18]) if fs[18] is not None else None,
                        "travel_fatigue": float(fs[19]) if fs[19] is not None else None,
                        "stadium_id": fs[20],
                    }
                result["feature_snapshot"] = feature_snapshot

            if section in ("all", "core"):
                # 3. Latest pre-match option set per model and play type.
                cur.execute(
                    f"""
                    WITH RECURSIVE detail_match_scope AS (
                        SELECT %(match_id)s::bigint AS match_id
                    ), {canonical_prediction_rows_ctes(match_scope="detail_match_scope")}
                    SELECT DISTINCT ON (mv.model_name, mp.play_type, mp.option_code)
                        mv.model_name, mp.play_type, mp.option_code,
                        mp.model_probability, mp.market_probability, mp.fair_odds, mp.ev,
                        mp.confidence_score, mp.predict_time, {SOURCE_SQL}
                    FROM canonical_prediction_rows mp
                    JOIN model_versions mv ON mv.id = mp.model_version_id
                    WHERE mp.match_id = %(match_id)s
                      AND mp.predict_time < %(kickoff)s
                      AND mp.validation_status = 'valid'
                    ORDER BY mv.model_name, mp.play_type, mp.option_code,
                             mp.predict_time DESC, mp.id DESC
                """,
                    {"match_id": match_id, "kickoff": row[4]},
                )
                pred_rows = cur.fetchall()
                predictions = None
                best_model = None
                best_ev = -999.0
                best_option = None
                if pred_rows:
                    models = []
                    for pr in pred_rows:
                        models.append(
                            {
                                "model_name": pr[0],
                                "source_category": pr[9] if len(pr) > 9 else "unknown",
                                "play_type": pr[1],
                                "option_code": pr[2],
                                "model_probability": float(pr[3]) if pr[3] is not None else None,
                                "market_probability": float(pr[4]) if pr[4] is not None else None,
                                "fair_odds": float(pr[5]) if pr[5] is not None else None,
                                "ev": float(pr[6]) if pr[6] is not None else None,
                                "confidence": float(pr[7]) if pr[7] is not None else None,
                                "predict_time": pr[8].isoformat()
                                if hasattr(pr[8], "isoformat")
                                else str(pr[8]),
                            }
                        )
                        if pr[6] is not None and float(pr[6]) > best_ev:
                            best_ev = float(pr[6])
                            best_model = pr[0]
                            best_option = pr[2]
                    predictions = {
                        "models": models,
                        "best_ev_model": best_model,
                        "best_ev_option": best_option,
                    }
                result["predictions"] = predictions

            if section in ("all", "data", "roster"):
                # 4. Lineups
                lineups: dict[str, dict[str, Any] | None] = {"home": None, "away": None}
                for side, tid in [("home", home_team_id), ("away", away_team_id)]:
                    if not tid:
                        continue
                    cur.execute(
                        """
                        SELECT mls.id, mls.formation, mls.lineup_strength_score,
                               mls.starting_11_market_value, mls.starting_11_key_player_count,
                               mls.lineup_type, mls.source_name, mls.snapshot_time,
                               mls.created_at, mls.match_id, mls.team_id
                        FROM match_lineup_snapshots mls
                        WHERE mls.match_id = %s AND mls.team_id = %s
                        ORDER BY mls.snapshot_time DESC, mls.id DESC LIMIT 1
                    """,
                        (match_id, tid),
                    )
                    ls = cur.fetchone()
                    if not ls:
                        continue
                    cur.execute(
                        """
                        SELECT mlp.player_id, mlp.is_starting, mlp.is_substitute,
                               mlp.position, mlp.tactical_role,
                               p.player_name_cn, p.player_name_en, p.primary_position
                        FROM match_lineup_players mlp
                        LEFT JOIN players p ON p.id = mlp.player_id
                        WHERE mlp.lineup_snapshot_id = %s
                        ORDER BY mlp.is_starting DESC, mlp.id
                    """,
                        (ls[0],),
                    )
                    players = [
                        {
                            "player_id": pl[0],
                            "is_starting": pl[1],
                            "is_substitute": pl[2],
                            "position": pl[3],
                            "tactical_role": pl[4],
                            "name_cn": pl[5],
                            "name_en": pl[6],
                            "primary_position": pl[7],
                        }
                        for pl in cur.fetchall()
                    ]
                    lineups[side] = {
                        "formation": ls[1],
                        "strength_score": float(ls[2]) if ls[2] is not None else None,
                        "starting_11_value": float(ls[3]) if ls[3] is not None else None,
                        "key_player_count": ls[4],
                        "lineup_type": ls[5],
                        "players": players,
                        "snapshot_id": ls[0],
                        "source": ls[6],
                        "snapshot_time": ls[7].isoformat() if ls[7] is not None else None,
                        "collected_at": ls[8].isoformat() if ls[8] is not None else None,
                        "match_id": ls[9],
                        "team_id": ls[10],
                    }
                result["lineups"] = lineups

            if section in ("all", "overview", "room", "data"):
                history_cutoff = min(row[4], state_params["now"])

            if section in ("all", "overview", "room"):
                # 5. Head-to-head before kickoff, oriented to this match's teams.
                h2h_rows = []
                h2h_wins = {"home": 0, "draws": 0, "away": 0}
                history_params = {
                    "before": history_cutoff,
                    "confirmed_results": state_params["confirmed_results"],
                }
                room_analysis: dict[str, Any] = {}
                league_history = None
                if home_team_id and away_team_id and row[1] in ("英格兰超级联赛", "英格兰冠军联赛"):
                    league_history = english_form(
                        cur,
                        match_id,
                        home_team_id,
                        away_team_id,
                        history_cutoff,
                        room_analysis=room_analysis if section == "room" else None,
                    )
                if league_history is not None:
                    h2h_rows = league_history[0]
                elif home_team_id and away_team_id:
                    cur.execute(
                        f"""
                        WITH home_names AS (
                            SELECT alias_name FROM team_aliases
                            WHERE source_name = 'sporttery' AND team_id = %(home_id)s
                        ), away_names AS (
                            SELECT alias_name FROM team_aliases
                            WHERE source_name = 'sporttery' AND team_id = %(away_id)s
                        )
                        SELECT m.kickoff_time, m.home_team_name, m.away_team_name,
                               r.full_home_goals, r.full_away_goals, m.league_name,
                               m.home_team_name IN (SELECT alias_name FROM home_names)
                        {_MATCH_DETAIL_HISTORY_SQL}
                          AND (
                            (m.home_team_name IN (SELECT alias_name FROM home_names)
                             AND m.away_team_name IN (SELECT alias_name FROM away_names))
                            OR
                            (m.home_team_name IN (SELECT alias_name FROM away_names)
                             AND m.away_team_name IN (SELECT alias_name FROM home_names))
                          )
                        ORDER BY m.kickoff_time DESC, m.id DESC
                    """,
                        {**history_params, "home_id": home_team_id, "away_id": away_team_id},
                    )
                    h2h_rows = cur.fetchall()
                if h2h_rows:
                    for _, _, _, home_goals, away_goals, _, current_home_was_home in h2h_rows:
                        if home_goals == away_goals:
                            h2h_wins["draws"] += 1
                        elif (home_goals > away_goals) == current_home_was_home:
                            h2h_wins["home"] += 1
                        else:
                            h2h_wins["away"] += 1

                h2h = {
                    "total_matches": len(h2h_rows),
                    "home_wins": h2h_wins["home"],
                    "draws": h2h_wins["draws"],
                    "away_wins": h2h_wins["away"],
                    "recent_matches": [
                        {
                            "date": h[0].isoformat(),
                            "home": h[1],
                            "away": h[2],
                            "home_goals": h[3],
                            "away_goals": h[4],
                            "league": h[5],
                        }
                        for h in h2h_rows[:10]
                    ],
                }

                if league_history is not None:
                    from scripts.english_analysis import overview

                    h2h["scope"] = "english_leagues"
                    h2h["analysis"] = room_analysis or overview(
                        cur, match_id, history_cutoff, form_only=section == "room"
                    )

                # 6. Recent form (last 5 matches per team)
                form: dict[str, list[dict[str, Any]]] = {"home": [], "away": []}
                for side_name, team_id in (("home", home_team_id), ("away", away_team_id)):
                    if team_id is None:
                        continue
                    if league_history is not None:
                        recent = league_history[1][team_id]
                    else:
                        cur.execute(
                            f"""
                            WITH team_names AS (
                                SELECT alias_name FROM team_aliases
                                WHERE source_name = 'sporttery' AND team_id = %(team_id)s
                            )
                            SELECT m.kickoff_time, m.home_team_name, m.away_team_name,
                                   r.full_home_goals, r.full_away_goals, m.league_name,
                                   m.home_team_name IN (SELECT alias_name FROM team_names)
                            {_MATCH_DETAIL_HISTORY_SQL}
                              AND (
                                (m.home_team_name IN (SELECT alias_name FROM team_names)
                                 AND m.away_team_name NOT IN (SELECT alias_name FROM team_names))
                                OR
                                (m.away_team_name IN (SELECT alias_name FROM team_names)
                                 AND m.home_team_name NOT IN (SELECT alias_name FROM team_names))
                              )
                            ORDER BY m.kickoff_time DESC, m.id DESC LIMIT 5
                        """,
                            {**history_params, "team_id": team_id},
                        )
                        recent = cur.fetchall()
                    for (
                        kickoff,
                        home_name,
                        away_name,
                        home_goals,
                        away_goals,
                        league,
                        is_home,
                    ) in recent:
                        goals_for = home_goals if is_home else away_goals
                        goals_against = away_goals if is_home else home_goals
                        if goals_for > goals_against:
                            f_status = "W"
                        elif goals_for == goals_against:
                            f_status = "D"
                        else:
                            f_status = "L"
                        form[side_name].append(
                            {
                                "date": kickoff.isoformat(),
                                "opponent": away_name if is_home else home_name,
                                "is_home": is_home,
                                "goals_for": goals_for,
                                "goals_against": goals_against,
                                "status": f_status,
                                "league": league,
                            }
                        )
                result.update(h2h=h2h, form=form)

            if section in ("all", "data"):
                # 7. Standings for a unique competition season covering this fixture.
                standings = []
                if home_team_id:
                    cur.execute(
                        """
                        SELECT DISTINCT ON (sss.team_id)
                               sss.rank, COALESCE(t.team_name_cn, t.team_name_en),
                               sss.played, sss.won, sss.drawn, sss.lost,
                               sss.goals_for, sss.goals_against, sss.goal_difference,
                               sss.points, sss.round_no
                        FROM season_standings_snapshots sss
                        JOIN teams t ON t.id = sss.team_id
                        WHERE sss.competition_season_id = (
                            SELECT MIN(sss2.competition_season_id)
                            FROM season_standings_snapshots sss2
                            JOIN competition_seasons cs ON cs.id = sss2.competition_season_id
                            JOIN competitions c ON c.id = cs.competition_id
                            JOIN seasons s ON s.id = cs.season_id
                            WHERE sss2.team_id = %(team_id)s
                              AND c.competition_name_cn = %(league)s
                              AND %(kickoff)s::date BETWEEN s.start_date AND s.end_date
                              AND sss2.snapshot_time < %(before)s
                            HAVING COUNT(DISTINCT sss2.competition_season_id) = 1
                        )
                          AND sss.snapshot_time < %(before)s
                        ORDER BY sss.team_id, sss.snapshot_time DESC, sss.id DESC
                    """,
                        {
                            "team_id": home_team_id,
                            "league": row[1],
                            "kickoff": row[4],
                            "before": history_cutoff,
                        },
                    )
                    for st in cur.fetchall():
                        standings.append(
                            {
                                "rank": st[0],
                                "team_name": st[1],
                                "played": st[2],
                                "won": st[3],
                                "drawn": st[4],
                                "lost": st[5],
                                "goals_for": st[6],
                                "goals_against": st[7],
                                "goal_diff": st[8],
                                "points": st[9],
                                "round": st[10],
                            }
                        )
                    # Sort by rank
                    standings.sort(key=lambda s: s["rank"] or 999)
                result["standings"] = standings

            if section in ("all", "injuries", "roster"):
                # 8. Injuries
                injuries = []
                for tid in filter(None, [home_team_id, away_team_id]):
                    cur.execute(
                        """
                        SELECT latest.team_id, latest.availability_status,
                               latest.injury_type, latest.injury_body_part,
                               latest.expected_return_date, latest.absence_impact_score,
                               p.player_name_cn, p.player_name_en, p.primary_position,
                               latest.player_id, latest.id, latest.source_name,
                               latest.snapshot_time, latest.created_at
                        FROM (
                            SELECT DISTINCT ON (player_id) id, player_id, team_id,
                                   availability_status, injury_type, injury_body_part,
                                   expected_return_date, absence_impact_score, source_name,
                                   snapshot_time, created_at
                            FROM player_availability_snapshots
                            WHERE team_id = %s
                            ORDER BY player_id, snapshot_time DESC, id DESC
                        ) latest
                        LEFT JOIN players p ON p.id = latest.player_id
                        WHERE latest.availability_status IN ('injured', 'suspended', 'doubtful')
                        ORDER BY latest.absence_impact_score DESC NULLS LAST,
                                 latest.snapshot_time DESC, latest.id DESC
                        LIMIT 20
                    """,
                        (tid,),
                    )
                    for ij in cur.fetchall():
                        injuries.append(
                            {
                                "team_id": ij[0],
                                "status": ij[1],
                                "injury_type": ij[2],
                                "body_part": ij[3],
                                "expected_return": str(ij[4]) if ij[4] else None,
                                "impact_score": float(ij[5]) if ij[5] is not None else None,
                                "player_name_cn": ij[6],
                                "player_name_en": ij[7],
                                "position": ij[8],
                                "player_id": ij[9],
                                "snapshot_id": ij[10],
                                "source": ij[11],
                                "snapshot_time": ij[12].isoformat() if ij[12] is not None else None,
                                "collected_at": ij[13].isoformat() if ij[13] is not None else None,
                            }
                        )
                result.update(
                    injuries=injuries,
                    availability_scope="latest_per_player_team",
                    availability_limit_per_team=20,
                )

    return result


@router.get("/api/events/all/matches")
def list_all_event_matches():
    """List all matches across all leagues (仅体彩官网数据)."""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT m.id, m.home_team_name, m.away_team_name, m.kickoff_time,
                       m.match_status, m.league_name,
                       COALESCE(m.raw_json->>'matchNumStr', m.official_match_code::text) AS match_num_str,
                       COALESCE(r.full_home_goals, (m.raw_json->>'hscore')::int) AS full_home_goals,
                       COALESCE(r.full_away_goals, (m.raw_json->>'gscore')::int) AS full_away_goals
                FROM official_matches m
                LEFT JOIN official_results r ON r.match_id = m.id
                WHERE m.raw_json->>'source' IS DISTINCT FROM '500.com'
                ORDER BY m.kickoff_time DESC
            """)
            rows = cur.fetchall()
    return {
        "matches": [
            {
                "match_id": r[0],
                "home_team_name": r[1],
                "away_team_name": r[2],
                "kickoff_time": r[3].isoformat() if hasattr(r[3], "isoformat") else str(r[3]),
                "match_status": r[4],
                "league_name": r[5],
                "match_num_str": r[6],
                "ft_home_goals": r[7] if len(r) > 7 else None,
                "ft_away_goals": r[8] if len(r) > 8 else None,
            }
            for r in rows
        ],
        "total": len(rows),
    }


@router.get("/api/war-room")
def war_room_catalog(
    day: date | None = None,
    official: int | None = Query(None, gt=0),
    fixture: int | None = Query(None, gt=0),
):
    if official and fixture:
        raise HTTPException(422, "请选择一种比赛编号")
    from apps.backend.src.services.war_room import ZONE, catalog

    with get_db() as conn, conn.cursor() as cur:
        return catalog(cur, day or datetime.now(ZONE).date(), official, fixture)


@router.get("/api/war-room/{fixture_id}")
def war_room_board(fixture_id: int):
    from apps.backend.src.services.war_room import board

    with get_db() as conn, conn.cursor() as cur:
        return board(cur, fixture_id)


@router.get("/api/war-room/assets/player/{player_id}")
def war_room_player_asset(player_id: int):
    from apps.backend.src.services.war_room_assets import player_asset_path

    path = player_asset_path(player_id)
    if path is None:
        raise HTTPException(404, "本地头像未收录")
    return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})
