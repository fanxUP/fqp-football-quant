from datetime import datetime

from scripts.fixture_market import diagnose, merge
from scripts.fixture_single import prices


def test_quotes_exclude_late_and_lottery_duplicate():
    ctx = dict(cutoff="2026-12-30T15:02:40", markets=[dict(market="europe", company=1129)])
    v = [(datetime(2026, 12, 30, 15, i), [2 + i, 4, 2]) for i in [2, 1, 0]]
    merge(ctx, {("europe", 1): v})
    report = diagnose(ctx, prices(ctx), {"3": 0.6, "1": 0.2, "0": 0.2})
    assert len(ctx["markets"]) == 1
    assert ctx["markets"][0]["last"] == [3, 4, 2]
    assert report["markets"]["欧赔"]["move_pp"]["3"] < 0
    assert "体彩" in report["missing"]


def test_market_lines_separate():
    ctx = dict(
        cutoff="2026-12-30",
        markets=[
            dict(market=k, first=[0.8, a, 1], last=[0.9, b, 0.9], until="2026-12-29")
            for k, a, b in [("asian", "受让平手/半球", "平手"), ("overunder", "3/3.5", "3/3.5")]
        ],
    )
    r = diagnose(ctx, prices(ctx), {"3": 0.6, "1": 0.2, "0": 0.2})
    assert not r["markets"]
    assert r["lines"][0]["first_line"] == -0.25
    assert r["lines"][1]["direction"] == "大球升水"
