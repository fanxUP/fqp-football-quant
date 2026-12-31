from datetime import UTC, datetime, timedelta

import pytest

from scripts.fixture_daily import ALIASES, CLUBS, assess, fact
from scripts.football_fixture_result_facts import validate_result_fact


def sample():
    start = datetime(2026, 12, 26, 15, tzinfo=UTC)
    t = dict(fixture_id=123, event="17", home=1, away=2, league="eng.4", kickoff=start)
    a, b = list(CLUBS)[:2]
    teams = {ALIASES.get(CLUBS[k], CLUBS[k]): i for i, k in enumerate([a, b], 1)}
    status = dict(type=dict(state="post", name="STATUS_FULL_TIME", completed=True), period=2)
    c = dict(
        date=start.isoformat(),
        status=status,
        competitors=[
            dict(homeAway="away", team=dict(id=b), score="0"),
            dict(homeAway="home", team=dict(id=a), score="2"),
        ],
    )
    return (
        t,
        dict(id="17", date=c["date"], competitions=[c], status=status),
        teams,
        start + timedelta(hours=2),
    )


def test_regulation():
    f = validate_result_fact(fact(*sample()))
    assert (f["full_home_goals"], f["full_away_goals"]) == (2, 0)
    assert f["fixture_id"] == 123


@pytest.mark.parametrize("bad", ["side", "time", "event", "extra", "negative", "future"])
def test_reject(bad):
    t, e, teams, now = sample()
    if bad == "side":
        t["home"], t["away"] = 2, 1
    if bad == "time":
        t["kickoff"] += timedelta(minutes=1)
    if bad == "event":
        e["id"] = "7"
    if bad == "extra":
        e["status"]["period"] = 4
    if bad == "negative":
        e["competitions"][0]["competitors"][0]["score"] = "-1"
    if bad == "future":
        now = t["kickoff"]
    with pytest.raises(ValueError):
        fact(t, e, teams, now)


def test_live():
    t, e, teams, now = sample()
    e["status"]["type"].update(state="in", name="STATUS_IN_PROGRESS", completed=False)
    assert fact(t, e, teams, now) is None


def test_review():
    p = {"probabilities": {"3": 0.5, "1": 0.3, "0": 0.2}}
    assert assess(None, {(2, 1)})["status"] == "no_prediction"
    assert assess(p, set())["status"] == "pending"
    assert assess(p, {(1, 0), (1, 1)})["status"] == "conflict"
    assert assess(p, {(1, 1)})["probability"] == 0.3
    assert assess(p, {(0, 1)})["actual"] == "0"
    assert assess(p, {(2, 1)})["brier"] == pytest.approx(0.38)
