from datetime import datetime
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from scripts.jobs import run_recommendation_candidate as recommendation
from scripts.jobs.run_recommendation_candidate import (
    _build_virtual_recommendation_tickets,
    _load_prediction_feature_quality,
    _load_reusable_ticket_summary,
    _market_allows_pass,
    _market_sp_quality,
    _option_label,
    _prediction_sp_value,
    _select_daily_candidates,
)
from scripts.recommendation_prediction_loader import load_actionable_predictions
from scripts.sporttery_sales import get_sporttery_sales_window


def test_agent_does_not_buy_during_official_rest_time(monkeypatch):
    rest_window = get_sporttery_sales_window(
        datetime(2026, 7, 19, 2, 9, tzinfo=ZoneInfo("Asia/Shanghai"))
    )
    get_db = MagicMock()
    monkeypatch.setattr(recommendation, "get_db", get_db)
    monkeypatch.setattr(
        recommendation,
        "get_sporttery_sales_window",
        lambda: rest_window,
        raising=False,
    )

    assert recommendation._run_impl() == {
        "status": "ok",
        "tickets": 0,
        "quality_status": "not_due",
        "note": rest_window.message,
        "sales_window": rest_window.as_dict(),
    }
    get_db.assert_not_called()


def test_actionable_predictions_are_latest_per_match_model_play_and_option(mock_conn):
    conn, cur = mock_conn
    cur.fetchall.return_value = []

    assert load_actionable_predictions(conn, recommendation.ALL_MODELS) == []

    query = " ".join(cur.execute.call_args.args[0].split())
    assert "FROM model_prediction_latest_rows" not in query
    assert "recommendation_matches AS MATERIALIZED" in query
    assert "FROM recommendation_matches" in query
    assert "FROM canonical_prediction_rows mp" in query
    assert "DISTINCT ON (" in query
    assert "mp.match_id, mp.model_version_id, mp.play_type, mp.option_code" in query
    assert "mp.predict_time < m.kickoff_time" in query
    assert "mp.validation_status = 'valid'" in query
    assert "m.sale_status = 'selling'" in query
    assert "m.sale_stop_time IS NOT NULL" in query
    assert "m.sale_stop_time > timezone('Asia/Shanghai', statement_timestamp())" in query
    assert "m.sale_stop_time IS NULL" in query
    assert "m.raw_json->>'matchStatus' = 'Selling'" in query
    assert "latest_os.raw_json->>'_sporttery_match_id' = m.source_match_id" in query
    assert "model_independent" in query
    assert "m.kickoff_time > timezone('Asia/Shanghai', statement_timestamp())" in query
    assert "SELECT MAX(predict_time)" not in query
    assert "mp.model_probability * latest_os.sp_value - 1" in query
    assert "latest_os.id" in query
    assert "CASE WHEN mp.play_type IN ('spf', 'rqspf') THEN CASE mp.option_code" in query


def test_prediction_sp_value_does_not_treat_kickoff_as_sp():
    row = tuple(range(15)) + (datetime(2026, 7, 11, 3), 1.46, "market_baseline")

    assert _prediction_sp_value(row) == 1.46


def test_daily_selection_uses_model_direction_without_ev_or_risk_rejection() -> None:
    candidates = [
        {
            "match_id": 7,
            "play_type": "spf",
            "option_code": "3",
            "model_probability": 0.52,
            "ev": -0.08,
        },
        {
            "match_id": 7,
            "play_type": "spf",
            "option_code": "1",
            "model_probability": 0.28,
            "ev": 0.15,
        },
        {
            "match_id": 7,
            "play_type": "rqspf",
            "option_code": "0",
            "model_probability": 0.48,
            "ev": 0.04,
        },
    ]

    assert _select_daily_candidates(candidates) == [candidates[2]]


def test_daily_pool_preserves_a_playable_single_when_highest_ev_is_pass_only(
    mock_conn, monkeypatch
):
    conn, cur = mock_conn
    predictions = [
        (
            1,
            7,
            1,
            "rqspf",
            "3",
            0.6,
            0.4,
            0.44,
            None,
            None,
            100,
            5,
            "主队",
            "客队",
            "联赛",
            None,
            2.4,
            "dixon_coles",
            -1,
        ),
        (
            2,
            7,
            1,
            "spf",
            "3",
            0.6,
            0.5,
            0.08,
            None,
            None,
            101,
            5,
            "主队",
            "客队",
            "联赛",
            None,
            1.8,
            "dixon_coles",
            None,
        ),
    ]
    cur.fetchall.side_effect = [
        [(7, "rqspf", False, {"_pool": {"allUp": 1}}), (7, "spf", True, {})],
        [(5, 75)],
    ]
    monkeypatch.setattr(recommendation, "load_actionable_predictions", lambda *_: predictions)

    pool = recommendation.load_recommendation_candidates(conn)
    assert [item["play_type"] for item in pool.candidates] == ["spf"]
    tickets = _build_virtual_recommendation_tickets(
        pool.candidates,
        single_allowed=pool.single_allowed,
        pass_allowed=pool.pass_allowed,
    )
    assert tickets and all(ticket["ticket"]["pass_type"] == "single" for ticket in tickets)


def test_prediction_quality_uses_its_bound_feature_snapshot(mock_conn) -> None:
    conn, cur = mock_conn
    prediction = [None] * 18
    prediction[1] = 7
    prediction[11] = 101
    cur.fetchall.return_value = [(101, 55.0)]

    quality = _load_prediction_feature_quality(conn, [tuple(prediction)])

    query, params = cur.execute.call_args.args
    assert "SELECT id, data_completeness_score" in query
    assert "WHERE id = ANY" in query
    assert params == ([101],)
    assert quality == {101: 55.0}


def test_rqspf_option_label_explains_handicap_outcome():
    assert _option_label("3", "rqspf") == "让胜"
    assert _option_label("1", "rqspf") == "让平"
    assert _option_label("0", "rqspf") == "让负"


def test_sp_quality_isolated_by_match_and_play_type():
    def prediction(play_type, option_code, sp_value):
        row = [None] * 18
        row[1] = 7
        row[3] = play_type
        row[4] = option_code
        row[16] = sp_value
        return tuple(row)

    quality, valid_match_count = _market_sp_quality(
        [
            prediction("spf", "3", 2.10),
            prediction("spf", "1", 3.20),
            prediction("spf", "0", 3.40),
            prediction("zjq", "0", 0),
            prediction("zjq", "1", 6.50),
        ]
    )

    assert quality[(7, "spf")] is True
    assert quality[(7, "zjq")] is False
    assert valid_match_count == 1


def test_only_current_independent_model_tickets_are_reusable(mock_conn):
    conn, cur = mock_conn
    cur.fetchone.return_value = (0, 0)

    assert _load_reusable_ticket_summary(conn, 17) == (0, 0.0)

    query = " ".join(cur.execute.call_args.args[0].split())
    assert "st.budget_plan_id = %(plan_id)s" in query
    assert cur.execute.call_args.args[1]["plan_id"] == 17
    assert "st.ticket_status <> 'invalid'" in query
    assert "mv.is_active IS NOT true" in query
    assert "mp.validation_status <> 'valid'" in query
    assert "model_independent" in query
    assert "JOIN match_feature_snapshots mfs" in query
    assert "mfs.data_completeness_score <" in query
    assert "CASE WHEN st.ticket_type" not in query
    assert "NOT EXISTS" in query
    assert (
        "AND EXISTS ( SELECT 1 FROM simulation_ticket_items sti WHERE sti.ticket_id = st.id )"
    ) in query


def test_virtual_recommendations_spend_the_full_daily_budget_on_sellable_singles():
    candidates = [
        {
            "match_id": 7,
            "play_type": "spf",
            "sp_value": 2.40,
            "ev": 0.20,
            "risk_score": 0.62,
        },
        {
            "match_id": 8,
            "play_type": "rqspf",
            "sp_value": 3.10,
            "ev": 0.18,
            "risk_score": 0.58,
        },
    ]

    tickets = _build_virtual_recommendation_tickets(
        candidates,
        single_allowed={(7, "spf")},
        pass_allowed=set(),
    )

    assert sum(entry["ticket"]["suggested_stake"] for entry in tickets) == 500.0
    assert all(
        entry["ticket"]["strategy_pool"] == "agent_virtual_recommendation" for entry in tickets
    )
    assert all(entry["ticket"]["ticket_type"] == "virtual_recommendation" for entry in tickets)
    assert [entry["ticket"]["multiple"] for entry in tickets] == [50, 50, 50, 50, 50]
    assert [entry["ticket"]["suggested_stake"] for entry in tickets] == [100.0] * 5
    assert all(entry["items"] == [candidates[0]] for entry in tickets)


def test_virtual_recommendations_split_99x_into_two_physical_tickets():
    assert recommendation._stake_chunks(198.0) == [100.0, 98.0]


def test_virtual_recommendations_use_two_match_pass_when_single_is_unavailable():
    candidates = [
        {
            "match_id": 7,
            "play_type": "spf",
            "sp_value": 2.40,
            "ev": 0.20,
            "risk_score": 0.62,
        },
        {
            "match_id": 8,
            "play_type": "rqspf",
            "sp_value": 3.10,
            "ev": 0.18,
            "risk_score": 0.58,
        },
    ]

    tickets = _build_virtual_recommendation_tickets(
        candidates,
        single_allowed=set(),
        pass_allowed={(7, "spf"), (8, "rqspf")},
    )

    assert sum(entry["ticket"]["suggested_stake"] for entry in tickets) == 500.0
    assert all(entry["ticket"]["pass_type"] == "2x1" for entry in tickets)
    assert all([item["match_id"] for item in entry["items"]] == [7, 8] for entry in tickets)


def test_virtual_recommendations_stop_only_without_an_official_bet_route():
    candidates = [
        {"match_id": 7, "play_type": "spf", "sp_value": 2.40, "ev": 0.20},
        {"match_id": 8, "play_type": "rqspf", "sp_value": 3.10, "ev": 0.18},
    ]

    tickets = _build_virtual_recommendation_tickets(
        candidates,
        single_allowed=set(),
        pass_allowed={(7, "spf")},
    )

    assert tickets == []


def test_virtual_recommendations_reject_zero_sp_candidate():
    candidates = [
        {"match_id": 7, "play_type": "zjq", "sp_value": 0, "ev": 0.20},
    ]

    tickets = _build_virtual_recommendation_tickets(
        candidates,
        single_allowed={(7, "zjq")},
        pass_allowed={(7, "zjq")},
    )

    assert tickets == []


def test_market_allows_pass_reads_current_sporttery_capability_fields():
    assert _market_allows_pass({"_pool": {"cbtAllUp": 1, "intAllUp": 0}}) is True
    assert _market_allows_pass({"_pool": {"cbtAllUp": 0, "intAllUp": 0}}) is False
