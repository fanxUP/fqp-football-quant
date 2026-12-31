from datetime import UTC, datetime, timedelta

import pytest

from scripts.english_standings import calculate


def test_regular_results_and_history_boundary():
    teams = {i: {"id": i} for i in range(4)}
    start = datetime(2025, 1, 1, tzinfo=UTC)
    rows = [
        dict(
            home_team_id=h,
            away_team_id=a,
            kickoff=start + timedelta(days=i),
            home_goals=1,
            away_goals=0,
            status="finished",
            round_id="r1",
            source_match_id=str(i),
        )
        for i, (h, a) in enumerate((h, a) for h in teams for a in teams if h != a)
    ]
    rows.append(dict(rows[0], round_id="playoff"))
    assert not calculate(teams, rows, start + timedelta(minutes=179))[0]
    played, tables = calculate(teams, rows, start + timedelta(hours=3))
    assert len(played) == 1
    assert [r["rank"] for r in tables["all"]] == [1, 2, 2, 4]
    assert tables["all"][1]["form"] is None
    played, tables = calculate(teams, rows[::-1])
    assert len(played) == 12
    assert all(r["points"] == 9 and r["rank"] == 1 for r in tables["all"])
    assert tables["all"][0]["form"] == list("WWLLL")
    assert all(r["played"] == 5 for r in tables["form"])
    assert all(r["won"] == 3 for r in tables["home"])
    assert all(r["lost"] == 3 for r in tables["away"])
    rows[0].update(status="scheduled", home_goals=None, away_goals=None)
    assert len(calculate(teams, rows)[0]) == 11
    for invalid in (rows[1:], rows + [rows[0]]):
        with pytest.raises(LookupError):
            calculate(teams, invalid)


@pytest.mark.parametrize(
    "instant,expected",
    [
        ("2025-10-24T22:59:59+00:00", 0),
        ("2025-10-25T07:00:00+08:00", 12),
        ("2025-12-01T23:59:59+00:00", 12),
        ("2025-12-02T00:00:00+00:00", 18),
    ],
)
def test_split_penalties(instant, expected):
    from scripts.english_standings import reviewed_deductions

    before = datetime.fromisoformat(instant)
    teams = {i: {"id": i} for i in (1, 2)}
    fixtures = [
        dict(
            source_match_id=str(i),
            home_team_id=i,
            away_team_id=3 - i,
            round_id="r1",
            status="finished",
            home_goals=0,
            away_goals=0,
            kickoff=datetime(2025, 8, i, tzinfo=UTC),
        )
        for i in teams
    ]
    batch = dict(
        source_competition_id="37",
        source_season="2025-2026",
        raw_payload={
            "fixtures": [
                dict(source_id="1", home_source_id=336),
                dict(source_id="2", home_source_id=51),
            ]
        },
    )
    penalties = reviewed_deductions(batch, fixtures, before)
    _, tables = calculate(teams, fixtures, before, deductions=penalties)
    assert tables["all"][-1]["points"] == 2 - expected
    assert tables["all"][-1]["rank"] == (2 if expected else 1)
    assert all(not r["note"] for s in ("home", "away", "form") for r in tables[s])


def test_official_supplement_requires_publication_and_finished_window():
    from scripts.english_standings import historical_fixtures

    at = datetime(2026, 12, 27, 9, tzinfo=UTC)
    batch = {
        "imported_at": at,
        "quality": {
            "details": {
                "1": {"officialResult": True},
                "2": {"officialResult": False},
            }
        },
    }
    teams = {i: {"id": i} for i in (1, 2)}
    games = [
        dict(
            source_match_id=str(i),
            round_id="r1",
            kickoff=at - timedelta(hours=6),
            home_team_id=i,
            away_team_id=3 - i,
            status="finished",
            home_goals=1,
            away_goals=2,
        )
        for i in teams
    ]
    for before, count in [(at - timedelta(seconds=1), 1), (at, 2), (None, 2)]:
        visible = historical_fixtures(batch, games, before)
        assert len(calculate(teams, visible, before)[0]) == count
    assert games[0]["status"] == "finished"
    games[1]["eligibility_kickoff"] = at - timedelta(hours=2, minutes=59)
    assert len(calculate(teams, games, at)[0]) == 1
    assert len(calculate(teams, games, at + timedelta(minutes=1))[0]) == 2
