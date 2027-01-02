"""Build snapshots from official prices, team history and player evidence."""

from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from apps.backend.src.db import get_db
from scripts.agents.task_queue import finish_tracked_job, start_tracked_job
from scripts.feature_quality import (
    FEATURE_DIMENSIONS as _DIMENSIONS,
)
from scripts.feature_quality import (
    compute_full_completeness,
)
from scripts.feature_quality import (
    snapshot_job_result as _snapshot_job_result,
)
from scripts.feature_schema import (
    CURRENT_SNAPSHOT_VERSION,
    FEATURE_SCHEMA_VERSION,
)
from scripts.feature_storage import (
    get_injury_observation_for_match,
    get_lineup_for_match,
    store_match_feature_snapshot,
    store_team_season_profile,
)
from scripts.features.build_basic_features import (
    compute_rest_days,
    compute_team_form,
)
from scripts.features.populate_teams_leagues import populate_all
from scripts.prematch_schedule import current_official_quote
from scripts.team_registry import OFFICIAL_TEAM_JOINS, resolve_team_alias


def _player_facts(
    conn: Any, match_id: int, home_id: int | None, away_id: int | None
) -> tuple[dict[str, Any], float, float]:
    """Keep reported facts separate from inferred player quality."""
    facts: dict[str, Any] = {}
    lineups = reports = 0
    for side, team_id in (("home", home_id), ("away", away_id)):
        if team_id is None:
            continue
        try:
            lineup = get_lineup_for_match(conn, match_id, team_id)
            if lineup and lineup.get("lineup_type") in ("confirmed", "predicted"):
                facts[f"{side}_lineup_confirmed"] = lineup["lineup_type"] == "confirmed"
                lineups += 1
        except Exception as exc:
            conn.rollback()
            print(f"[snapshot] lineup error match {match_id} team {team_id}: {exc}")
        try:
            report = get_injury_observation_for_match(conn, match_id, team_id)
            if report is not None:
                counts = [
                    report.get(f"{kind}_players_count")
                    for kind in ("injured", "suspended", "doubtful")
                ]
                if all(type(n) is int and n >= 0 for n in counts):
                    reports += 1
        except Exception as exc:
            conn.rollback()
            print(f"[snapshot] injury error match {match_id} team {team_id}: {exc}")
    return facts, lineups / 2, reports / 2


def _business_now_naive() -> datetime:
    """Return local business time for tables that store local-naive match times."""
    timezone_name = os.getenv("FQP_TIMEZONE", "Asia/Shanghai")
    return datetime.now(ZoneInfo(timezone_name)).replace(tzinfo=None)


def _resolve_team_id(conn: Any, official_name: str) -> int | None:
    """Use the common source-alias contract; ambiguous identities stay missing."""
    return resolve_team_alias(conn, official_name, source_name="sporttery").resolved_id


def _resolve_competition_season_id(
    conn: Any, league_name: str, kickoff_time: datetime
) -> int | None:
    """Resolve the current canonical competition season for an official match."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT CASE WHEN count(*) = 1 THEN min(cs.id) END
            FROM competition_seasons cs
            JOIN competitions c ON c.id = cs.competition_id
            JOIN seasons s ON s.id = cs.season_id
            WHERE c.competition_name_cn = %(league_name)s
              AND %(kickoff_date)s::date BETWEEN s.start_date AND s.end_date
            """,
            {"league_name": league_name, "kickoff_date": kickoff_time.date()},
        )
        row = cur.fetchone()
    return row[0] if row else None


def can_build_team_dependent_features(home_id: int | None, away_id: int | None) -> bool:
    """Return whether enrichment builders may safely use team foreign keys."""
    return home_id is not None and away_id is not None and home_id != away_id


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------


def build_observed_feature_batch(conn: Any, *, match_id: int, cutoff: Any, context: dict) -> int:
    """Explicit observation pilot; does not change the default scheduled builder."""
    from scripts.observed_feature_pipeline import build_observed_feature_batch as build

    return build(conn, match_id=match_id, cutoff=cutoff, context=context)


def _unambiguous_team(side: str, alias: str) -> str:
    """An existing name alias cannot settle conflicting canonical names."""
    return f"""CASE WHEN {alias}.source_name='sporttery_id' AND NOT EXISTS (
        SELECT 1 FROM teams t WHERE t.id={alias}.team_id
        AND btrim(t.team_name_cn)=btrim(m.{side}_team_name)
    ) THEN NULL WHEN {alias}.source_name='sporttery' AND EXISTS (
        SELECT 1 FROM teams other WHERE btrim(other.team_name_cn)=btrim(m.{side}_team_name)
        AND other.id <> {alias}.team_id
    ) THEN NULL ELSE {alias}.team_id END"""


def _run_impl(match_id: int | None = None, dry_run: bool = False) -> dict[str, Any]:
    """Build full feature snapshots for matches.

    Args:
        match_id: If provided, build for a specific match. Otherwise all active.
        dry_run: If True, compute but don't store.

    Returns:
        Summary dict with counts.
    """
    if dry_run:
        return {"status": "dry_run", "message": "feature snapshot build (dry run)"}

    registry = populate_all(upcoming=match_id is None, match_id=match_id)
    business_now = _business_now_naive()
    snap_time = business_now.isoformat(timespec="seconds")
    feature_version = CURRENT_SNAPSHOT_VERSION

    with get_db() as conn:
        # ---------------------------------------------------------------
        # 1. Get matches to process
        # ---------------------------------------------------------------
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT m.id, home_team_name, away_team_name, league_name, kickoff_time,
                       {_unambiguous_team("home", "t1")}, {_unambiguous_team("away", "t2")},
                       m.raw_json->>'homeTeamId', m.raw_json->>'awayTeamId'
                FROM official_matches m
                {OFFICIAL_TEAM_JOINS}
                WHERE kickoff_time > %(now)s AND (
                    m.id = %(match)s OR
                    (%(match)s IS NULL AND sale_status = 'selling' AND EXISTS (
                        SELECT 1 FROM official_odds_snapshots o WHERE o.match_id = m.id
                    ))
                )
                ORDER BY kickoff_time, m.id
                """,
                {"now": business_now, "match": match_id},
            )
            matches = cur.fetchall()

        successful = []
        skipped = []
        unresolved_seasons = []
        snapshots_built = 0
        profiles_updated = 0
        completeness_total = 0.0
        dim_stats = {d: 0.0 for d in _DIMENSIONS}
        failed_matches: list[dict[str, Any]] = []

        for mid, home, away, league, kt, home_id, away_id, hid, aid in matches:
            try:
                kickoff_str = kt.isoformat() if isinstance(kt, datetime) else str(kt)

                # ---------------------------------------------------
                # 3. Resolve team IDs
                # ---------------------------------------------------
                reasons = {}
                for side, tid, raw in (("home", home_id, hid), ("away", away_id, aid)):
                    key = (raw or "").strip()
                    if key and not re.fullmatch("[1-9][0-9]{0,63}", key):
                        reasons[side] = "invalid_source_id"
                    elif tid is None:
                        reasons[side] = "unmapped_source_id" if key else "missing_or_ambiguous_name"
                if (
                    hid
                    and hid.strip() == (aid or "").strip()
                    and re.fullmatch("[1-9][0-9]{0,63}", hid.strip())
                ):
                    reasons = {"both": "same_team"}
                elif not reasons and home_id == away_id:
                    reasons["both"] = "same_team"
                if reasons:
                    skipped.append({"match_id": mid, "reasons": reasons})
                    continue
                has_mapping = can_build_team_dependent_features(home_id, away_id)
                competition_season_id = _resolve_competition_season_id(conn, league, kt)
                if competition_season_id is None:
                    unresolved_seasons.append(mid)

                # ---------------------------------------------------
                # 4. Compute team profiles
                # ---------------------------------------------------
                profile_team_count = 0
                team_forms: dict[str, dict[str, Any]] = {}
                team_strength: dict[str, float] = {}
                if has_mapping and home_id and away_id:
                    for side, tname, tid in [
                        ("home", home, home_id),
                        ("away", away, away_id),
                    ]:
                        form = compute_team_form(
                            tname,
                            kickoff_str,
                            last_n=10,
                            conn=conn,
                            team_id=tid,
                            as_of=snap_time,
                        )
                        team_forms[side] = form
                        if form["matches_played"] > 0:
                            profile = {
                                "team_id": tid,
                                "competition_season_id": competition_season_id,
                                "snapshot_time": snap_time,
                                "attack_strength_score": round(
                                    form["goals_for"] / max(1, form["matches_played"]), 2
                                ),
                                "defense_strength_score": round(
                                    form["goals_against"] / max(1, form["matches_played"]), 2
                                ),
                                "data_source": "computed_form",
                                "data_confidence": min(1.0, form["matches_played"] / 10),
                                "raw_json": form,
                            }
                            if competition_season_id and store_team_season_profile(conn, profile):
                                profiles_updated += 1
                            team_strength[f"{side}_attack_strength_score"] = profile[
                                "attack_strength_score"
                            ]
                            team_strength[f"{side}_defense_strength_score"] = profile[
                                "defense_strength_score"
                            ]
                            profile_team_count += 1

                # ---------------------------------------------------
                # 5. Load odds
                # ---------------------------------------------------
                has_odds = any(
                    current_official_quote(conn, mid, play, snap_time) for play in ("spf", "rqspf")
                )

                # Basic features
                home_rest = compute_rest_days(
                    home, kickoff_str, conn, team_id=home_id, as_of=snap_time
                )
                away_rest = compute_rest_days(
                    away, kickoff_str, conn, team_id=away_id, as_of=snap_time
                )
                rest_diff = (
                    (home_rest or 0) - (away_rest or 0)
                    if home_rest is not None and away_rest is not None
                    else None
                )

                # ---------------------------------------------------
                # Score available evidence
                # ---------------------------------------------------
                player_facts, lineup_coverage, injury_coverage = _player_facts(
                    conn, mid, home_id, away_id
                )
                dimension_coverage = {
                    "odds": float(has_odds),
                    "team_mapping": float(has_mapping),
                    "team_profile": profile_team_count / 2,
                    "lineup": lineup_coverage,
                    "injury": injury_coverage,
                }
                dims = {key: value == 1 for key, value in dimension_coverage.items()}
                completeness = compute_full_completeness(dims)

                # ---------------------------------------------------
                # Assemble snapshot, leaving retired columns NULL
                # ---------------------------------------------------
                snapshot = {
                    "match_id": mid,
                    "snapshot_time": snap_time,
                    "feature_version": feature_version,
                    "home_team_id": home_id,
                    "away_team_id": away_id,
                    "competition_season_id": competition_season_id,
                    # No valuation source: unknown is not an implied win probability.
                    "home_team_market_value": None,
                    "away_team_market_value": None,
                    "team_market_value_ratio": None,
                    # Observed football last-10 form, not opponent-adjusted team strength.
                    "home_attack_strength_score": team_strength.get("home_attack_strength_score"),
                    "away_attack_strength_score": team_strength.get("away_attack_strength_score"),
                    "home_defense_strength_score": team_strength.get("home_defense_strength_score"),
                    "away_defense_strength_score": team_strength.get("away_defense_strength_score"),
                    **player_facts,
                    "home_rest_days": home_rest,
                    "away_rest_days": away_rest,
                    "rest_days_diff": rest_diff,
                    # Data quality
                    "data_completeness_score": completeness["data_completeness_score"],
                    "uncertainty_score": completeness["uncertainty_score"],
                    # Metadata
                    "raw_feature_refs": {
                        "feature_version": feature_version,
                        "feature_schema_version": FEATURE_SCHEMA_VERSION,
                        "team_form": team_forms,
                        "form_definition": {
                            "source": "football_completed_history_v1",
                            "window": "last_10_completed_by_snapshot_3h_estimate",
                            "attack_unit": "goals_for_per_match",
                            "defense_unit": "goals_against_per_match_lower_is_better",
                            "opponent_adjusted": False,
                            "current_squad_adjusted": False,
                        },
                        "market_value_status": "unknown_no_valuation_source",
                        "coverage_version": "official-player-v2",
                        "dimensions": dims,
                        "dimension_coverage": dimension_coverage,
                        "dimension_status": {
                            dimension: "available"
                            if coverage >= 1
                            else "partial"
                            if coverage > 0
                            else "missing"
                            for dimension, coverage in dimension_coverage.items()
                        },
                        "source": "sporttery.cn",
                        "enrichment_sources": [
                            "api-football" if (injury_coverage or lineup_coverage) else None,
                            "football_completed_history_v1" if profile_team_count else None,
                        ],
                    },
                }

                # ---------------------------------------------------
                # 13. Store
                # ---------------------------------------------------
                snap_id = store_match_feature_snapshot(conn, snapshot)
                if not snap_id:
                    raise RuntimeError("snapshot insert returned no id")
                for key, value in dimension_coverage.items():
                    dim_stats[key] += value
                successful.append(mid)
                snapshots_built += 1
                completeness_total += float(completeness["data_completeness_score"])

            except Exception as e:
                conn.rollback()
                failed_matches.append({"match_id": mid, "error": str(e)[:500]})
                print(f"[feature_snapshot_build] error on match {mid}: {e}")
                continue

    result = _snapshot_job_result(
        feature_version=feature_version,
        matches_processed=len(matches),
        snapshots_built=snapshots_built,
        profiles_updated=profiles_updated,
        completeness_total=completeness_total,
        dim_stats=dim_stats,
        failed_matches=failed_matches,
    )

    result.update(
        registry=registry,
        successful_match_ids=successful,
        skipped_matches=skipped,
        skipped_count=len(skipped),
        unresolved_season_match_ids=unresolved_seasons,
    )
    if not matches:
        result.update(quality_status="no_targets", note="no matches to process")
    elif len(skipped) == len(matches):
        result.update(status="skipped", quality_status="skipped")
    return result


def refresh_upcoming() -> dict[str, Any]:
    return run()


def run(match_id: int | None = None, dry_run: bool = False) -> dict[str, Any]:
    """Build snapshots and persist its multi-agent execution record."""
    run_id = start_tracked_job(
        "feature_snapshot_build",
        "feature_agent",
        {"dry_run": dry_run, "match_id": match_id},
        dependencies=[] if dry_run else ["official_odds_snapshot"],
    )
    try:
        result = _run_impl(match_id=match_id, dry_run=dry_run)
        finish_tracked_job(run_id, result.get("status", "completed"), {"result": result})
        return result
    except Exception as exc:
        finish_tracked_job(run_id, "failed", error=str(exc))
        raise


if __name__ == "__main__":
    import sys

    mid = int(sys.argv[1]) if len(sys.argv) > 1 else None
    dry = "--dry-run" in sys.argv
    result = run(match_id=mid, dry_run=dry)
    print(result)
