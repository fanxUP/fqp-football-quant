import sqlite3
from datetime import datetime, timedelta

from scripts.english_analysis import analyze, markets

NOW = datetime(2026, 1, 2, 12)


def game(i, hours, home=1, away=2):
    start = NOW - timedelta(hours=hours)
    return dict(
        start=start,
        kickoff=start,
        early=start,
        end=start + timedelta(hours=3),
        fixture_id=i,
        titan=str(i),
        home=home,
        away=away,
        home_name="A",
        away_name="B",
        official_id=None,
        batch_id=1,
        round_id="r1",
        timing_verified=True,
        hg=2,
        ag=1,
        hh=0,
        ah=1,
    )


def test_cutoff_direction_playoff_and_missing_market(tmp_path):
    target = game(1, 0)
    rows = [target, game(2, 3), game(3, 40, 2, 1), dict(game(4, 80), round_id="playoff", hh=None)]
    data = analyze(rows, target, NOW, tmp_path / "missing")
    assert data["markets"] is None
    assert data["home"]["standing"] == dict(played=1, points=0, rank=2)
    assert data["home"]["recent"]["halfFull"] == {"胜负": 1}
    assert data["home"]["venue"]["samples"] == ["4"]
    assert data["meetings"]["n"] == 2
    assert data["away"]["last14"] == 2
    assert data["away"]["intervalHours"] == 40


def test_future_schedule_is_not_a_result(tmp_path):
    target = game(1, -96)
    rows = [target, game(2, -24), game(3, 48)]
    target["official"] = [("spf", "", NOW, [1, 2, 3])]
    data = analyze(rows, target, NOW, tmp_path / "missing")
    assert data["home"]["intervalHours"] == 72
    assert data["home"]["scheduled14"] == 1
    assert data["home"]["recent"]["samples"] == ["3"]
    assert not data["official"]
    target["timing_verified"] = False
    assert "markets" not in analyze(rows, target, NOW, tmp_path / "missing")


def test_quote_order_year_rollover_and_live_exclusion(tmp_path):
    path = tmp_path / "odds.db"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE odds_history(match_id,odds_type,company_id,seq,home,line,away,change_time,minute,score,source,status)"
        )
        db.executemany(
            "INSERT INTO odds_history VALUES(1,'asian',8,?,?,'平手',1,?,NULL,NULL,'vip',?)",
            [
                (1, 0.8, "1-2 12:00", "即"),
                (2, 0.7, "1-2 11:55", "滚"),
                (3, 0.9, "1-2 11:50", "即"),
                (4, 1, "12-31 12:00", "早"),
            ],
        )
    (row,) = markets("1", NOW, NOW, path)
    assert row["changes"] == 1 and row["first"][0] == 1 and row["last"][0] == 0.9
    assert row["since"].startswith("2025")


def test_cross_competition_neutral_and_unfinished(tmp_path):
    from scripts.english_other_competitions import metrics

    target = game(1, 0)
    final = dict(game(2, 70), batch_id=None, neutral=True)
    league = game(3, 170)
    rows = [target, final, league]
    data = analyze(rows, target, NOW, tmp_path / "missing")
    assert data["home"]["standing"]["played"] == 1
    assert data["meetings"]["samples"] == ["2", "3"]
    assert data["home"]["venue"]["samples"] == ["3"]
    comparison = metrics([dict(game(4, 6), status=-14), game(5, 3), *rows], 1, "home", NOW)
    assert comparison["近5样本"] == "2 3"
    assert comparison["同主客5样本"] == "3"
    assert comparison["间隔小时"] == 70
    assert comparison["近14天"] == 2


def test_room_preserves_cutoff_and_form_without_market_reads(monkeypatch, tmp_path):
    target = game(1, 0)
    rows = [target, game(2, 3), game(3, 36), game(4, 72, 2, 1)]
    full = analyze(rows, target, NOW, tmp_path / "missing")
    monkeypatch.setattr("scripts.english_analysis.markets", lambda *_: 1 / 0)
    assert analyze(rows, target, NOW, form_only=True) == {
        k: v for k, v in full.items() if k not in ("markets", "official")
    }
