from datetime import datetime, timedelta

import pytest

from scripts.fixture_decision import decide
from scripts.fixture_forecast import forecast
from scripts.fixture_official import league_history, reconcile


def test_uniform_history_separate_ids_and_times():
    end = datetime(2026, 12, 31, 4, 15)
    raw = dict(matchId=12, homeTeamAbbName="甲", awayTeamAbbName="乙")
    target = dict(
        gmMatchId=12,
        uniformMatchId=91,
        homeAbbCnName="甲",
        awayAbbCnName="乙",
        uniformHomeTeamId=3,
        uniformAwayTeamId=4,
        matchDate="2026-12-31",
        matchTime="04:15",
        wbsjMatchSc="Played",
        sectionsNo999="1:3",
    )
    prior = dict(
        target,
        gmMatchId=0,
        uniformMatchId=92,
        matchDate="2026-12-22",
        uniformAwayTeamId=77,
        sectionsNo999="2:1",
    )
    late = dict(prior, uniformMatchId=93, matchDate="2026-12-31", matchTime="03:30")
    _, games = league_history([target, prior, late, prior], raw, end, [77, 88])
    p = forecast(dict(fixture_id=2, home=77, away=88, kickoff=end), games, end)
    assert p["samples"] == dict(home=[["uniform:92", 2, 1]], away=[])
    with pytest.raises(ValueError):
        league_history([target], raw, end + timedelta(hours=8), [77, 88])
    with pytest.raises(ValueError):
        league_history([target, prior, dict(prior, sectionsNo999="9:1")], raw, end, [77, 88])


def test_purchase_requires_single_current_and_supported():
    p = {"3": 0.5, "1": 0.3, "0": 0.2}
    ctx = dict(
        official_id=1,
        cutoff="2026",
        single_spf=True,
        actionable=True,
        official=[dict(market="spf", until="2025", last=[2.4, 3, 3])],
    )
    market = dict(
        checks=dict(home={}, away={}, matchup=[]),
        warnings=[],
        lines=[],
        markets={"体彩": dict(favorite="主胜", lead_pp=5, model_minus_market_pp={})},
    )
    assert decide(ctx, market, p)["purchase"]
    blocked = decide(dict(ctx, single_spf=False), market, p)
    assert blocked["price_candidate"] and not blocked["single_eligible"]
    assert blocked["pick"] == decide(ctx, market, p)["pick"]
    assert "不支持单关" in blocked["purchase_reason"]
    for change in [
        dict(single_spf=False),
        dict(actionable=False),
        dict(short_history=["home"]),
        dict(official=[]),
    ]:
        assert not decide(dict(ctx, **change), market, p)["purchase"]
    ctx["official"][0]["last"][0] = 2
    assert not decide(ctx, market, p)["purchase"]


def test_confirmed_result_never_enters_prediction():
    class Results:
        def execute(self, *args):
            pass

        def fetchall(self):
            return [(1, 3, 1, 2)]

    end = datetime(2026, 12, 30, 16, 40)
    a = dict(kickoff=end.isoformat(), fixture_id=5, home=1, away=2, probabilities={"0": 0.3})
    pending = dict(status="pending")
    assert reconcile(Results(), a, pending, end - timedelta(seconds=1)) == pending
    assert reconcile(Results(), a, pending, end + timedelta(hours=2))["actual"] == "0"
    assert (
        reconcile(Results(), a, dict(status="matched", score=[2, 1]), end)["status"] == "conflict"
    )


def test_refresh_sales_isolates_gaps_and_respects_hours(monkeypatch):
    from unittest.mock import MagicMock

    from scripts import fixture_publication as pub
    from scripts.fixture_forecast import ZONE

    db = MagicMock()
    db.cursor.return_value.__enter__.return_value.fetchall.return_value = [
        (11, None),
        (12, None),
        (13, "waiting_identity"),
        (14, "unchanged"),
    ]
    send = MagicMock(side_effect=[ValueError(), "published"])
    monkeypatch.setattr(pub, "publish", send)
    now = datetime(2026, 12, 30, 11, tzinfo=ZONE)
    assert pub.refresh_sales(db, now.replace(hour=22)) == {}
    db.cursor.assert_not_called()
    assert pub.refresh_sales(db, now) == {
        11: "ValueError",
        12: "published",
        13: "waiting_identity",
        14: "unchanged",
    }
    assert send.call_count == 2


def test_same_stage_comparison_excludes_missing_market_and_replays(tmp_path):
    from scripts.fixture_archive import evaluate, save

    grade = dict(hit=True, brier=0.25)
    row = dict(football=grade, decision_hit=True, purchase=True)
    save(tmp_path / "live/1/review.json", dict(early=dict(row, market=dict(hit=False, brier=0.7))))
    save(tmp_path / "live/2/review.json", dict(early=dict(row, purchase=False)))
    save(tmp_path / "replay/3/review.json", dict(early=row))
    result = evaluate(tmp_path)["stages"]["提前赛前"]
    assert result["n"] == 2 and result["purchase_hits"] == 1
    assert result["comparable"] == dict(
        n=1, model_hits=1, market_hits=0, decision_hits=1, model_brier=0.25, market_brier=0.7
    )
