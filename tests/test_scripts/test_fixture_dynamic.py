from datetime import datetime, timedelta

from scripts.fixture_dynamic import signal, simulate, summary


def game(i, hours, league="英超", home=1, away=2):
    start = datetime(2025, 1, 1) + timedelta(hours=hours)
    p = {"3": 0.4, "1": 0.3, "0": 0.3}
    return dict(
        fixture_id=i,
        home=home,
        away=away,
        kickoff=start,
        start=start,
        league=league,
        neutral=False,
        score=[3, 0],
        actual="3",
        lean1=p,
        ad1=p,
    )


def test_order_and_stats():
    games = [game(1, 0), game(2, 3), game(3, 4)]
    rows = list(simulate(games, {}))
    other = list(simulate(games[::-1], {1: [(2, 1), (20, 9)]}))
    assert rows[:2] == other[:2]
    assert rows[2]["rates"][0] > other[2]["rates"][0]
    assert signal([2, 1], [(1, 2), (2, 0)]) == [2, 1]
    assert summary(rows)["dyn1"]["n"] == 3


def test_cross_requires_earlier_cup():
    games = [
        game(1, 0),
        game(2, 0, "英冠", 3, 4),
        game(3, 100, "杯", 1, 3),
        game(4, 200, "杯", 1, 3),
    ]
    rows = list(simulate(games, {}))
    assert rows[2]["cross"] == 0
    assert rows[3]["cross"] > 0


def test_new_starters_shrink_prior_and_lineup_has_direction():
    g = game(2, 72)

    def rates(**updates):
        return list(simulate([game(1, 0), dict(g, **updates)], {}))[-1]["rates"]

    assert rates(arrivals=[3, 0])[0] < rates()[0] < rates(lineup=0.03)[0]
    assert rates(lineup=0.03)[1] < rates()[1]


def test_xg_only_after_completion_and_draw_isolated():
    games = [game(1, 0), game(2, 3), game(3, 4)]
    frozen = list(simulate(games, {}))
    xg = list(simulate(games, {}, xg={1: [0.1, 3]}))
    assert frozen[:2] == xg[:2] and frozen[2]["rates"] != xg[2]["rates"]
    for a, b in zip(frozen, simulate(games, {}, draw=False), strict=True):
        assert a["rates"] == b["rates"]
        assert a["dyn1"]["1"] > b["dyn1"]["1"]


def test_independent_same_day_and_missing_stats():
    from scripts.fixture_independent import fixture, run

    games = [
        fixture(i + 1, datetime(2022, 8, 1 + i // 2), 1 + i % 2, 3 + i % 2, "FR1", 1, 0)
        for i in range(8)
    ]
    result = run(games, {}, {}, {})
    assert result["groups"]["all"]["no_moves"]["changed"] == 0
    assert result["groups"]["all"]["no_xi"]["changed"] == 0
    assert result["rows"][0]["dyn1"] == result["rows"][1]["dyn1"]


def test_dyn2_removes_only_arrival_discount_and_preserves_observations():
    from scripts.fixture_challenger import dyn2

    games = [game(1, 0), dict(game(2, 72), arrivals=[4, 0], lineup=0.03), game(3, 144)]
    expected = list(simulate([dict(g, arrivals=[0, 0]) for g in games], {}))
    assert list(dyn2(games, {})) == expected
    assert games[1]["arrivals"] == [4, 0]
    assert list(simulate(games, {}))[-1]["dyn1"] != expected[-1]["dyn1"]


def test_shadow_excludes_unfinished_and_target():
    from scripts.fixture_shadow import project

    target = game(3, 48)
    base = dict(
        fixture_id=3,
        home=1,
        away=2,
        kickoff=target["kickoff"].isoformat(),
        cutoff=game(4, 24)["kickoff"].isoformat(),
        stage="early",
        league="eng.1",
    )

    def run(games):
        return project((games, {}, lambda t, s: [0, 0], {}), base, {"changes": {}}, {})

    assert run([game(1, 0), game(2, 21), game(3, 1)]) == run([game(1, 0)])


def test_reserve_position_and_regulation_only():
    from scripts.fixture_reserve import aggregate

    def shot(i, period, pos):
        return dict(
            player={"id": i},
            team={"id": 1},
            position={"name": pos},
            period=period,
            type={"name": "Shot"},
            shot={"statsbomb_xg": 0.25},
        )

    stats = aggregate(
        [shot(i, 1, "Left Wing") for i in range(11)]
        + [shot(1, 2, "Right Wing"), shot(1, 5, "Right Wing")],
        1,
    )
    assert len(stats["players"]) == 12 and stats["xg"] == 3
