from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from scripts.jobs.run_feature_snapshot_build import (
    _business_now_naive,
    _resolve_competition_season_id,
    _resolve_team_id,
    _snapshot_job_result,
    can_build_team_dependent_features,
    compute_full_completeness,
)


def test_feature_job_uses_shared_alias_contract_and_rejects_ambiguity(mock_conn):
    conn, cur = mock_conn
    cur.fetchall.return_value = [(11,), (12,)]
    assert _resolve_team_id(conn, "测试队") is None
    query, params = cur.execute.call_args.args
    assert "LIMIT 2" in query
    assert params["source_name"] == "sporttery"


def test_team_enrichment_requires_both_internal_team_ids():
    assert not can_build_team_dependent_features(1, 1)
    assert can_build_team_dependent_features(1, 2) is True
    assert can_build_team_dependent_features(None, 2) is False
    assert can_build_team_dependent_features(1, None) is False
    assert can_build_team_dependent_features(None, None) is False


def test_competition_season_resolution_uses_league_and_kickoff_date(mock_conn):
    conn, cur = mock_conn
    cur.fetchone.return_value = (5,)

    season_id = _resolve_competition_season_id(conn, "瑞典超级联赛", datetime(2026, 7, 14, 1, 0))

    assert season_id == 5
    params = cur.execute.call_args.args[1]
    assert params["league_name"] == "瑞典超级联赛"
    assert params["kickoff_date"].isoformat() == "2026-07-14"
    assert "CASE WHEN count(*) = 1" in cur.execute.call_args.args[0]


def test_snapshot_job_reports_failure_when_every_match_write_fails():
    result = _snapshot_job_result(
        feature_version="v2_enriched",
        matches_processed=3,
        snapshots_built=0,
        profiles_updated=0,
        completeness_total=0,
        dim_stats={},
        failed_matches=[
            {"match_id": 1, "error": "missing column"},
            {"match_id": 2, "error": "missing column"},
            {"match_id": 3, "error": "missing column"},
        ],
    )

    assert result["status"] == "failed"
    assert result["failed_count"] == 3
    assert result["failed_matches"][0]["match_id"] == 1


def test_snapshot_job_reports_degraded_quality_without_hiding_successful_writes():
    result = _snapshot_job_result(
        feature_version="v2_enriched",
        matches_processed=4,
        snapshots_built=4,
        profiles_updated=0,
        completeness_total=130,
        dim_stats={"odds": 4, "team_mapping": 4, "injury": 1},
        failed_matches=[],
    )

    assert result["status"] == "ok"
    assert result["quality_status"] == "degraded"
    assert result["dimension_rates"]["odds"] == 1.0
    assert result["dimension_rates"]["injury"] == 0.25
    assert "weather" not in result["dimension_rates"]
    assert result["average_completeness"] == 32.5


def test_snapshot_job_average_uses_real_match_scores_not_partial_entity_coverage():
    result = _snapshot_job_result(
        feature_version="v2_enriched",
        matches_processed=2,
        snapshots_built=2,
        profiles_updated=3,
        completeness_total=80,
        dim_stats={"odds": 2, "team_mapping": 2, "team_profile": 1.5},
        failed_matches=[],
    )

    assert result["dimensions_coverage"]["team_profile"] == "1.5/2"
    assert result["average_completeness"] == 40.0


def test_completeness_only_counts_real_usable_dimensions():
    result = compute_full_completeness(
        {
            "odds": True,
            "team_mapping": True,
            "injury": False,
        }
    )

    assert result["data_completeness_score"] == 30.0
    assert "source_confidence_score" not in result
    assert "injury" in result["missing_dimensions"]
    assert "motivation" not in result["missing_dimensions"]


def test_core_official_evidence_reaches_quality_gate_without_optional_enrichment():
    result = compute_full_completeness(
        {
            "odds": True,
            "team_mapping": True,
            "team_profile": True,
        }
    )

    assert result["data_completeness_score"] == 50.0


def test_feature_snapshot_clock_uses_shanghai_business_time(monkeypatch):
    monkeypatch.setenv("FQP_TIMEZONE", "Asia/Shanghai")

    now = _business_now_naive()

    assert now.tzinfo is None
    expected = datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    assert abs((now - expected).total_seconds()) < 2


@pytest.mark.parametrize("dry_run", [True, False])
def test_feature_task_tracks_only_snapshot_result(monkeypatch, dry_run):
    from unittest.mock import MagicMock

    from scripts.jobs import run_feature_snapshot_build as job

    monkeypatch.setattr(job, "get_db", lambda: pytest.fail("unexpected extra transaction"))
    monkeypatch.setattr(job, "start_tracked_job", lambda *a, **kw: 1)
    finish = MagicMock()
    monkeypatch.setattr(job, "finish_tracked_job", finish)
    result = {"status": "dry_run" if dry_run else "ok", "snapshots_built": 0}
    build = MagicMock(return_value=result)
    monkeypatch.setattr(job, "_run_impl", build)
    assert job.run(match_id=123, dry_run=dry_run) == result
    build.assert_called_once_with(match_id=123, dry_run=dry_run)
    finish.assert_called_once_with(1, result["status"], {"result": result})


def test_player_coverage_cannot_replace_official_price_or_identity():
    evidence = dict(odds=True, team_mapping=True, team_profile=True, lineup=True, injury=True)
    assert compute_full_completeness(evidence)["data_completeness_score"] == 100
    for missing in ("odds", "team_mapping"):
        assert (
            compute_full_completeness({**evidence, missing: False})["data_completeness_score"] < 30
        )


@pytest.mark.parametrize(
    "identities, reasons",
    [
        ((None, 2, "bad", "2"), {"home": "invalid_source_id"}),
        ((1, None, "1", "22"), {"away": "unmapped_source_id"}),
        ((None, 2, None, "2"), {"home": "missing_or_ambiguous_name"}),
        ((2, 2, "1", "2"), {"both": "same_team"}),
        ((None, None, "3", "3"), {"both": "same_team"}),
        (None, None),
    ],
)
def test_feature_identity_outcomes(monkeypatch, mock_conn, identities, reasons):
    from contextlib import nullcontext
    from unittest.mock import Mock

    from scripts.jobs import run_feature_snapshot_build as job

    conn, cur = mock_conn
    cur.fetchall.return_value = (
        [(42, "甲", "乙", "联赛", datetime(2030, 1, 1), *identities)] if identities else []
    )
    seed = Mock(return_value={"teams_created": 0})
    monkeypatch.setattr(job, "populate_all", seed)
    monkeypatch.setattr(job, "get_db", lambda: nullcontext(conn))
    monkeypatch.setattr(job, "store_match_feature_snapshot", lambda *_: pytest.fail("unsafe write"))
    result = job._run_impl(match_id=42)
    seed.assert_called_once_with(upcoming=False, match_id=42)
    assert result["successful_match_ids"] == []
    assert result["failed_count"] == 0
    assert result["matches_processed"] == result["skipped_count"] == int(bool(identities))
    if identities:
        assert result["status"] == "skipped"
        assert result["skipped_matches"] == [{"match_id": 42, "reasons": reasons}]
    else:
        assert result["quality_status"] == "no_targets"
