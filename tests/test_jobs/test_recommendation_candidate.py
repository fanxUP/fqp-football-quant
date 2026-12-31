from datetime import datetime
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from scripts.jobs import run_recommendation_candidate as recommendation
from scripts.jobs.run_recommendation_candidate import (
    _build_virtual_recommendation_tickets,
    _load_prediction_feature_quality,
    _load_reusable_ticket_summary,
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

    predictions[-1] = (*predictions[-1][:17], "fixture_independent", None)
    receipt = {}
    pool = recommendation.load_recommendation_candidates(conn, read_receipt=receipt)
    assert receipt == {
        "prediction_rows": len(predictions),
        "independent_rows": 1,
        "independent_match_ids": [7],
        "value_candidate_ids": [7],
        "single_blocked_candidate_ids": [],
    }
    assert [item["play_type"] for item in pool.candidates] == ["spf"]
    tickets = _build_virtual_recommendation_tickets(pool)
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

    quality = _market_sp_quality(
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


def test_single_unit_stake_does_not_depend_on_pool_size():
    picks = [{"match_id": n, "sp_value": 2.4, "ev": 0.2} for n in range(6)]
    for count in (1, 3, 6):
        tickets = _build_virtual_recommendation_tickets(
            recommendation.CandidatePool("ready", "", picks[:count])
        )
        assert len(tickets) == min(count, 5)
        for n, entry in enumerate(tickets):
            assert entry["items"] == [picks[n]]
            ticket = entry["ticket"]
            assert ticket["strategy_pool"] == "agent_virtual_recommendation"
            assert ticket["ticket_type"] == "virtual_recommendation"
            assert ticket["pass_type"] == "single"
            assert ticket["multiple"] == ticket["bet_count"] == 1
            assert ticket["suggested_stake"] == 2
            assert ticket["estimated_return"] == ticket["max_return"] == 4.8


def test_non_positive_favorite_does_not_promote_long_shot():
    for ev in (-0.1, 0, float("nan"), float("inf")):
        favorite = dict(match_id=1, play_type="spf", model_probability=0.6, ev=ev)
        other = dict(favorite, model_probability=0.2, ev=0.5)
        assert _select_daily_candidates([favorite, other]) == []


def test_bad_odds_or_nonpositive_ev_cannot_be_issued():
    for sp, ev in [(0, 0.2), (2, 0), (2, -0.1)]:
        pool = recommendation.CandidatePool("ready", "", [{"sp_value": sp, "ev": ev}])
        assert not _build_virtual_recommendation_tickets(pool)


def test_match_check_explains_ranking_and_permissions_without_changing_pool(mock_conn, monkeypatch):
    conn, cur = mock_conn
    rows = [
        (
            i,
            i,
            1,
            "spf",
            "3",
            0.6,
            0.5,
            1 - i / 10,
            None,
            None,
            1,
            i,
            "home",
            "away",
            "league",
            None,
            2 if i != 9 else 0,
            "model",
        )
        for i in range(1, 10)
    ]
    monkeypatch.setattr(recommendation, "load_actionable_predictions", lambda *_: rows)
    monkeypatch.setattr(
        recommendation,
        "_load_prediction_feature_quality",
        lambda *_: {i: 29 if i == 8 else 30 for i in range(1, 10)},
    )
    cur.fetchall.return_value = [
        (i, "spf", i <= 6, {"_pool": {"allUp": i == 7}}) for i in range(1, 10)
    ]
    monkeypatch.setattr(recommendation, "archive_missing_predictions", lambda *_: None)
    load = recommendation.load_recommendation_candidates
    receipt = {}
    saved = {}
    original = load(conn, read_receipt=receipt, archive=saved)
    assert 7 in receipt["value_candidate_ids"]
    assert not saved[7]["valuePick"]["single_allowed"] and not saved[7].get("pick")
    assert any(x["match_id"] == 7 for x in original.value_candidates)
    assert all(x["match_id"] != 7 for x in original.candidates)
    assert receipt["single_blocked_candidate_ids"] == [7]
    for match_id, reason in [
        (1, "会选中本场"),
        (6, "排在名额之外"),
        (7, "不支持单关"),
        (8, "29 分"),
        (9, "赔率缺失"),
        (10, "无法确定"),
    ]:
        pool = load(conn, explain_match_id=match_id)
        assert pool.candidates == original.candidates
        assert reason in pool.match_check
    cur.fetchall.return_value = [(7, "spf", False, {"_pool": {"allUp": True}})]
    cur.fetchall.return_value = [(i, "spf", False, {"_pool": {"allUp": True}}) for i in range(1, 4)]
    assert load(conn).status == "insufficient_conditions"
    assert not load(conn).candidates
    cur.fetchall.return_value = [(1, "spf", True)]
    for ev in (0, -0.2):
        rows[0] = (*rows[0][:7], ev, *rows[0][8:])
        archive = {}
        pool = load(conn, explain_match_id=1, archive=archive)
        assert pool.status == "insufficient_conditions" and not pool.candidates
        assert archive[1]["reasonCode"] == "ev"
        assert archive[1]["reason"] == pool.match_check
    cur.fetchall.return_value = [(1, "spf", False)]
    archive = {}
    pool = load(conn, explain_match_id=1, read_receipt=receipt, archive=archive)
    assert archive[1]["reasonCode"] == "ev"
    assert "即使允许单关" in pool.match_check
    assert receipt["single_blocked_candidate_ids"] == []
    assert not pool.candidates


def test_archived_exclusions_use_only_observed_inputs():
    from scripts.recommendation_prediction_loader import missing_reason

    for opened, quoted, sources, early, code in [
        (False, False, None, False, "closed"),
        (True, False, ["baseline"], False, "odds"),
        (True, True, None, True, "early"),
        (True, True, [], False, "missing"),
        (True, True, ["baseline"], False, "baseline"),
        (True, True, ["baseline", "derived"], False, "non_independent"),
        (True, True, ["independent"], False, "ineligible"),
        (True, True, ["unknown"], False, "unknown"),
    ]:
        assert missing_reason(opened, quoted, sources, early)[0] == code


def test_live_and_saved_explanations_agree_without_changing_pool(monkeypatch):
    monkeypatch.setattr(recommendation, "load_actionable_predictions", lambda *_: [])
    monkeypatch.setattr(recommendation, "has_sellable_recommendation_markets", lambda *_: True)

    def capture(conn, archive, included):
        archive[20] = {"reason": "仅有市场基线，没有独立判断。"}

    monkeypatch.setattr(recommendation, "archive_missing_predictions", capture)
    archive = {}
    saved = recommendation.load_recommendation_candidates(None, archive=archive)
    live = recommendation.load_recommendation_candidates(None, explain_match_id=20)
    assert live.match_check == archive[20]["reason"]
    assert live.status == saved.status == "waiting_prediction"
    assert not live.candidates and not saved.candidates
