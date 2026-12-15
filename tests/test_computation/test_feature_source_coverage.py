from unittest.mock import MagicMock, patch

import pytest

from scripts.jobs import run_feature_snapshot_build as job


@pytest.mark.parametrize(
    "report, coverage",
    [
        (None, 0),
        ({"injured_players_count": 0}, 0),
        (
            {"injured_players_count": 0, "suspended_players_count": 0, "doubtful_players_count": 0},
            0.5,
        ),
        (
            {"injured_players_count": 1, "suspended_players_count": 0, "doubtful_players_count": 0},
            0.5,
        ),
    ],
)
def test_report_coverage_does_not_imply_key_player_status(report, coverage):
    with (
        patch.object(job, "get_injury_observation_for_match", side_effect=[report, None]),
        patch.object(job, "get_lineup_for_match", return_value=None),
    ):
        assert job._player_facts(MagicMock(), 7, 11, 12) == ({}, 0, coverage)


def test_partial_lineup_preserves_confirmation_without_legacy_scores_or_invented_away_data():
    conn = MagicMock()
    with (
        patch.object(
            job,
            "get_lineup_for_match",
            side_effect=[
                dict(lineup_type="confirmed", lineup_strength_score=50, rotation_risk_score=5),
                None,
            ],
        ),
        patch.object(
            job, "get_injury_observation_for_match", side_effect=[RuntimeError("read failed"), None]
        ),
    ):
        assert job._player_facts(conn, 7, 11, 12) == ({"home_lineup_confirmed": True}, 0.5, 0)
    conn.rollback.assert_called_once()


@pytest.mark.parametrize(
    "metadata", [None, {}, {"coverage_complete": False}, {"coverage_complete": "true"}]
)
def test_legacy_or_partial_empty_queries_do_not_count_as_complete(metadata):
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value.fetchone.return_value = (
        0,
        0,
        0,
        0.95,
        None,
        metadata,
    )
    assert job.get_injury_observation_for_match(conn, 7, 11) is None
