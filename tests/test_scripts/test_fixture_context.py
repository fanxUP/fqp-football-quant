from datetime import datetime, timedelta

import pytest

from scripts.fixture_context import pairs, squad, strength

NOW = datetime(2026, 1, 1)


def game(fid, days, hg):
    start = NOW - timedelta(days=days)
    return dict(
        fixture_id=fid,
        home=1,
        away=2,
        kickoff=start,
        start=start,
        hg=hg,
        ag=1,
        jc=None,
        source_competition_id="36",
    )


def test_cutoff_and_fallback():
    def replay(goals):
        rows = {3: game(3, 0, goals), 2: game(2, 1, goals), 1: game(1, 5, 2)}
        return list(pairs(rows, ({}, {(2, "home"): goals}, {}, set(), {}), NOW + timedelta(days=1)))

    first, second, _ = replay(3)
    assert first["original"]["probabilities"] == first["enhanced"]["probabilities"]
    assert second["enhanced"] == replay(0)[1]["enhanced"]
    assert second["original"]["probabilities"] != second["enhanced"]["probabilities"]
    assert sum(second["enhanced"]["probabilities"].values()) == pytest.approx(1)


def test_conflict_scope_and_cover():
    prior = [(i, "home") for i in range(5)]
    sheets = {k: ({"a" if k[0] < 4 else "b": "前锋"}, set()) for k in prior}
    key = (6, "home")
    sheets[key] = ({"b": "前锋"}, {"b"})
    t = game(6, 1, 1)
    reports = {key: {"a": "suspension", "b": "injury"}}
    values, notes = squad(t, "home", prior, sheets, reports, {})
    assert values == dict(rotation=1, absence=1, cover=0.25)
    assert notes["conflicts"] == ["b"]
    t["source_competition_id"] = "37"
    assert squad(t, "home", prior, sheets, reports, {})[0] == dict(rotation=1)
    assert squad(t, "home", prior, {}, reports, {}) == ({}, {})


def test_replacement_uses_only_previous_performance():
    perf = {(1, "home", "b"): (90, 3, 0, 0), (2, "home", "b"): (90, 10, 0, 0)}
    score, minutes = strength("b", "前锋", [(1, "home")], perf, 1)
    assert minutes == 90
    assert score == pytest.approx(1.1)
