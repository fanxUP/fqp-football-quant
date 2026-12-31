import json
from datetime import datetime, timedelta

import pytest

from scripts.official_odds_replay import CHINA, PROOF, ROOT, replay, series

K = datetime(2026, 12, 19, 23, tzinfo=CHINA)
A = dict(updateDate="2026-12-19", updateTime="20:00:00", h="2", d="3", a="4", goalLine="-1")
B = dict(A, updateTime="21:00:00", goalLine="-2")
C = dict(A, updateTime="22:00:00", h="3")


def run(*items):
    return series("hhadList", list(items), K, K + timedelta(days=7))


def test_order_and_duplicates():
    assert run(C, B, A, B, A) == run(A, B, C)
    events = run(C, B, A)["timeline"]
    assert [e["changed"] for e in events] == [None, True, True]
    assert not any(e["strict_eligible"] for e in events)


@pytest.mark.parametrize(
    "bad,reason",
    [
        ([B, dict(B, a="2")], "conflict"),
        ([dict(B, goalLine=None)], "invalid_handicap"),
        ([dict(B, goalLine="-1.5")], "invalid_handicap"),
        ([dict(B, a=None)], "invalid_options"),
        ([dict(B, h="inf")], "invalid_options"),
        ([B, dict(B, d="0")], "invalid_options"),
    ],
)
def test_gap(bad, reason):
    events = run(A, *bad, C)["timeline"]
    assert events[1]["errors"] == [reason]
    assert "prices" not in events[1]
    assert events[2]["changed"] is None


def test_clocks():
    assert run()["missing"]
    assert run({})["undated"] == 1
    for clock in ("23:00:00", "23:00:01"):
        assert run(dict(A, updateTime=clock))["timeline"][0]["errors"] == ["at_or_after_kickoff"]
    assert "after_capture" in run(dict(A, updateDate="2027-01-01"))["timeline"][0]["errors"]
    with pytest.raises(ValueError):
        series("hadList", [], K, K.replace(tzinfo=None))


def test_changed_receipt_rejected():
    with pytest.raises(ValueError, match="unexpected receipt"):
        replay(2043566, b"{}")


@pytest.mark.skipif(not ROOT.exists(), reason="local frozen captures required")
def test_frozen():
    markets = []
    for match in PROOF:
        receipt = (ROOT / f"{match}.json").read_bytes()
        result = replay(match, receipt)
        assert result == replay(match, receipt)
        assert result["captured_at"] == json.loads(receipt)["captured_at"]
        markets.extend(result["markets"].values())
    assert len(markets) == 20 and all(not m["missing"] and not m["undated"] for m in markets)
    events = [e for m in markets for e in m["timeline"]]
    assert len(events) == 86
    assert sum(len(e["prices"]) for e in events) == 876
    assert sum(e["changed"] is True for e in events) == 66
    assert not any(e["strict_eligible"] or e["errors"] for e in events)
