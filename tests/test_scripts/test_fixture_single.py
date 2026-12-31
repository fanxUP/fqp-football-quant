from scripts.fixture_single import prices, valid_pair


def test_official_separate_no_handicap_or_future():
    q = dict(market="spf", until="2026-01-01", first=[4, 4, 2], last=[2, 4, 4])
    ctx = dict(cutoff="2026-01-02", official=[q, dict(q, market="rqspf", last=[4, 4, 2])])
    assert prices(ctx) == dict(
        first={"3": 0.25, "1": 0.25, "0": 0.5}, last={"3": 0.5, "1": 0.25, "0": 0.25}, europe=None
    )
    assert prices(dict(ctx, cutoff=q["until"]))["last"] is None


def test_two_distinct_teams_at_cutoff():
    a = dict(
        fixture_id=1,
        event="abc",
        home=2,
        away=3,
        kickoff="2026-01-02T04:00",
        cutoff="2026-01-01T12:00",
    )
    evidence = {
        s: dict(xi={s + str(i): None for i in range(11)}, observed_at="2026-01-01T19:00:00+00:00")
        for s in ("home", "away")
    }
    b = dict(a, evidence=evidence, cutoff="2026-01-02T03:10")
    assert valid_pair(a, b)
    assert not valid_pair(a, dict(b, event="xyz"))
    assert not valid_pair(a, dict(b, cutoff=a["kickoff"]))
    assert not valid_pair(a, dict(b, cutoff="2026-01-02T02:59"))
    evidence["home"] = evidence["away"]
    assert not valid_pair(a, b)


def test_unlisted_review_without_lineup(monkeypatch):
    from datetime import datetime

    from scripts import fixture_single as single

    class Cursor:
        def execute(self, *args):
            pass

        def __iter__(self):
            return iter([("paired-02/early/dyn2", early)])

        def fetchone(self):
            return None

    kickoff = "2026-01-01T12:00:00"
    start = datetime.fromisoformat(kickoff)
    early = dict(
        fixture_id=3,
        kickoff=kickoff,
        home=1,
        away=2,
        cutoff="2026-01-01T01:00:00",
        probabilities={"3": 0.6, "1": 0.3, "0": 0.1},
    )
    note = dict(
        early,
        cutoff="2026-01-01T02:00:00",
        scores=[[1, 1]],
        probabilities={"3": 0.3, "1": 0.5, "0": 0.2},
    )
    monkeypatch.setattr(single, "fixtures", lambda cur: [])
    monkeypatch.setattr(single, "with_cross_results", lambda cur, t: [])
    monkeypatch.setattr(
        single,
        "history",
        lambda cur: {3: dict(home=1, away=2, start=start, kickoff=start, hg=1, ag=1)},
    )
    monkeypatch.setattr(single, "recent", lambda cur, r: r)
    assert single.run(Cursor(), 3, note, start)["review"]["status"] == "pending"
    result = single.run(Cursor(), 3, note, datetime(2026, 1, 2))["review"]
    assert result["score_hit"] and result["judgment"]["football"]["hit"]
    assert not result["early"]["football"]["hit"] and "market" not in result["early"]


def test_opponent_pre_match_only():
    from scripts.fixture_fundamentals import strength

    game = dict(early=10, source_season="2026", source_competition_id=1)
    row = dict(game, home=1, away=2, hg=2, ag=0, hh=None, ah=None, end=9, titan="a")
    assert strength(
        [
            row,
            dict(row, end=10),
            dict(row, source_season="2025"),
            dict(row, source_competition_id=2),
        ],
        game,
        1,
    ) == dict(n=1, ppg=3)
    assert strength([], game, 1) == dict(n=0, ppg=None)


def test_snapshot_does_not_rewrite_early():
    from scripts.fixture_fundamentals import depth

    feed = (2, {"home": {"displayName": "A"}}, {"teams": [dict(id=1, name="A")], "elements": []})
    assert depth(feed, "home", 1) is None
