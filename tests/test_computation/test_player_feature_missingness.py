"""Player facts must not manufacture numeric strength or absence evidence."""

from unittest.mock import MagicMock, patch

import pytest

from scripts.feature_storage import store_match_lineup_snapshot
from scripts.jobs import collect_injury_data, collect_lineup_data


def test_collected_lineup_preserves_roster_without_inventing_player_quality():
    source = dict(
        formation="4-3-3",
        startXI=[dict(player=dict(id=i, name=f"P{i}", pos="D")) for i in range(1, 12)],
        substitutes=[dict(player=dict(id=12, name="Sub", pos="F"))],
    )
    with (
        patch.object(collect_lineup_data, "_get_or_create_player", side_effect=range(101, 113)),
        patch.object(collect_lineup_data, "store_lineup_observation", return_value=501) as store,
    ):
        collect_lineup_data._process_lineup(
            MagicMock(), 7, source, 11, "2026-10-24T12:00:00", api_fixture_id=900
        )
    snapshot, players = store.call_args.args[1:]
    assert snapshot["lineup_type"] == "confirmed"
    assert snapshot["formation"] == "4-3-3"
    for field in (
        "formation_changed",
        "goalkeeper_changed",
        "center_back_pair_changed",
        "starting_11_key_player_count",
        "bench_strength_score",
        "lineup_strength_score",
        "rotation_risk_score",
        "lineup_uncertainty_score",
    ):
        assert snapshot[field] is None, field
    assert len(players) == 12
    assert all(player["key_player_score"] is None for player in players)


def test_collected_injury_preserves_report_without_inventing_impact():
    match = dict(id=7, home_team_id=11, away_team_id=12, competition_season_id=1)
    source = [
        dict(
            team=dict(name="Home"),
            player=dict(
                id=4, name="P4", position="Goalkeeper", type="Missing Fixture", reason="Knee Injury"
            ),
        )
    ]
    with (
        patch.object(collect_injury_data, "_get_or_create_player", return_value=104),
        patch.object(collect_injury_data, "store_injury_observations") as store,
    ):
        collect_injury_data._process_fixture_injuries(
            MagicMock(), match, 900, source, {"Home": 11, "Away": 12}, "2026-10-24T12:00:00"
        )
    player = store.call_args.kwargs["players"][0]
    assert player["injury_body_part"] == "Knee Injury"
    for field in (
        "recent_minutes_share",
        "team_market_value_share",
        "position_importance_score",
        "replacement_quality_score",
        "absence_impact_score",
    ):
        assert player[field] is None, field
    for summary in store.call_args.kwargs["summaries"]:
        assert summary["key_absence_count"] is None
        assert summary["squad_health_score"] is None


@pytest.mark.parametrize(
    "changes", [{}, {"goalkeeper_changed": False}, {"goalkeeper_changed": True}]
)
def test_lineup_storage_preserves_unknown_false_and_true(changes):
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchone.side_effect = [None, (1,)]
    assert store_match_lineup_snapshot(conn, dict(match_id=7, team_id=11, **changes)) == 1
    params = cursor.execute.call_args.args[1]
    assert params["formation_changed"] is None
    assert params["goalkeeper_changed"] is changes.get("goalkeeper_changed")
