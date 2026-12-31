from datetime import datetime, timedelta

import pytest

from scripts.fixture_squad import predict, squad, workload

T = datetime(2026, 1, 1)
GAMES = [(i, "home", 0, 2, T - timedelta(days=3 + i * 7)) for i in range(5)]
TARGET = dict(fixture_id=10, kickoff=T, source_competition_id="36", home=1, away=2)


def inputs(players="ababb"):
    sheets = {}
    for i, p in enumerate(players + " " * 5 + "b"):
        sheets[i, "home"] = ({p: "前锋"}, {p})
    return sheets, {}, {}, set(), {}, {(0, "home"): {"a": 90, "b": 30}}, {}


def test_load_uses_current_players_and_only_reported_history():
    data = inputs()
    assert workload(["b"], GAMES, T, data[5]) == {"b": pytest.approx(30 * 4 / 7)}
    assert workload(["b"], GAMES, T, {}) is None
    assert workload(["b"], GAMES[1:], T, {}) == {}


def test_returning_regular_can_raise_strength():
    values, _ = squad(TARGET, "home", GAMES, inputs())
    assert values["lineup"] == 0.5
    assert squad(TARGET, "home", GAMES, inputs("aaaab"))[0]["lineup"] == -0.5
    assert "lineup" not in squad(TARGET, "home", GAMES, inputs("aaaaa"))[0]


def test_verified_absences_do_not_double_count_swaps():
    data = inputs("aaaab")
    data[2][10, "home"] = {"a": "suspension", "b": "injury"}
    values, notes = squad(TARGET, "home", GAMES, data)
    assert notes["conflicts"] == ["b"]
    assert values["absence"] > values["cover"] > 0
    assert "lineup" not in values
    values, _ = squad(dict(TARGET, source_competition_id="37"), "home", GAMES, data)
    assert "absence" not in values


def test_no_target_result_or_postgame_data():
    data = inputs()
    index = {1: GAMES, 2: []}
    base = {"samples": {"home": [], "away": []}}
    before = predict(TARGET, base, index, data)
    data[1][10, "home"] = 20
    data[4][10, "home", "b"] = (90, 10, 0, 0)
    data[5][10, "home"] = {"b": 90}
    data[6][10, "home"] = 30
    assert before == predict(dict(TARGET, hg=8, ag=0), base, index, data)
