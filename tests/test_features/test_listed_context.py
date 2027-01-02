from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest

from scripts.features import listed_context as ctx


def test_season_delta(tmp_path, monkeypatch):
    monkeypatch.setattr(ctx, "CACHE", tmp_path)
    client = MagicMock()
    now = datetime(2027, 1, 5, 12)
    first = now.date() - timedelta(days=30)
    end = now + timedelta(days=1)
    target = dict(
        gmMatchId=12,
        uniformMatchId=1,
        uniformHomeTeamId=11,
        uniformAwayTeamId=22,
        matchDate=str(end.date()),
        matchTime="12:00",
        homeAbbCnName="甲",
        awayAbbCnName="乙",
        wbsjMatchSc="Scheduled",
    )
    prior = dict(
        target,
        gmMatchId=0,
        uniformMatchId=2,
        uniformAwayTeamId=33,
        matchDate=str(first),
        wbsjMatchSc="Played",
        sectionsNo999="2:1",
    )
    yesterday = dict(
        prior, uniformMatchId=3, uniformHomeTeamId=33, uniformAwayTeamId=22, matchDate="2027-01-04"
    )
    fetch = client.get_uniform_league_matches

    def run(at, items):
        fetch.return_value = {"value": {"matchList": [{"subMatchList": items}]}}
        rows = ctx.season_rows(client, 73, 123, first, end.date(), at)
        ctx.project(
            9,
            dict(matchId=12, homeTeamAbbName="甲", awayTeamAbbName="乙"),
            end,
            [100, 200],
            (73, 123),
            ctx.index_season(rows, at),
            None,
        )
        return ctx.read(tmp_path / "fixture-9.json")

    result = run(now, [prior, yesterday, target])
    assert result["form"]["home"]["points"] == 3
    assert result["form"]["away"]["points"] == 0
    assert result["league_completed"] == 2
    with monkeypatch.context() as patch:
        patch.setattr(ctx, "league_history", lambda *a: pytest.fail("duplicate calculation"))
        assert run(now, []) == result
    fetch.assert_called_once()
    updated = run(now + timedelta(hours=1), [dict(yesterday, sectionsNo999="1:2"), target])
    assert updated["form"]["away"]["points"] == 3
    assert fetch.call_args.kwargs["start_date"] == "2027-01-04"
    with pytest.raises(ValueError, match="disappeared"):
        run(now + timedelta(hours=2), [target])
    assert ctx.read(tmp_path / "fixture-9.json") == updated


def test_ambiguous_or_reversed():
    kt = datetime(2027, 1, 2, 1)
    game = dict(
        id=1,
        date="2027-01-01T17:00Z",
        competitions=[
            dict(
                competitors=[
                    dict(homeAway="home", team=dict(id="2925")),
                    dict(homeAway="away", team=dict(id="3263")),
                ]
            )
        ],
    )
    registry = {"2925": 1, "3263": 2}
    assert not ctx.match_event(dict(events=[game]), kt, [2, 1], registry=registry)
    with pytest.raises(ValueError, match="provider conflict"):
        ctx.match_event(dict(events=[game]), kt, [2, 1], registry=registry, strict=True)
    assert not ctx.match_event(dict(events=[game, game]), kt, [1, 2], registry=registry)


def test_interrupted_season_resumes_only_missing_span(tmp_path, monkeypatch):
    monkeypatch.setattr(ctx, "CACHE", tmp_path)
    client = MagicMock()
    fetch = client.get_uniform_league_matches
    now = datetime(2027, 1, 5, 12)
    first = now.date() - timedelta(days=61)
    game = dict(
        uniformMatchId=1, matchDate=str(now.date()), matchTime="17:00", wbsjMatchSc="Scheduled"
    )
    prior = dict(game, uniformMatchId=2, matchDate=str(first))
    fetch.side_effect = [
        dict(value=dict(matchList=[dict(subMatchList=[game])])),
        TimeoutError(),
        dict(value=dict(matchList=[dict(subMatchList=[prior])])),
    ]
    with pytest.raises(TimeoutError):
        ctx.season_rows(client, 73, 123, first, now.date(), now)
    assert ctx.season_rows(client, 73, 123, first, now.date(), now) == [game, prior]
    assert fetch.call_count == 3
    assert fetch.call_args.kwargs["end_date"] == str(first + timedelta(days=59))


def test_db_prefix_and_score_revision(tmp_path, monkeypatch):
    monkeypatch.setattr(ctx, "CACHE", tmp_path)
    now = datetime(2027, 1, 10)
    first = datetime(2026, 11, 1)
    end = now + timedelta(days=1)

    def row(ref, kt, h, a, score=None):
        return (
            1,
            now.date(),
            "4",
            ref,
            kt,
            h,
            a,
            "finished" if score else "scheduled",
            *(score or (None, None)),
        )

    rows = [
        row(1, first, 10, 30, (2, 0)),
        row(2, first + ctx.DAY, 20, 10, (1, 1)),
        row(3, first + ctx.DAY, 30, 40),
        row(4, end, 10, 20),
    ]
    prefix = ctx.season_prefix.prefix
    assert prefix(rows, first.date(), now, [(end, [20, 10])]) == (first.date(), {})
    start, games = prefix(rows, first.date(), now, [(end, [10, 20])])
    assert start == first.date() + ctx.DAY and list(games) == ["titan007:1"]
    rows[2] = row(3, first + ctx.DAY, 30, 40, (1, 0))
    start, games = prefix(rows, first.date(), now, [(end, [10, 20])])
    assert start == now.date() - ctx.DAY
    target = dict(
        uniformMatchId=123,
        gmMatchId=77,
        matchDate=str(end.date()),
        matchTime="00:00",
        homeAbbCnName="甲",
        awayAbbCnName="乙",
        uniformHomeTeamId=1,
        uniformAwayTeamId=2,
        wbsjMatchSc="Scheduled",
    )
    client = MagicMock()
    fetch = client.get_uniform_league_matches
    fetch.return_value = dict(value=dict(matchList=[dict(subMatchList=[target])]))

    def run():
        data = ctx.season_rows(client, 1, 2, start, end.date(), now)
        ctx.project(
            4,
            dict(matchId=77, homeTeamAbbName="甲", awayTeamAbbName="乙"),
            end,
            [10, 20],
            (1, 2),
            ctx.index_season(data, now),
            None,
            local=games,
        )
        return ctx.read(tmp_path / "fixture-4.json")

    result = run()
    assert result["form"]["home"]["points"] == 4 and result["league_completed"] == 3
    assert fetch.call_args.kwargs["start_date"] == "2027-01-09"
    with monkeypatch.context() as patch:
        patch.setattr(ctx, "league_history", lambda *a: pytest.fail("unrelated score"))
        games["titan007:3"]["hg"] = 2
        assert run() == result
    games["titan007:1"]["hg"] = 0
    assert run()["form"]["home"]["points"] == 2
    fetch.assert_called_once()


def test_idle_context(monkeypatch):
    db = MagicMock()
    monkeypatch.setattr(ctx, "get_db", lambda: db)
    monkeypatch.setattr(ctx, "SportteryClient", lambda **kw: pytest.fail("idle client"))
    assert ctx.supplement(["1"]) == dict(ready=0, espn=0, requests=0, gaps={})
