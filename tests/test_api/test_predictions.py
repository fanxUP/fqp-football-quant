"""Integration tests for predictions and tickets endpoints."""

from __future__ import annotations

from datetime import UTC, date, datetime
from unittest.mock import MagicMock, patch

import pytest

from scripts.business_time import business_now


class TestPredictionsEndpoint:
    def test_fixture_evaluation_reads_existing_projection_only(self, client, tmp_path):
        import json

        projection = {"matches": 3, "stages": {"提前": {"n": 3}}}
        (tmp_path / "evaluation.json").write_text(json.dumps(projection), encoding="utf-8")
        with patch("scripts.fixture_archive.ROOT", tmp_path):
            response = client.get("/api/fixture-reports/evaluation")

        assert response.status_code == 200
        assert response.json() == projection

    def test_fixture_evaluation_returns_null_when_no_projection_exists(self, client, tmp_path):
        with patch("scripts.fixture_archive.ROOT", tmp_path):
            response = client.get("/api/fixture-reports/evaluation")

        assert response.status_code == 200
        assert response.json() is None

    def test_live_recommendations_remain_visible_during_official_rest_time(self, client):
        closed_window = MagicMock(is_open=False)
        closed_window.as_dict.return_value = {
            "is_open": False,
            "message": "官方竞彩休市中，今日 11:00 恢复开售",
        }

        with (
            patch(
                "apps.backend.src.routers.predictions.get_sporttery_sales_window",
                return_value=closed_window,
            ),
            patch("apps.backend.src.routers.predictions.get_db") as get_db,
        ):
            get_db.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value.fetchall.return_value = []
            response = client.get("/api/recommendations/live")

        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "recommendations": [],
            "total": 0,
            "sales_window": {
                "is_open": False,
                "message": "官方竞彩休市中，今日 11:00 恢复开售",
            },
        }
        get_db.assert_called_once()

    def test_live_recommendations_require_actionable_official_evidence(self, client):
        open_window = MagicMock(is_open=True)
        open_window.as_dict.return_value = {"is_open": True}
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = []

        with (
            patch(
                "apps.backend.src.routers.predictions.get_sporttery_sales_window",
                return_value=open_window,
            ),
            patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn),
        ):
            resp = client.get("/api/recommendations/live")

        assert resp.status_code == 200
        sql = mock_cur.execute.call_args.args[0]
        assert "m.sale_status = 'selling'" in sql
        assert "m.kickoff_time > timezone('Asia/Shanghai', statement_timestamp())" in sql
        assert "mp.predict_time < m.kickoff_time" in sql
        assert "m.sale_stop_time > timezone('Asia/Shanghai', statement_timestamp())" in sql
        assert mock_cur.execute.call_args.args[1]["sales_open"] is True
        assert "mp.odds_snapshot_id IS NOT NULL" in sql
        assert "mp.feature_snapshot_id IS NOT NULL" in sql
        assert "mp.validation_status = 'valid'" in sql
        assert "model_independent" in sql
        # A released ticket is immutable decision evidence. Retraining may
        # supersede its model version, but must not make the ticket disappear.
        assert "mv.is_active = true" not in sql
        assert "simulation_tickets" in sql
        assert "simulation_ticket_items" in sql
        assert "current_odds.sp_value" in sql
        assert "AS market_probability" in sql
        assert "official_markets" in sql
        assert "observation_fallback" not in sql
        assert "st.ticket_type = 'training_observation'" not in sql
        assert "LEFT(COALESCE(st.strategy_pool, ''), 15)" not in sql
        normalized = " ".join(sql.split())
        assert "st.created_at >= timezone('UTC'," in normalized
        assert "st.created_at < timezone('UTC'," in normalized
        assert "timezone('Asia/Shanghai', statement_timestamp())::date + 1" in normalized
        assert "st.ticket_status IN ('generated', 'activated', 'purchased')" in normalized
        assert "CASE WHEN sti.play_type IN ('spf', 'rqspf') THEN CASE sti.option_code" in normalized

    def test_live_recommendation_exposes_current_official_sp_separately_from_fair_odds(
        self, client
    ):
        open_window = MagicMock(is_open=True)
        open_window.as_dict.return_value = {"is_open": True}
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [
            (
                91,
                26257,
                "spf",
                "3",
                0.5119,
                0.1405,
                1.9537,
                2.2247,
                0.4792,
                datetime(2026, 7, 22, 12, 15),
                "elo_rating",
                "沙佩科恩斯",
                "弗拉门戈",
                "巴西甲级联赛",
                datetime(2026, 7, 23, 8, 30),
                "scheduled",
                None,
                "周三207",
                6.30,
                datetime(2026, 7, 22, 12, 20),
                92.0,
                "agent_value",
                "medium",
            )
        ]

        with (
            patch(
                "apps.backend.src.routers.predictions.get_sporttery_sales_window",
                return_value=open_window,
            ),
            patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn),
        ):
            response = client.get("/api/recommendations/live")

        recommendation = response.json()["recommendations"][0]
        assert recommendation["sp_value"] == 6.3
        assert recommendation["fair_odds"] == 1.95
        assert recommendation["ev"] == 2.2247
        assert recommendation["break_even_probability"] == 0.1587
        assert recommendation["market_edge"] == 0.3714
        assert recommendation["data_completeness"] == 92.0
        assert recommendation["model_independent"] is True
        assert recommendation["strategy_pool"] == "agent_value"
        assert recommendation["risk_level"] == "medium"

    def test_returns_empty_when_no_predictions(self, client):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = []
        summary = {
            "total": 0,
            "positive_ev_count": 0,
            "avg_confidence": None,
            "model_count": 0,
            "latest_predict_time": None,
        }
        meta = {"status": "ok", "data_as_of": "2026-11-03T00:00:00+00:00", "is_stale": False}

        with (
            patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn),
            patch(
                "apps.backend.src.routers.predictions.get_prediction_summary_snapshot",
                return_value={"summary": summary, "meta": meta},
            ),
        ):
            resp = client.get("/api/predictions?limit=10")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 0
        assert data["predictions"] == []
        assert data["summary"] == {
            "total": 0,
            "positive_ev_count": 0,
            "avg_confidence": None,
            "model_count": 0,
            "latest_predict_time": None,
        }
        assert data["summary_meta"] == meta
        sql = mock_cur.execute.call_args.args[0]
        assert "recent_seed AS MATERIALIZED" in sql
        assert "mp.predict_time < m.kickoff_time" in sql
        assert "mp.validation_status = 'valid'" in sql

    def test_summary_only_skips_recent_list_query(self, client):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        summary = {
            "total": 4187,
            "positive_ev_count": 1632,
            "avg_confidence": 0.714,
            "model_count": 19,
            "latest_predict_time": "2025-01-01T10:00:00",
        }
        meta = {"status": "stale", "data_as_of": "2025-01-01T10:00:00+00:00", "is_stale": True}

        with (
            patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn),
            patch(
                "apps.backend.src.routers.predictions.get_prediction_summary_snapshot",
                return_value={"summary": summary, "meta": meta},
            ) as read_snapshot,
        ):
            response = client.get(
                "/api/predictions?limit=1&include_summary=false&summary_only=true"
            )

        assert response.status_code == 200
        data = response.json()
        assert data["predictions"] == []
        assert data["total"] == 4187
        assert data["summary"]["positive_ev_count"] == 1632
        assert data["summary_meta"] == meta
        assert mock_cur.execute.call_args_list[0].args == ("SET LOCAL jit = off",)
        assert len(mock_cur.execute.call_args_list) == 1
        read_snapshot.assert_called_once_with(mock_conn)
        mock_cur.fetchall.assert_not_called()

    def test_global_summary_only_reads_snapshot_instead_of_history_aggregate(self, client):
        summary = {
            "total": 4187,
            "positive_ev_count": 1632,
            "avg_confidence": 0.714,
            "model_count": 19,
            "latest_predict_time": "2026-11-03T10:45:00+00:00",
        }
        meta = {
            "status": "ok",
            "data_as_of": "2026-11-03T11:00:00+00:00",
            "last_success_at": "2026-11-03T11:00:02+00:00",
            "last_attempt_at": "2026-11-03T11:00:02+00:00",
            "age_seconds": 12,
            "stale_after_seconds": 2700,
            "is_stale": False,
        }
        mock_conn = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = MagicMock()

        with (
            patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn),
            patch(
                "apps.backend.src.routers.predictions.get_prediction_summary_snapshot",
                return_value={"summary": summary, "meta": meta},
            ) as read_snapshot,
        ):
            response = client.get("/api/predictions?summary_only=true")

        assert response.status_code == 200
        assert response.json()["total"] == summary["total"]
        assert response.json()["summary"] == summary
        assert response.json()["summary_meta"] == meta
        read_snapshot.assert_called_once_with(mock_conn)
        assert mock_conn.cursor.return_value.__enter__.return_value.execute.call_count == 1

    def test_match_scoped_summary_remains_live_and_does_not_read_global_snapshot(self, client):
        summary = {
            "total": 3,
            "positive_ev_count": 2,
            "avg_confidence": 0.6,
            "model_count": 1,
            "latest_predict_time": "2026-11-03T10:45:00+00:00",
        }
        mock_conn = MagicMock()
        mock_conn.__enter__.return_value = mock_conn

        with (
            patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn),
            patch(
                "apps.backend.src.routers.predictions.get_prediction_summary_snapshot",
                side_effect=AssertionError("match-scoped summary must not read the global cache"),
            ),
            patch(
                "apps.backend.src.routers.predictions._read_prediction_summary",
                return_value=summary,
            ) as read_live,
        ):
            response = client.get("/api/predictions?match_id=42&summary_only=true")

        assert response.status_code == 200
        assert response.json()["summary"] == summary
        assert response.json()["total"] == summary["total"]
        assert response.json()["summary_meta"]["status"] == "live"
        query_ctes, params = read_live.call_args.args[1:]
        assert "p.match_id = %(match_id)s" in query_ctes
        assert params == {"match_id": 42, "limit": 20}

    def test_global_list_uses_snapshot_and_keeps_request_query_recent_scoped(self, client):
        mock_conn = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        cur = mock_conn.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = []
        summary = {
            "total": 2,
            "positive_ev_count": 1,
            "avg_confidence": 0.5,
            "model_count": 1,
            "latest_predict_time": "2026-11-03T10:45:00+00:00",
        }
        meta = {"status": "stale", "data_as_of": "2026-11-03T09:00:00+00:00", "is_stale": True}

        with (
            patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn),
            patch(
                "apps.backend.src.routers.predictions.get_prediction_summary_snapshot",
                return_value={"summary": summary, "meta": meta},
            ) as read_snapshot,
        ):
            response = client.get("/api/predictions?limit=20")

        assert response.status_code == 200
        assert response.json()["summary"] == summary
        assert response.json()["summary_meta"] == meta
        read_snapshot.assert_called_once_with(mock_conn)
        query = cur.execute.call_args_list[-1].args[0]
        assert "COUNT(*) FILTER (WHERE mp.ev > 0)" not in query

    def test_returns_predictions_with_expected_fields(self, client):
        # Columns: id, match_id, predict_time, model_name, play_type, option_code,
        #          raw_model_probability, model_probability, market_probability, fair_odds, ev, confidence_score,
        #          home_team_name, away_team_name
        now = datetime(2025, 1, 1, 10, 0, 0)
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [
            (
                1,
                101,
                now,
                "xgboost_v2",
                "SPF",
                "胜",
                0.40,
                0.45,
                0.42,
                2.22,
                0.05,
                0.85,
                "曼联",
                "利物浦",
                *([None] * 10),
            ),
        ]
        summary = {
            "total": 4187,
            "positive_ev_count": 1632,
            "avg_confidence": 0.714,
            "model_count": 19,
            "latest_predict_time": now.isoformat(),
        }
        meta = {"status": "ok", "data_as_of": now.isoformat(), "is_stale": False}

        with (
            patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn),
            patch(
                "apps.backend.src.routers.predictions.get_prediction_summary_snapshot",
                return_value={"summary": summary, "meta": meta},
            ),
        ):
            resp = client.get("/api/predictions?limit=10")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 4187
        assert data["summary"]["positive_ev_count"] == 1632
        assert data["summary"]["avg_confidence"] == 0.714
        assert data["summary"]["model_count"] == 19
        assert data["summary_meta"] == meta
        p = data["predictions"][0]
        assert p["match_id"] == 101
        assert p["model_name"] == "xgboost_v2"
        assert p["raw_model_probability"] == 0.4
        assert p["model_probability"] == 0.45
        assert p["feature_adjusted"] is True
        assert p["ev"] == 0.05
        assert p["home_team"] == "曼联"

    def test_prediction_rows_expose_their_exact_run_aware_group_id(self, client):
        from uuid import uuid4

        group_id = uuid4()
        now = datetime(2025, 1, 1, 10, 0, 0)
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [
            (
                7,
                101,
                now,
                "maher_poisson",
                "spf",
                "3",
                0.4,
                0.4,
                0.42,
                2.5,
                -0.05,
                0.8,
                "甲队",
                "乙队",
                9,
                "v2",
                "statistical",
                "maher/v2",
                81,
                now,
                "legacy/v1",
                {"rest": True},
                91,
                now,
                group_id,
            ),
        ]
        mock_cur.fetchone.return_value = (1, 0, 0.8, 1, now)

        with (
            patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn),
            patch(
                "apps.backend.src.routers.predictions.get_prediction_summary_snapshot",
                return_value={"summary": None, "meta": {"status": "pending"}},
            ),
        ):
            response = client.get("/api/predictions?limit=1")

        assert response.status_code == 200
        evidence = response.json()["predictions"][0]["research_evidence"]
        assert evidence["prediction_group_id"] == str(group_id)
        query = mock_cur.execute.call_args_list[1].args[0]
        assert "model_prediction_group_options" in query
        assert "prediction_id = mp.id" in query

    def test_prediction_group_context_endpoint_returns_only_verified_header(self, client):
        from uuid import uuid4

        group_id = uuid4()
        run_id = uuid4()
        feature_context = {"schema_version": "prediction-feature-context/v1"}
        group = {
            "status": "complete",
            "group_id": group_id,
            "run_id": run_id,
            "match_id": 101,
            "model_version_id": 9,
            "play_type": "spf",
            "predict_time": datetime(2025, 1, 1, 10, 0, 0),
            "feature_context": feature_context,
        }
        mock_conn = MagicMock()
        mock_conn.__enter__.return_value = mock_conn

        with (
            patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn),
            patch(
                "apps.backend.src.routers.predictions.load_prediction_group_by_id",
                return_value=group,
            ) as load_group,
        ):
            response = client.get(f"/api/models/prediction-groups/{group_id}/feature-context")

        assert response.status_code == 200
        assert response.json() == {
            "group_id": str(group_id),
            "run_id": str(run_id),
            "match_id": 101,
            "model_version_id": 9,
            "play_type": "spf",
            "predict_time": "2025-01-01T10:00:00",
            "context_status": "recorded",
            "feature_context": feature_context,
        }
        load_group.assert_called_once_with(mock_conn, group_id=group_id)

    def test_prediction_group_context_endpoint_reports_missing_manifest_context(self, client):
        from uuid import uuid4

        group_id = uuid4()
        group = {
            "status": "complete",
            "group_id": group_id,
            "run_id": uuid4(),
            "match_id": 101,
            "model_version_id": 9,
            "play_type": "spf",
            "predict_time": datetime(2025, 1, 1, 10, 0, 0),
        }
        mock_conn = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        with (
            patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn),
            patch(
                "apps.backend.src.routers.predictions.load_prediction_group_by_id",
                return_value=group,
            ),
        ):
            response = client.get(f"/api/models/prediction-groups/{group_id}/feature-context")

        assert response.status_code == 200
        assert response.json()["context_status"] == "not_recorded"
        assert response.json()["feature_context"] is None

    def test_handles_null_probabilities(self, client):
        now = datetime(2025, 1, 1, 10, 0, 0)
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [
            (
                1,
                101,
                now,
                "poisson_v1",
                "SPF",
                "胜",
                None,
                None,
                None,
                None,
                None,
                None,
                "曼联",
                "利物浦",
                *([None] * 10),
            ),
        ]
        mock_cur.fetchone.return_value = (1, 0, None, 1, now)

        with (
            patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn),
            patch(
                "apps.backend.src.routers.predictions.get_prediction_summary_snapshot",
                return_value={"summary": None, "meta": {"status": "pending"}},
            ),
        ):
            resp = client.get("/api/predictions?limit=10")
        assert resp.status_code == 200
        p = resp.json()["predictions"][0]
        assert p["model_probability"] is None
        assert p["ev"] is None


class TestModelVersionsEndpoint:
    def test_returns_training_date_range_from_current_schema(self, client):
        now = datetime(2026, 7, 22, 14, 41, 37)
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [
            (
                9,
                "maher_poisson",
                "mle-20260722T144137727716",
                {"n_matches": 4852},
                date(2023, 3, 23),
                date(2026, 7, 21),
                True,
                now,
            )
        ]

        with patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn):
            response = client.get("/api/models/versions")

        assert response.status_code == 200
        sql = mock_cur.execute.call_args.args[0]
        assert "training_start_date" in sql
        assert "training_end_date" in sql
        assert "training_window_start" not in sql
        version = response.json()["versions"][0]
        assert version["training_start_date"] == "2023-03-23"
        assert version["training_end_date"] == "2026-07-21"
        # Keep the original response names compatible with older clients.
        assert version["training_window_start"] == "2023-03-23"
        assert version["training_window_end"] == "2026-07-21"


class TestPredictionModelOverviewEndpoint:
    def test_returns_current_runtime_state_for_each_supported_prediction_model(self, client):
        now = datetime(2026, 8, 9, 6, 30)
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [
            (
                "market_baseline",
                1,
                "1.0.0",
                True,
                date(2026, 7, 1),
                None,
                now,
                18,
                now,
                "temperature_scaling_v1",
                240,
                1.024,
                1.001,
                1.15,
                date(2026, 8, 8),
            ),
            (
                "elo_rating",
                4,
                "1.0.0",
                True,
                None,
                None,
                now,
                16,
                now,
                None,
                None,
                None,
                None,
                None,
                None,
            ),
        ]

        with patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn):
            response = client.get("/api/models/overview")

        assert response.status_code == 200
        data = response.json()
        assert data["catalogVersion"] == "2026-12-15"
        assert data["total"] == 8
        assert [item["code"] for item in data["models"]] == [
            "market_baseline",
            "elo_rating",
            "maher_poisson",
            "dixon_coles",
            "glicko2_rating",
            "bivariate_poisson",
            "bayesian_form",
            "negative_binomial_shadow",
        ]
        assert data["models"][0] == {
            "code": "market_baseline",
            "isActive": True,
            "version": "1.0.0",
            "versionCreatedAt": "2026-08-09T06:30:00",
            "trainingStartDate": "2026-07-01",
            "trainingEndDate": None,
            "validPredictionMatchCount": 18,
            "latestPredictionAt": "2026-08-09T06:30:00",
            "calibration": {
                "methodName": "temperature_scaling_v1",
                "sampleCount": 240,
                "logLossBefore": 1.024,
                "logLossAfter": 1.001,
                "temperature": 1.15,
                "trainingEndDate": "2026-08-08",
                "rolloutMode": "shadow",
            },
            "metadata": {
                "title": {"zh-CN": "市场赔率基准", "en": "Market odds baseline"},
                "summary": {
                    "zh-CN": "把体彩官方赔率换算为市场隐含胜平负概率。",
                    "en": "Converts official Sporttery odds into implied 1X2 probabilities.",
                },
                "output": {
                    "zh-CN": "胜平负及市场派生概率。",
                    "en": "1X2 and market-derived probabilities.",
                },
                "cadence": {
                    "zh-CN": "随官方赔率快照更新。",
                    "en": "Updates with official odds snapshots.",
                },
                "condition": {
                    "zh-CN": "需要完整、在售的官方赔率。",
                    "en": "Requires complete official odds on sale.",
                },
                "role": {
                    "zh-CN": "市场参照，不作为独立信号。",
                    "en": "Market reference, not an independent signal.",
                },
                "stage": "baseline",
            },
        }
        assert data["models"][2]["isActive"] is False
        assert data["models"][2]["validPredictionMatchCount"] == 0
        assert data["models"][2]["calibration"] is None


class TestCalibrationProfilesEndpoint:
    def test_returns_read_only_history_and_manual_review_gate(self, client):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [
            (
                "market_baseline",
                "spf",
                "temperature_scaling_v1",
                "temperature-20260809T234200",
                {"temperature": 1.15},
                320,
                1.04,
                1.02,
                date(2026, 8, 9),
                True,
                datetime(2026, 8, 9, 23, 42),
            ),
        ]

        with patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn):
            response = client.get("/api/models/calibration-profiles?limit=6")

        assert response.status_code == 200
        data = response.json()
        assert data["policy"]["affectsDecisionPath"] is False
        assert data["profiles"][0]["review"]["status"] == "ready_for_manual_review"
        assert data["profiles"][0]["temperature"] == 1.15
        assert data["trends"][0]["modelCode"] == "market_baseline"
        assert data["trends"][0]["status"] == "insufficient_history"
        assert data["trends"][0]["comparison"]["status"] == "insufficient_history"
        assert data["trends"][0]["affectsDecisionPath"] is False
        sql = mock_cur.execute.call_args.args[0]
        assert "probability_calibration_profiles" in sql
        assert "LIMIT %s" in sql


@pytest.fixture
def beijing_request_day(monkeypatch):
    # UTC is still November 24 while today's requests belong to November 25.
    monkeypatch.setenv("FQP_TIMEZONE", "Asia/Shanghai")
    now = business_now(datetime(2026, 11, 24, 16, 5, tzinfo=UTC))
    monkeypatch.setattr("scripts.business_time.business_now", lambda value=None: now)
    monkeypatch.setattr("scripts.sporttery_sales.business_now", lambda value=None: now)
    return now.date()


class TestDatedEndpoints:
    @pytest.mark.parametrize("target", ["2026-11-24", "2026-11-26"])
    def test_post_rejects_other_dates_without_invoking_jobs(
        self, client, beijing_request_day, target
    ):
        with (
            patch(
                "scripts.jobs.run_model_prediction.run", return_value={}
            ) as unrestricted_prediction,
            patch("scripts.jobs.run_model_prediction.run_due", return_value={}) as due_prediction,
            patch(
                "scripts.jobs.run_recommendation_candidate.run", return_value={}
            ) as recommendation,
        ):
            prediction = client.post(f"/api/models/predict/date/{target}?dry_run=false")
            generation = client.post(f"/api/recommendations/generate?date={target}&dry_run=false")

        assert prediction.status_code == generation.status_code == 422
        for job in (unrestricted_prediction, due_prediction, recommendation):
            job.assert_not_called()

    @pytest.mark.parametrize("target", ["2026-11-31", "2026-11-25T00:00:00"])
    def test_dated_routes_validate_calendar_and_format(self, client, beijing_request_day, target):
        with patch("apps.backend.src.routers.predictions.get_db") as get_db:
            assert client.post(f"/api/models/predict/date/{target}").status_code == 422
            assert client.post(f"/api/recommendations/generate?date={target}").status_code == 422
            assert client.get(f"/api/recommendations/daily?date={target}").status_code == 422
        get_db.assert_not_called()

    def test_prediction_runs_only_the_requested_days_due_schedule(
        self, client, beijing_request_day
    ):
        with (
            patch("scripts.jobs.run_model_prediction.run", return_value={}) as unrestricted,
            patch(
                "scripts.jobs.run_model_prediction.run_due",
                return_value={"status": "ok", "predictions": 0, "due": 0},
            ) as due,
        ):
            url = f"/api/v1/models/predict/date/{beijing_request_day}"
            assert client.post(url).json() == {"status": "dry_run", "date": "2026-11-25"}
            due.assert_not_called()
            response = client.post(url, params={"dry_run": "false"})

        assert response.json() == {"status": "ok", "predictions": 0, "due": 0, "date": "2026-11-25"}
        due.assert_called_once_with(fixture_date=beijing_request_day)
        unrestricted.assert_not_called()

    def test_generation_defaults_to_beijing_today_and_uses_the_same_sales_window(
        self, client, beijing_request_day
    ):
        with patch(
            "scripts.jobs.run_recommendation_candidate.run",
            return_value={"status": "ok", "tickets": 0},
        ) as run:
            url = "/api/recommendations/generate"
            assert client.post(url).json() == {"status": "dry_run", "date": "2026-11-25"}
            run.assert_not_called()
            response = client.post(
                url, params={"dry_run": "false", "date": str(beijing_request_day)}
            )

        assert response.json() == {"status": "ok", "tickets": 0, "date": "2026-11-25"}
        run.assert_called_once()
        assert run.call_args.kwargs["dry_run"] is False
        assert run.call_args.kwargs["sales_window"].current_time.date() == beijing_request_day


class TestTicketsEndpoint:
    def test_returns_empty_when_no_tickets(self, client):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [(None,) * 10 + (0,)]

        with patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn):
            resp = client.get("/api/tickets?limit=10")
        assert resp.status_code == 200
        data = resp.json()
        assert data == {"tickets": [], "total": 0}

    def test_returns_tickets_with_status(self, client):
        # Columns: id, strategy_pool, pass_type, suggested_stake, estimated_return,
        #          expected_value, risk_level, ticket_status, created_at, item_count, total
        now = datetime(2025, 1, 1, 10, 0, 0)
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [
            (1, "conservative", "单关", 100.0, 250.0, 0.15, "low", "generated", now, 3, 23),
        ]

        with patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn):
            resp = client.get("/api/tickets?limit=10")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["tickets"]) == 1
        assert data["total"] == 23
        t = data["tickets"][0]
        assert t["strategy_pool"] == "conservative"
        assert t["status"] == "generated"
        assert t["risk_level"] == "low"
        assert t["suggested_stake"] == 100.0
        assert t["item_count"] == 3

    def test_handles_null_expected_return(self, client):
        now = datetime(2025, 1, 1, 10, 0, 0)
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [
            (1, "aggressive", "2串1", 50.0, None, None, "high", "generated", now, 2, 1),
        ]

        with patch("apps.backend.src.routers.predictions.get_db", return_value=mock_conn):
            resp = client.get("/api/tickets?limit=10")
        assert resp.status_code == 200
        t = resp.json()["tickets"][0]
        assert t["estimated_return"] is None
        assert t["suggested_stake"] == 50.0
