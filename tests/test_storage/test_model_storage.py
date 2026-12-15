"""Unit tests for model_storage.py — model predictions, committee votes, simulation tickets."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from scripts.model_storage import (
    store_model_prediction,
    store_simulation_ticket,
)


def _mock_conn(fetchone=None, rowcount=1):
    """Create a mock connection that supports `with conn.cursor() as cur:`."""
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_cur.fetchone.return_value = fetchone
    mock_cur.rowcount = rowcount
    return mock_conn, mock_cur


class TestStoreModelPrediction:
    def test_inserts_and_returns_id(self):
        mock_conn, mock_cur = _mock_conn(fetchone=[42])

        pred = {
            "match_id": 101,
            "model_version_id": 5,
            "odds_snapshot_id": 8,
            "feature_snapshot_id": 9,
            "play_type": "SPF",
            "option_code": "胜",
            "model_probability": 0.45,
            "market_probability": 0.42,
            "break_even_probability": 0.40,
            "market_edge": 0.03,
            "breakeven_edge": 0.05,
            "ev": 0.125,
            "validation_status": "valid",
            "validation_errors": [],
            "calculation_version": "market_metrics_v2",
        }
        result = store_model_prediction(mock_conn, pred)
        assert result == 42
        call_args = mock_cur.execute.call_args[0][1]
        assert call_args["feature_snapshot_id"] == 9
        assert call_args["raw_model_probability"] == 0.45
        mock_cur.execute.assert_called_once()
        mock_conn.commit.assert_called_once()

    def test_handles_json_uncertainty_reason(self):
        mock_conn, mock_cur = _mock_conn(fetchone=[1])

        pred = {
            "match_id": 101,
            "model_version_id": 5,
            "play_type": "SPF",
            "option_code": "胜",
            "uncertainty_reason": {"missing_features": ["weather"]},
            "validation_status": "invalid",
            "validation_errors": ["TEST_INVALID"],
            "calculation_version": "market_metrics_v2",
        }
        result = store_model_prediction(mock_conn, pred)
        assert result == 1
        # uncertainty_reason should be JSON-serialized
        call_args = mock_cur.execute.call_args[0][1]
        assert "uncertainty_reason" in call_args

    def test_returns_none_when_no_row_returned(self):
        mock_conn, mock_cur = _mock_conn(fetchone=None)

        pred = {
            "match_id": 101,
            "model_version_id": 5,
            "play_type": "SPF",
            "option_code": "胜",
            "validation_status": "invalid",
            "validation_errors": ["TEST_INVALID"],
            "calculation_version": "market_metrics_v2",
        }
        result = store_model_prediction(mock_conn, pred)
        assert result is None

    def test_rejects_implicit_or_legacy_validation(self):
        mock_conn, _ = _mock_conn()
        base = {"match_id": 101, "model_version_id": 5, "play_type": "SPF", "option_code": "胜"}

        with pytest.raises(ValueError, match="必须显式声明"):
            store_model_prediction(mock_conn, base)

        with pytest.raises(ValueError, match="legacy"):
            store_model_prediction(
                mock_conn,
                {**base, "validation_status": "invalid", "calculation_version": "legacy"},
            )

    def test_rejects_valid_prediction_without_evidence(self):
        mock_conn, _ = _mock_conn()
        with pytest.raises(ValueError, match="缺少必要证据"):
            store_model_prediction(
                mock_conn,
                {
                    "match_id": 101,
                    "model_version_id": 5,
                    "play_type": "SPF",
                    "option_code": "胜",
                    "validation_status": "valid",
                    "calculation_version": "market_metrics_v2",
                },
            )


class TestStoreSimulationTicket:
    ticket = {"multiple": 50, "rule_metadata": {}}
    item = {"odds_snapshot_id": 11, "odds_source": "official", "feature_snapshot_id": 88}

    @pytest.mark.parametrize(
        "multiple,items",
        [(99, [item]), (1, []), (1, [{}]), (1, [dict(item, odds_source="synthetic_model")])],
    )
    def test_refuses_invalid_ticket_before_writing(self, multiple, items):
        conn, cur = _mock_conn()
        with pytest.raises(ValueError):
            store_simulation_ticket(
                conn, dict(self.ticket, multiple=multiple), items, budget_plan_id=7
            )
        cur.execute.assert_not_called()

    def test_uses_locked_plan_and_caller_transaction(self):
        conn, cur = _mock_conn([100])
        assert store_simulation_ticket(conn, self.ticket, [self.item] * 2, budget_plan_id=7) == 100
        assert cur.execute.call_count == 3
        assert cur.execute.call_args_list[0].args[1]["budget_plan_id"] == 7
        assert cur.execute.call_args.args[1] == dict(self.item, ticket_id=100)
        conn.commit.assert_not_called()

    def test_missing_ticket_id_aborts_batch(self):
        conn, cur = _mock_conn()
        with pytest.raises(RuntimeError):
            store_simulation_ticket(conn, self.ticket, [self.item], budget_plan_id=7)
        assert cur.execute.call_count == 1
        conn.commit.assert_not_called()
