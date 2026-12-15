from dataclasses import replace
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from scripts.backtest_engine import (
    BacktestConfig,
    BacktestEngine,
    BetRecord,
    run_backtest_from_config,
)


@pytest.mark.parametrize(
    "field,value",
    [
        (field, value)
        for field in ("step_days", "train_window_days", "test_window_days")
        for value in (0, -1, 0.5, True, "30", float("inf"), 36501)
    ]
    + [
        ("walk_forward", "false"),
        ("walk_forward", 1),
        ("time_start", "2026-02-30"),
        ("time_end", "20260101"),
        ("stake_per_bet", 0),
        ("stake_per_bet", -1),
        ("stake_per_bet", True),
        ("stake_per_bet", float("nan")),
        ("min_model_prob", 1.1),
        ("confidence_min", -0.1),
        ("odds_min", 1),
        ("ev_min", float("inf")),
        ("signal_strength", "typo"),
        ("model_names", "maher"),
        ("model_ids", [True]),
        ("league_ids", [1]),
        ("risk_levels", ["low"]),
    ],
)
def test_invalid_backtest_configuration_is_rejected(field, value):
    with pytest.raises(ValueError, match=field):
        BacktestConfig(**{field: value})


@pytest.mark.parametrize(
    "fields",
    [
        {"time_start": "2026-02-01", "time_end": "2026-01-01"},
        {"odds_min": 3, "odds_max": 2},
        {"ev_min": 1, "ev_max": 0},
    ],
)
def test_backtest_rejects_reversed_ranges(fields):
    with pytest.raises(ValueError):
        BacktestConfig(**fields)


def test_mutated_configuration_is_rejected_before_creating_a_run():
    cfg = BacktestConfig()
    cfg.step_days = 0
    conn = MagicMock()
    with pytest.raises(ValueError, match="step_days"):
        run_backtest_from_config(conn, cfg)
    conn.cursor.assert_not_called()
    conn.commit.assert_not_called()


def test_backtest_window_work_is_bounded_before_allocating():
    engine = BacktestEngine(object(), BacktestConfig(train_window_days=1, step_days=1))
    with pytest.raises(ValueError, match="窗口"):
        engine._build_windows([date(2020, 1, 1), date(2026, 1, 1)])


def test_backtest_valid_config_keeps_zero_thresholds_and_default_windows():
    cfg = BacktestConfig(
        confidence_min=0,
        min_model_prob=0,
        ev_min=0,
        step_days=1,
        train_window_days=1,
        test_window_days=1,
    )
    windows = BacktestEngine(object(), cfg)._build_windows([date(2026, 1, 1), date(2026, 1, 5)])
    assert len(windows) == 3
    assert [w["test_start"] for w in windows] == [
        "2026-01-03",
        "2026-01-04",
        "2026-01-05",
    ]


def test_model_filter_without_explicit_dates_is_valid():
    assert BacktestConfig(model_names=["maher_poisson"], play_types=["spf"]).time_start is None


def test_backtest_name_respects_existing_database_column_limit():
    assert len(BacktestConfig(name="名" * 255).name) == 255
    with pytest.raises(ValueError, match="name"):
        BacktestConfig(name="名" * 256)


def test_explicit_excessive_window_range_is_rejected_before_run_creation():
    with pytest.raises(ValueError, match="窗口"):
        BacktestConfig(
            time_start="2020-01-01",
            time_end="2026-01-01",
            train_window_days=1,
            step_days=1,
        )


def test_window_dates_near_year_9999_do_not_overflow():
    cfg = BacktestConfig(train_window_days=1, test_window_days=90, step_days=36500)
    windows = BacktestEngine(object(), cfg)._build_windows([date(9999, 12, 28), date.max])
    assert len(windows) == 1
    assert windows[0]["test_end"] == "9999-12-31"


def _settled_row(option_code: str, probability: float, ev: float) -> dict:
    return {
        "match_id": 101,
        "match_date": "2026-07-10",
        "model_name": "elo_rating",
        "play_type": "spf",
        "option_code": option_code,
        "model_probability": probability,
        "market_probability": 0.33,
        "sp_value": 3.0,
        "ev": ev,
        "confidence_score": 0.8,
        "actual_result": "3",
    }


def test_backtest_query_uses_latest_prediction_run_and_asof_odds() -> None:
    engine = BacktestEngine(object(), BacktestConfig())

    sql, _params = engine._build_query()
    normalized = " ".join(sql.split())

    assert "DENSE_RANK() OVER" in normalized
    assert "prediction_rank = 1" in normalized
    assert "oos.snapshot_time <= mp.predict_time" in normalized
    assert "source_mp.validation_status = 'valid'" in normalized
    assert "model_independent" in normalized
    assert "CASE WHEN mp.play_type IN ('spf', 'rqspf') THEN CASE mp.option_code" in normalized


def test_backtest_query_maps_each_play_type_to_its_own_result() -> None:
    engine = BacktestEngine(object(), BacktestConfig())

    sql, _params = engine._build_query()
    normalized = " ".join(sql.split())

    assert "WHEN mp.play_type = 'spf' THEN spf.actual_result" in normalized
    assert "r.spf_result" in normalized
    assert "LEFT JOIN settled_spf_results" in normalized
    assert "r.full_home_goals >= 0" in normalized
    assert "r.full_away_goals >= 0" in normalized
    assert "WHEN mp.play_type = 'rqspf'" in normalized
    assert "r.rqspf_result" not in normalized
    assert "bound_rq.id = mp.odds_snapshot_id" in normalized
    assert "odds.snapshot_time <= mp.predict_time" in normalized
    assert "COALESCE(bound_rq.handicap, legacy_rq.handicap)" in normalized
    assert "WHEN mp.play_type IN ('zjq', 'total_goals')" in normalized
    assert "LEAST(r.total_goals_result::numeric, 7)" in normalized
    assert "WHEN mp.play_type IN ('bf', 'score')" in normalized
    assert "'other_h'" in normalized and "r.score_result" in normalized
    assert "WHEN mp.play_type IN ('bqc', 'half_full')" in normalized
    assert "r.result_status IN ('final', 'confirmed')" in normalized


def test_backtest_places_only_one_bet_per_match_model_and_play_type() -> None:
    engine = BacktestEngine(
        object(),
        BacktestConfig(signal_strength="all", min_model_prob=0.01),
    )
    rows = [
        _settled_row("3", 0.52, 0.12),
        _settled_row("1", 0.28, 0.08),
        _settled_row("0", 0.20, 0.04),
    ]

    bets = engine._simulate_bets(rows, "2026-07-01", "2026-07-31")

    assert len(bets) == 1
    assert bets[0].option_code == "3"


@pytest.mark.parametrize("confidence", [None, 0.0, 0.8])
def test_backtest_preserves_uncalibrated_confidence(confidence) -> None:
    engine = BacktestEngine(object(), BacktestConfig(signal_strength="all"))
    row = {**_settled_row("3", 0.52, 0.12), "confidence_score": confidence}

    bets = engine._simulate_bets([row], "2026-07-01", "2026-07-31")

    assert len(bets) == 1
    assert bets[0].confidence == confidence
    assert bets[0].stake == 1.0
    assert bets[0].profit == 2.0
    assert engine.compute_metrics(bets)["total_profit"] == 2.0


def test_backtest_missing_uncalibrated_confidence_stays_unknown() -> None:
    engine = BacktestEngine(object(), BacktestConfig(signal_strength="all"))
    row = _settled_row("3", 0.52, 0.12)
    del row["confidence_score"]

    bets = engine._simulate_bets([row], "2026-07-01", "2026-07-31")

    assert bets[0].confidence is None


@pytest.mark.parametrize("bad", [None, -0.1, 1.1, float("nan"), float("inf"), "bad", True])
def test_backtest_skips_unusable_model_probability_without_blocking_other_matches(bad):
    engine = BacktestEngine(object(), BacktestConfig(signal_strength="all"))
    good = _settled_row("3", 0.7, 0.1)
    invalid = {**good, "match_id": 102, "model_probability": bad}
    bets = engine._simulate_bets([invalid, good], "2026-07-01", "2026-07-31")
    assert [bet.match_id for bet in bets] == [101]


@pytest.mark.parametrize("bad", [None, -0.1, 1.1, float("nan"), float("inf"), "bad", True])
def test_backtest_missing_market_keeps_profit_and_quality_without_invented_edge(bad):
    engine = BacktestEngine(object(), BacktestConfig(signal_strength="all"))
    good = _settled_row("3", 0.7, 0.1)
    missing = {**good, "match_id": 102, "market_probability": bad}
    bets = engine._simulate_bets([missing, good], "2026-07-01", "2026-07-31")
    assert len(bets) == 2 and bets[0].market_prob is None
    result = engine.compute_metrics(bets)
    assert result["total_profit"] == 4 and result["brier_score"] == 0.09
    assert result["clv"] is result["probability_edge"] is None


@pytest.mark.parametrize(
    "field,bad",
    [("sp_value", value) for value in (None, 0, 1, -1, float("nan"), float("inf"))]
    + [("ev", value) for value in (None, float("nan"), float("inf"), "bad")],
)
def test_backtest_skips_unusable_odds_or_ev(field, bad):
    engine = BacktestEngine(object(), BacktestConfig(signal_strength="all"))
    row = {**_settled_row("3", 0.7, 0.1), field: bad}
    assert engine._simulate_bets([row], "2026-07-01", "2026-07-31") == []


def test_backtest_preserves_zero_market_probability_and_unknown_confidence():
    engine = BacktestEngine(object(), BacktestConfig(signal_strength="all"))
    row = {
        **_settled_row("3", 1.0, 0.0),
        "market_probability": 0.0,
        "confidence_score": float("nan"),
    }
    bets = engine._simulate_bets([row], "2026-07-01", "2026-07-31")
    assert len(bets) == 1 and bets[0].market_prob == 0
    assert bets[0].confidence is None
    assert engine.compute_metrics(bets)["probability_edge"] == 1.0


def test_drawdown_is_measured_from_a_real_initial_bankroll() -> None:
    bets = [
        BetRecord(1, "2026-07-01", "elo", "3", 0.5, 0.4, 3.0, 1.0, "3", 2.0, 0.1, 0.8),
        BetRecord(2, "2026-07-02", "elo", "3", 0.5, 0.4, 2.0, 1.0, "0", -1.0, 0.1, 0.8),
        BetRecord(3, "2026-07-03", "elo", "3", 0.5, 0.4, 2.0, 1.0, "0", -1.0, 0.1, 0.8),
        BetRecord(4, "2026-07-04", "elo", "3", 0.5, 0.4, 2.0, 1.0, "0", -1.0, 0.1, 0.8),
    ]

    metrics = BacktestEngine.compute_metrics(bets)

    assert metrics["max_drawdown"] == 3.0
    assert metrics["max_drawdown_pct"] == 2.94
    assert metrics["equity_curve"][0]["bankroll"] == 102.0


def test_backtest_config_records_current_methodology_version() -> None:
    config = BacktestConfig(name="versioned-backtest")

    assert config.to_dict()["methodology_version"] == 6


def test_legacy_config_is_upgraded_when_rerun() -> None:
    config = BacktestConfig.from_dict({"name": "legacy-rerun", "methodology_version": 1})

    assert config.to_dict()["methodology_version"] == 6


def test_backtest_run_is_marked_failed_when_execution_crashes() -> None:
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = (42,)

    with (
        patch.object(BacktestEngine, "run", side_effect=RuntimeError("boom")),
        pytest.raises(RuntimeError, match="boom"),
    ):
        run_backtest_from_config(conn, BacktestConfig(name="failure-test"), store=True)

    executed_sql = [" ".join(call.args[0].split()) for call in cursor.execute.call_args_list]
    assert any("SET status = 'failed'" in sql for sql in executed_sql)
    conn.rollback.assert_called_once()


@pytest.mark.parametrize(
    "confidence",
    [None, float("nan"), float("inf"), float("-inf"), -0.1, 1.1, 0.49, True],
)
def test_explicit_confidence_min_rejects_unknown_invalid_or_below_threshold(confidence):
    engine = BacktestEngine(object(), BacktestConfig(signal_strength="all", confidence_min=0.5))
    row = {**_settled_row("3", 0.52, 0.12), "confidence_score": confidence}
    assert engine._simulate_bets([row], "2026-07-01", "2026-07-31") == []


@pytest.mark.parametrize("confidence", [0.5, 0.8, 1.0])
def test_explicit_confidence_min_includes_valid_boundary(confidence):
    engine = BacktestEngine(object(), BacktestConfig(signal_strength="all", confidence_min=0.5))
    row = {**_settled_row("3", 0.52, 0.12), "confidence_score": confidence}
    bets = engine._simulate_bets([row], "2026-07-01", "2026-07-31")
    assert len(bets) == 1
    assert bets[0].confidence == confidence


def test_market_comparison_uses_only_paired_options_and_counts_distinct_matches():
    win = BetRecord(1, "2026-07-01", "elo", "3", 0.8, 0.5, 3.0, 1.0, "3", 2.0, 0.1, 0.8)
    loss = replace(
        win, play_type="rqspf", model_prob=0.4, market_prob=0.0, actual_result="0", profit=-1
    )
    missing = replace(win, match_id=2, model_prob=0.1, market_prob=None)
    metrics = BacktestEngine.compute_metrics([win, loss, missing])
    assert metrics["market_comparison"] == {
        "count": 2,
        "matches": 1,
        "model_brier": 0.1,
        "market_brier": 0.125,
    }
    assert metrics["brier_score"] == 0.3367
    assert BacktestEngine.compute_metrics([missing])["market_comparison"] == {
        "count": 0,
        "matches": 0,
        "model_brier": None,
        "market_brier": None,
    }


def test_segments_keep_missing_market_in_profit_and_separate_spf_options():
    from scripts.backtest_engine import _backtest_segments

    win = BetRecord(
        1, "2026-07-01", "elo", "3", 0.8, 0.5, 2.0, 1.0, "3", 1.0, 0.1, 0.8, league_name=" 英超 "
    )
    loss = replace(
        win, play_type="rqspf", odds=1.99, actual_result="0", profit=-1, market_prob=None
    )
    draw = replace(
        win, match_id=2, league_name=None, odds=3, option_code="1", actual_result="1", profit=2
    )
    groups = _backtest_segments([win, loss, draw])
    assert groups["league"][0] == {
        "key": "英超",
        "n_matches": 1,
        "n_bets": 2,
        "n_hits": 1,
        "roi": 0,
        "count": 1,
        "matches": 1,
        "model_brier": 0.04,
        "market_brier": 0.25,
    }
    assert groups["league"][1]["key"] == "联赛未知"
    assert {r["key"]: r["roi"] for r in groups["odds"]} == {"lt2": -1, "lt3": 1, "gte3": 2}
    assert [(r["key"], r["n_bets"]) for r in groups["option"]] == [("3", 1), ("1", 1)]


def test_segments_use_selected_bets_once_across_overlapping_windows():
    engine = BacktestEngine(MagicMock(), BacktestConfig())
    row = dict(
        match_date="2026-07-01",
        league_name="西甲",
        model_name="elo",
        match_id=1,
        option_code="3",
        actual_result="3",
        sp_value=2.0,
        model_probability=0.6,
        market_probability=0.5,
        ev=0.2,
    )
    window = dict(test_start=row["match_date"], test_end=row["match_date"], window_index=0)
    with (
        patch.object(engine, "load_data", return_value=[row, dict(row, option_code="0", ev=0.1)]),
        patch.object(engine, "_build_windows", return_value=[window, dict(window, window_index=1)]),
    ):
        result = engine.run()
    segments = result["aggregate"]["elo"]["market_comparison"]["segments"]
    assert [(g["key"], g["n_bets"]) for g in segments["league"]] == [("西甲", 1)]
    assert [g["key"] for g in segments["option"]] == ["3"]
    assert "segments" not in result["windows"][0]["model_metrics"]["elo"]["market_comparison"]


def test_option_review_counts_actual_outcomes_even_without_market():
    from scripts.backtest_engine import _backtest_segments

    win = BetRecord(1, "2026-07-01", "elo", "3", 0.8, 0.5, 2.0, 1.0, "3", 1.0, 0.1, 0.8)
    draw = replace(win, match_id=2, model_prob=0.4, actual_result="1", profit=-1, market_prob=None)
    other = replace(win, play_type="rqspf", actual_result="0", profit=-1)
    groups = _backtest_segments([win, draw, other])
    home = groups["option"][0]
    assert home["outcomes"] == {"3": 1, "1": 1, "0": 0}
    assert home["mean_probability"] == 0.6
    assert home["count"] == 1
    assert "outcomes" not in groups["league"][0]
    assert "option" not in _backtest_segments([other])


def test_rolling_counts_exclude_earlier_matches_and_duplicate_options():
    engine = BacktestEngine(MagicMock(), BacktestConfig())
    rows = [
        dict(_settled_row(option, 0.6, 0.2), match_id=day, match_date=f"2026-07-0{day}")
        for day in range(1, 6)
        for option in ("3", "0")
    ]
    window = dict(
        window_index=1,
        train_start="2026-07-02",
        train_end="2026-07-03",
        test_start="2026-07-04",
        test_end="2026-07-05",
    )
    with (
        patch.object(engine, "load_data", return_value=rows),
        patch.object(engine, "_build_windows", return_value=[window]),
    ):
        result = engine.run()["windows"][0]
    assert result["n_train_matches"] == 2
    assert result["n_test_matches"] == 2
    assert result["n_bets"] == 2
