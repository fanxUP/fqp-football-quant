from datetime import datetime

from scripts.fixture_case import assessment, consensus, grade


def test_quotes_cutoff_and_invalid():
    row = dict(market="europe", until="2026-01-01", last=[2, "4", 4])
    quotes = [
        row,
        dict(row, last=[1, 2, 3]),
        dict(row, market="asian"),
        dict(row, until="2026-01-02", last=[5, 5, 2]),
    ]
    assert consensus(quotes, datetime(2026, 1, 2)) == {"3": 0.5, "1": 0.25, "0": 0.25}


def test_no_market_still_reviewed():
    p = {"3": 0.6, "1": 0.3, "0": 0.1}
    case = assessment(p, consensus(None, datetime(2026, 1, 1)))
    scores = grade(case, "1")
    assert list(scores) == ["football"]
    assert not scores["football"]["hit"]
    assert scores["football"]["actual_probability"] == 0.3


def test_split_preserved():
    p = {"3": 0.6, "1": 0.3, "0": 0.1}
    case = assessment(p, {"3": 0.2, "1": 0.3, "0": 0.5})
    assert "分歧" in case["assessment"]
    assert case["football"] == p
    assert grade(case, "0")["market"]["hit"]
