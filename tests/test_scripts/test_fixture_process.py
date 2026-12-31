import json
from copy import deepcopy

from scripts.fixture_process import process


def test_process(tmp_path):
    assert process({"review": {"status": "pending"}}, tmp_path) is None
    d = dict(
        reasons=[],
        cutoff="before",
        pick="0",
        purchase=False,
        purchase_reason="unknown",
        profiles={},
    )
    r = dict(status="matched", actual="1", score=[0, 0], early=dict(football=dict(brier=0.4)))
    c = dict(football={"3": 0.5, "1": 0.3, "0": 0.2}, decision=d, market_analysis=dict(markets={}))
    a = dict(event="7", timezone="Asia/Shanghai", league="eng.1", kickoff="2026-01-01T08:00")
    report = dict(fixture_id=3, early=a, review=r, comparison=dict(early=c))
    before = deepcopy(report)
    assert process(report, tmp_path)["evidence"] == "missing"
    path = tmp_path / "r7.json"
    teams = [dict(homeAway=s, team=dict(id=s), score="0") for s in ("home", "away")]
    game = dict(date="2026-01-01T00:00Z", status=dict(type=dict(completed=True)), competitors=teams)
    rows = [
        dict(
            t,
            statistics=[
                dict(name=k, displayValue=v)
                for k, v in zip(
                    ("possessionPct", "totalShots", "shotsOnTarget"), ("50", "4", "0"), strict=True
                )
            ],
        )
        for t in teams
    ]
    card = dict(
        period=dict(number=2),
        clock=dict(value=5400, displayValue="90"),
        type=dict(text="Red Card"),
        scoringPlay=False,
        team=dict(id="home"),
        text="red",
    )
    x = dict(
        header=dict(id="7", league=dict(slug="eng.1"), competitions=[game]),
        boxscore=dict(teams=rows),
        keyEvents=[card],
    )
    path.write_text(json.dumps(x))
    p = process(report, tmp_path)
    assert p["home"]["accuracy"] == 0 and "90罚下后比分未变" in p["diagnosis"]
    assert not p["stages"]["early"]["hit"]
    x["header"]["id"] = "8"
    path.write_text(json.dumps(x))
    assert process(report, tmp_path)["evidence"] == "invalid_or_conflicting"
    assert report == before
