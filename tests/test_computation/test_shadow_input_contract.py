"""Fixed-sample model input compatibility; no application DB or provider calls."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import joblib
import numpy as np
import pytest

from scripts import feature_importance
from scripts.feature_schema import CURRENT_SNAPSHOT_VERSION, FEATURE_COLUMNS, FEATURE_SCHEMA_VERSION

COLUMNS = ("home_lineup_confirmed", "home_team_market_value", "rest_days_diff")


def parameters():
    return {
        "rollout_mode": "shadow",
        "artifact_path": "/unused/shadow-model",
        "feature_columns": list(COLUMNS),
        "training_matches": 160,
        "validation_matches": 40,
        "validation_log_loss": 1.02,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "feature_input_policy": "snapshot-columns/v1",
    }


class Classifier:
    classes_ = np.array([0, 1, 2])
    n_features_in_ = 3
    feature_names_in_ = np.array(COLUMNS)

    def __init__(self):
        self.rows = []

    def predict_proba(self, rows):
        self.rows.append(np.asarray(rows, dtype=float))
        return np.array([[0.2, 0.3, 0.5]])


def snapshot():
    return {
        "feature_version": CURRENT_SNAPSHOT_VERSION,
        "home_lineup_confirmed": False,
        "home_team_market_value": 0.6,
        "rest_days_diff": None,
        "unselected": 999,
    }


def test_explanation_training_keeps_native_nan_instead_of_median():
    conn = MagicMock()

    def row(mid, a, b):
        return (mid, "league", a, b, *([None] * (len(FEATURE_COLUMNS) - 2)), 0)

    conn.cursor.return_value.__enter__.return_value.fetchall.return_value = [
        row(1, 1.0, None),
        row(2, None, 4.0),
        row(3, 3.0, 2.0),
    ]
    features, _, _, names = feature_importance._load_training_data(conn, min_samples=1)
    assert names == list(FEATURE_COLUMNS[:2])
    np.testing.assert_allclose(features, [[1, np.nan], [np.nan, 4], [3, 2]], equal_nan=True)


@pytest.fixture
def explanation_classifier(monkeypatch):
    classifier = Classifier()
    state = {
        "artifact": {
            "features": list(FEATURE_COLUMNS[:3]),
            "sha256": "input-contract-fixture",
            "info": {"trained_at": "2026-10-29T00:00:00+00:00"},
        },
        "error": None,
    }
    monkeypatch.setattr(feature_importance.explanation_artifact, "read_state", lambda: state)
    monkeypatch.setattr(
        feature_importance.explanation_artifact, "load_classifier", lambda _artifact: classifier
    )
    monkeypatch.setattr(feature_importance, "_build_shap_explainer", lambda _model: None)
    train = Mock(side_effect=AssertionError("prediction explanation must not train"))
    monkeypatch.setattr(feature_importance, "train_if_needed", train)
    yield classifier
    train.assert_not_called()


def test_explanation_prediction_keeps_native_nan_and_real_zero(explanation_classifier):
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value.fetchone.return_value = (
        1,
        "home",
        "away",
        None,
        0,
        0.6,
        *([None] * (len(FEATURE_COLUMNS) - 3)),
    )
    assert feature_importance.explain_prediction(conn, 1)["status"] == "ok"
    np.testing.assert_allclose(explanation_classifier.rows[0], [[np.nan, 0.0, 0.6]], equal_nan=True)


def test_shap_missing_feature_is_null_and_strict_json_safe(monkeypatch, explanation_classifier):
    monkeypatch.setattr(
        feature_importance,
        "_build_shap_explainer",
        lambda _model: (
            lambda _rows: SimpleNamespace(
                values=np.array([[[0.1, 0.2, 0.3]] * 3]), base_values=np.array([[0.3, 0.3, 0.4]])
            )
        ),
    )
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value.fetchone.return_value = (
        1,
        "home",
        "away",
        None,
        0,
        0.6,
        *([None] * (len(FEATURE_COLUMNS) - 3)),
    )
    result = feature_importance.explain_prediction(conn, 1)
    values = {entry["feature"]: entry["feature_value"] for entry in result["shap_values"]}
    assert values[FEATURE_COLUMNS[0]] is None
    assert values[FEATURE_COLUMNS[1]] == 0
    assert json.loads(json.dumps(result, allow_nan=False))["status"] == "ok"


def test_offline_legacy_signal_never_loads_or_writes(monkeypatch):
    from scripts.jobs import run_model_prediction as prediction
    from scripts.prediction_input_fence import PredictionInputFence

    conn = MagicMock()
    monkeypatch.setattr(
        prediction, "capture_prediction_input_fence", lambda *_args: PredictionInputFence(101, None)
    )
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchall.side_effect = [
        [
            (11, "h", 2.1, "2026-10-17T09:00:00"),
            (12, "d", 3.2, "2026-10-17T09:00:00"),
            (13, "a", 3.6, "2026-10-17T09:00:00"),
        ],
        [],
    ]
    monkeypatch.setattr(
        prediction, "_latest_feature_snapshot", lambda *_args, **_kwargs: snapshot()
    )
    monkeypatch.setattr(prediction, "store_derived_play_predictions", lambda *_args, **_kwargs: 0)
    store = Mock()
    artifact = Mock(side_effect=AssertionError("legacy artifact must not load"))
    monkeypatch.setattr("scripts.derived_play_predictions.store_prediction_group", store)
    monkeypatch.setattr(joblib, "load", artifact)
    legacy = parameters()
    legacy.pop("feature_schema_version")
    legacy.pop("feature_input_policy")
    result = prediction._predict_match_play_type(
        conn=conn,
        mid=101,
        home_team_name="home",
        away_team_name="away",
        play_type="spf",
        active_models={"logistic_shadow": 1},
        rho=-0.05,
        mle_rho=None,
        predict_time="2026-01-01T12:00:00",
        model_parameters={"logistic_shadow": legacy},
        prediction_run_id="test-run",
    )
    assert result == 0
    store.assert_not_called()
    artifact.assert_not_called()
