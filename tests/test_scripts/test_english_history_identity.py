from datetime import datetime

import pytest

from scripts.english_history_identity import verify


@pytest.fixture
def pair():
    kickoff = datetime(2026, 12, 27, 1, 30)
    raw = dict(
        matchId=1,
        leagueId="25",
        matchNumStr="周六016",
        businessDate="2026-12-26",
        matchDate="2026-12-27",
        matchTime="01:30",
        homeTeamId=76,
        awayTeamId=11,
        homeTeamAllName="赫尔城",
        awayTeamAllName="利物浦",
    )
    m = dict(
        id=16,
        raw_json=raw,
        kickoff_time=kickoff,
        source_match_id="1",
        league_name="英超",
        home_team_name="赫尔城",
        away_team_name="利物浦",
        business_date="2026-12-26",
        official_match_code="周六016",
        match_status="Settled",
        result_status="confirmed",
        full_home_goals=1,
        full_away_goals=1,
        half_home_goals=0,
        half_away_goals=1,
    )
    t = dict(
        source_competition_id=36,
        local_time=kickoff,
        source_home_team_id=384,
        source_away_team_id=25,
        home_name="赫尔城",
        away_name="利物浦",
        match_status="finished",
        official_match_id=None,
        source_metadata=dict(home_half=0, away_half=1),
        home_goals=1,
        away_goals=1,
    )
    return m, t


def test_finished_or_stale(pair):
    m, t = pair
    assert verify(m, t) == "scores_verified"
    for state in ("scheduled", "live"):
        assert verify(m, dict(t, match_status=state, home_goals=None)) == "identity_only"


@pytest.mark.parametrize(
    "change",
    [
        dict(source_competition_id=37),
        dict(source_home_team_id=25),
        dict(home_goals=0),
        dict(source_metadata=dict(home_half=1, away_half=1)),
        dict(official_match_id=9),
        dict(local_time=datetime(2026, 12, 27, 1, 31)),
        dict(match_status="cancelled"),
        dict(source_metadata=dict(lottery_links=[{}]), match_status="live"),
    ],
)
def test_conflicts(pair, change):
    m, t = pair
    with pytest.raises(ValueError):
        verify(m, dict(t, **change))
