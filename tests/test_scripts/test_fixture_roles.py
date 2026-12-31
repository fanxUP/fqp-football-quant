from collections import defaultdict
from datetime import datetime

from scripts import fixture_roles as model
from scripts.fixture_independent import fixture


def test_prior_only_player_history(monkeypatch):
    monkeypatch.setattr(model, "prior", lambda games: {})
    day = datetime(2023, 8, 4)
    games = [fixture(i, day.replace(day=i), "a", "b", "FR1", 1, 0) for i in range(1, 5)]
    sheets = {
        (i, s): ({"p" if s == "home" and i == 4 else "q" if s == "home" else "r": "F"}, set())
        for i in range(1, 5)
        for s in model.SIDES
    }
    apps = [
        dict(date=d, competition_id="FR1", player_id=p, minutes_played=m, goals=0, assists=0)
        for d, p, m in [("2023-07-01", "p", 90), ("2023-07-01", "q", 20), ("2023-08-04", "q", 90)]
    ]
    monkeypatch.setattr(model, "rows", lambda name: apps)
    details = dict(bench=defaultdict(set), moves=defaultdict(list))
    details["moves"]["p", "a"].append(day.replace(day=1))
    model.roles(games, sheets, details)
    assert games[-1]["move"] == (model.quality([(90, 0)]) - model.quality([(20, 0)])) / 11
    assert "bench" not in games[-1]
    details["moves"]["p", "a"] = [day]
    model.roles(games, sheets, details)
    assert games[-1]["move"] == 0 and games[-1]["xi"] > 0


def test_current_shots_do_not_change_prediction():
    games = [fixture(i, datetime(2016, 1, i), 1, 2, "ES1", 0, 0) for i in (1, 2)]
    batch, _ = model.compare(games, {1: [(10, 2), (10, 2)]}, {}, {1: [4.0, 0.0]})
    assert batch[0]["xg"] == batch[0]["dyn1"]
    assert batch[1]["xg"] != batch[1]["dyn1"]
