from datetime import UTC, datetime, timedelta

import pytest

from scripts.fixture_cycle import bundle, evaluate, live_inputs
from scripts.fixture_daily import assess
from scripts.fixture_metrics import lean, metrics, report

NOW = datetime(2027, 1, 1, tzinfo=UTC)
T = dict(
    fixture_id=7, kickoff=NOW + timedelta(minutes=50), home=1, away=2, event="e", league="eng.1"
)
DATA = ({(7, "home"): ({}, set())}, {}, {(7, "home"): {"x": "injury"}}, set(), {}, {}, {})
P = {"3": 0.5, "1": 0.25, "0": 0.25}


def team(i):
    return (
        i,
        "espn",
        dict(
            competition="eng.1",
            side="home" if i == 1 else "away",
            opponent=3 - i,
            starters=[dict(source_key=f"{i}-{j}", position="D") for j in range(11)],
        ),
        NOW,
    )


def test_snapshots():
    assert live_inputs(T, "early", [], {}, DATA)[0][:3] == ({}, {}, {})
    assert live_inputs(T, "lineup", [team(1)], {}, DATA) is None
    wrong = team(2)
    wrong[2]["opponent"] = 3
    assert live_inputs(T, "lineup", [team(1), wrong], {}, DATA) is None
    assert (
        live_inputs(T, "lineup", [team(1), team(2)], {"1-0": "player:3", "2-0": "player:3"}, DATA)
        is None
    )
    with pytest.raises(ValueError):
        bundle(T, "early", T["kickoff"], {}, (DATA, {}))


def test_metrics():
    v = metrics([(P, "1"), (P, "3")])
    assert v["accuracy"] == 0.5 and v["classes"]["1"]["recall"] == 0
    assert v["classes"]["1"]["precision"] is None
    assert v["classes"]["1"]["ece"] == 0.25
    assert v["classes"]["3"]["bins"][0]["lower"] == 0.5
    assert metrics([({"3": 0.4, "1": 0.2, "0": 0.4}, "0")])["ties"] == 1
    with pytest.raises(ValueError):
        metrics([({**P, "3": 0.9}, "3")])


def test_paired():
    entries = []
    for stage in ["early", "lineup"]:
        preds = bundle(T, stage, NOW, {}, live_inputs(T, stage, [team(1), team(2)], {}, DATA))
        for p in preds:
            entries.append(
                dict(fixture_id=7, prediction=p, version=p["version"], review=assess(p, {(1, 1)}))
            )
    assert evaluate(entries[:4])["early_only"]
    assert not evaluate(entries[:3])["rows"]
    result = evaluate(entries)
    assert not result["timely_pairs"] and result["late_pairs"] == 1
    for entry in entries[:4]:
        entry["prediction"]["cutoff"] = "2027-01-01T06:00:00"
    assert evaluate(entries)["timely_pairs"]["early/all"]["lean1"]["n"] == 1
    assert result["paired"]["lineup/all"]["lean1"]["n"] == 1
    with pytest.raises(ValueError):
        report(result["rows"] * 2)
    entries[0]["review"] = assess(None, {(1, 1), (1, 0)})
    assert not evaluate(entries)["paired"]


def test_frozen():
    b = dict(samples={"home": [], "away": []})
    v = lean(
        b, dict(changes=dict(home_edge=0.095, opposition=0.2, lineup=0.3, fatigue=0.4, unknown=1))
    )
    assert v["changes"] == {"home_edge": 0.095}
