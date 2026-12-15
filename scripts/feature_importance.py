"""特征重要性与 SHAP 可解释性分析。

在 match_feature_snapshots 上训练 XGBoost 影子分类器，
计算排列重要性 + SHAP 值，支持：
  1. 特征重要性排名（gain + permutation）
  2. 单预测 SHAP 瀑布图数据
  3. 按联赛/条件分段的特征表现

用法：
  from scripts.feature_importance import (
      train_if_needed,
      get_feature_importance,
      explain_prediction,
      get_model_comparison_data,
  )
"""

from __future__ import annotations

import logging
import os
import sys
from functools import lru_cache
from threading import RLock
from typing import Any

import numpy as np

from scripts import feature_explanation_artifact as explanation_artifact
from scripts.feature_schema import (
    COMPATIBLE_SNAPSHOT_VERSIONS,
    FEATURE_COLUMNS,
    numeric_feature_value,
)
from scripts.model_evaluation_scope import (
    CALIBRATION_PREDICTIONS_CTE,
    MARKET_BASELINE_BRIER_CTES,
    METRIC_HOME_PREDICTIONS_CTE,
    MODEL_PUBLICATION_MIN_SAMPLES,
    SETTLED_SPF_RESULTS_CTE,
)
from scripts.model_evaluation_scope import (
    LATEST_METRICS_CTE as _LATEST_METRICS_CTE,
)
from scripts.model_evaluation_scope import (
    LATEST_PREDICTIONS_CTE as _LATEST_PREDICTIONS_CTE,
)
from scripts.model_evaluation_scope import (
    model_sample_status as _model_sample_status,
)

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

MIN_FEATURE_MODEL_MATCHES = explanation_artifact.MIN_FEATURE_MODEL_MATCHES
MAX_FEATURE_MODEL_MATCHES = 5000

# ---------------------------------------------------------------------------
# Feature column definitions — must match match_feature_snapshots table
# ---------------------------------------------------------------------------

# Chinese labels for display
FEATURE_LABELS: dict[str, str] = {
    "home_team_market_value": "主队身价（缺少估值来源）",
    "away_team_market_value": "客队身价（缺少估值来源）",
    "team_market_value_ratio": "身价比（缺少估值来源）",
    "home_attack_strength_score": "主队近10场场均进球（官方可用历史）",
    "away_attack_strength_score": "客队近10场场均进球（官方可用历史）",
    "home_defense_strength_score": "主队近10场场均失球（越低越好）",
    "away_defense_strength_score": "客队近10场场均失球（越低越好）",
    "home_lineup_confirmed": "主队首发确认",
    "away_lineup_confirmed": "客队首发确认",
    "home_starting_11_value": "主队首发身价",
    "away_starting_11_value": "客队首发身价",
    "starting_11_value_diff": "首发身价差",
    "home_lineup_strength_score": "主队阵容强度",
    "away_lineup_strength_score": "客队阵容强度",
    "lineup_strength_diff": "阵容强度差",
    "home_absence_impact_score": "主队缺阵影响",
    "away_absence_impact_score": "客队缺阵影响",
    "absence_impact_diff": "缺阵影响差",
    "home_key_absence_count": "主队关键缺阵数",
    "away_key_absence_count": "客队关键缺阵数",
    "home_rotation_risk_score": "主队轮换风险",
    "away_rotation_risk_score": "客队轮换风险",
    "rotation_risk_diff": "轮换风险差",
    "home_rest_days": "主队休息天数",
    "away_rest_days": "客队休息天数",
    "rest_days_diff": "休息天数差",
    "away_travel_distance_km": "客场旅行距离(km)",
    "timezone_diff": "时区差",
    "altitude_m": "海拔(m)",
    "away_travel_fatigue_score": "客场旅行疲劳",
    "temperature_2m": "温度(°C)",
    "precipitation": "降水量",
    "wind_speed_10m": "风速",
    "weather_impact_score": "天气影响",
    "goal_expectation_weather_adjustment": "进球预期天气修正",
    "home_motivation_score": "主队战意",
    "away_motivation_score": "客队战意",
    "motivation_diff": "战意差",
    "home_must_win": "主队必须赢",
    "away_must_win": "客队必须赢",
    "home_draw_enough": "主队平局足够",
    "away_draw_enough": "客队平局足够",
    "home_avoid_strong_opponent_score": "主队避强敌",
    "away_avoid_strong_opponent_score": "客队避强敌",
    "home_tanking_risk_score": "主队摆烂风险",
    "away_tanking_risk_score": "客队摆烂风险",
    "tournament_incentive_risk_score": "赛事激励风险",
    "upset_risk_score": "冷门风险",
    "league_upset_rate": "联赛冷门率",
    "home_team_upset_rate": "主队冷门参与率",
    "away_team_upset_rate": "客队冷门参与率",
    "upset_risk_confidence": "冷门风险置信度",
    "data_completeness_score": "数据完整度",
    "source_confidence_score": "数据源置信度",
    "uncertainty_score": "不确定性",
}


def _label(name: str) -> str:
    return FEATURE_LABELS.get(name, name)


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------


def _load_training_data(
    conn: Any,
    min_samples: int = MIN_FEATURE_MODEL_MATCHES,
) -> tuple[np.ndarray, np.ndarray, list[int], list[str]] | None:
    """从 match_feature_snapshots + official_results 构建训练集。

    只使用已确认、完整非负且SPF一致的赛果，异常样本不计入训练门槛。

    Returns:
        (X, y, match_ids, feature_names) or None if insufficient data.
        y in {0, 1, 2} = {客胜, 平局, 主胜}
    """
    col_refs = ", ".join(f"fs.{c}" for c in FEATURE_COLUMNS)
    settled_results_ctes = SETTLED_SPF_RESULTS_CTE.strip().lstrip(",").strip()

    with conn.cursor() as cur:
        cur.execute(
            f"""
            WITH {settled_results_ctes}, eligible_training_matches AS MATERIALIZED (
                SELECT m.id AS match_id, m.business_date, m.kickoff_time, m.league_name,
                       r.actual_result
                FROM official_matches m
                JOIN settled_spf_results r ON r.match_id = m.id
                WHERE EXISTS (
                    SELECT 1
                    FROM match_feature_snapshots snapshot_exists
                    WHERE snapshot_exists.match_id = m.id
                      AND snapshot_exists.feature_version IN %(feature_versions)s
                      AND snapshot_exists.snapshot_time < m.kickoff_time
                )
                ORDER BY m.business_date DESC, m.id
                LIMIT %(max_matches)s
            )
            SELECT
                m.match_id,
                m.league_name,
                {col_refs},
                CASE
                    WHEN m.actual_result = '3' THEN 2
                    WHEN m.actual_result = '1' THEN 1
                    ELSE 0
                END AS label
            FROM eligible_training_matches m
            CROSS JOIN LATERAL (
                SELECT snapshot.*
                FROM match_feature_snapshots snapshot
                WHERE snapshot.match_id = m.match_id
                  AND snapshot.feature_version IN %(feature_versions)s
                  AND snapshot.snapshot_time < m.kickoff_time
                ORDER BY snapshot.snapshot_time DESC, snapshot.id DESC
                LIMIT 1
            ) fs
            ORDER BY m.business_date DESC, m.match_id
        """,
            {
                "feature_versions": COMPATIBLE_SNAPSHOT_VERSIONS,
                "max_matches": MAX_FEATURE_MODEL_MATCHES,
            },
        )
        rows = cur.fetchall()

    if len(rows) < min_samples:
        return None

    match_ids = [r[0] for r in rows]
    # r[1] is league_name (skip in feature matrix)
    # r[2:2+len(FEATURE_COLUMNS)] are features
    # last element is label

    n_features = len(FEATURE_COLUMNS)
    X = np.array(
        [[numeric_feature_value(v) for v in r[2 : 2 + n_features]] for r in rows],
        dtype=np.float64,
    )
    y = np.array([r[-1] for r in rows], dtype=np.int64)

    # Identify which features have any non-NaN values
    valid_mask = ~np.all(np.isnan(X), axis=0)
    valid_indices = np.where(valid_mask)[0]
    X_valid = X[:, valid_indices]
    feature_names = [FEATURE_COLUMNS[i] for i in valid_indices]

    # XGBoost learns missing branches natively; prediction must keep the same NaN policy.

    return X_valid, y, match_ids, feature_names


# ---------------------------------------------------------------------------
# Model training
# ---------------------------------------------------------------------------

_EXPLAINER_LOCK = RLock()


def get_feature_model_info() -> dict[str, Any]:
    """Read the background trainer's result without importing/fitting a classifier."""
    return _model_info(explanation_artifact.read_state())


def _model_info(state: dict[str, Any]) -> dict[str, Any]:
    artifact = state["artifact"]
    if artifact is None:
        return {"status": "error", "error": state["error"]}
    return {
        **artifact["info"],
        "status": "ok",
        "cached": True,
        "artifact_id": artifact["sha256"],
        "warning": state["error"],
    }


def train_if_needed(conn: Any, force: bool = False) -> dict[str, Any]:
    """Background-only fit; the HTTP readers never call this function."""
    with explanation_artifact.training_lock() as acquired:
        if not acquired:
            return {"status": "skipped", "reason": "training_in_progress"}
        if not force:
            previous = get_feature_model_info()
            if previous["status"] == "ok":
                return previous
        try:
            result = _train_explanation(conn)
        except Exception:
            logging.getLogger(__name__).exception("Background explanation training failed")
            result = {"status": "error", "error": "后台解释模型训练失败，请查看任务日志"}
        if result["status"] == "error":
            explanation_artifact.record_failure(result["error"])
        return result


def _train_explanation(conn: Any) -> dict[str, Any]:
    try:
        import xgboost as xgb
    except ImportError:
        return {"status": "error", "error": "xgboost 未安装。运行: pip install xgboost"}

    data = _load_training_data(conn)
    if data is None:
        return {
            "status": "error",
            "reason": "insufficient_data",
            "error": f"训练数据不足（需要至少{MIN_FEATURE_MODEL_MATCHES}场独立已结算比赛）",
        }

    X, y, _match_ids, feature_names = data

    if X.shape[1] == 0:
        return {
            "status": "error",
            "reason": "missing_features",
            "error": "训练特征全部缺失，暂无可用的解释模型输入",
        }
    if not np.array_equal(np.unique(y), np.array([0, 1, 2])):
        return {
            "status": "error",
            "reason": "insufficient_classes",
            "error": "训练结果类别不足，需要主胜、平局、客胜三类样本",
        }

    # Train XGBoost multi-class classifier
    n_classes = 3
    model = xgb.XGBClassifier(
        n_estimators=100,
        max_depth=5,
        learning_rate=0.05,
        subsample=0.8,
        colsample_bytree=0.8,
        objective="multi:softprob",
        num_class=n_classes,
        eval_metric="mlogloss",
        enable_categorical=False,
        random_state=42,
        n_jobs=1,
    )
    model.fit(X, y)

    train_score = float(model.score(X, y))
    importance = _compute_permutation_importance(model, X, y, feature_names)
    info = {
        "n_samples": len(y),
        "n_features": len(feature_names),
        "train_accuracy": round(train_score, 4),
        "feature_count": len(feature_names),
        "class_distribution": {
            "home_win": int((y == 2).sum()),
            "draw": int((y == 1).sum()),
            "away_win": int((y == 0).sum()),
        },
    }
    artifact = explanation_artifact.make_artifact(model, feature_names, importance, info)
    explanation_artifact.publish_artifact(artifact)
    return {**info, "status": "ok", "cached": False, "artifact_id": artifact["sha256"]}


@lru_cache(maxsize=1)
def _build_shap_explainer(model: Any) -> Any:
    """Cache the optional tree-path explainer by the exact immutable classifier."""
    try:
        import shap

        explainer = shap.TreeExplainer(model, feature_perturbation="tree_path_dependent")
        return explainer
    except Exception:
        return None


def _single_match_scores(model: Any, features: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return feature-by-class contributions and baseline margins for one fixture."""
    try:
        with _EXPLAINER_LOCK:
            explainer = _build_shap_explainer(model)
        if explainer is not None:
            explanation = explainer(features)
            return explanation.values[0], explanation.base_values[0]
    except Exception:
        pass

    # Native TreeSHAP stores the bias in the last column of each class.
    import xgboost as xgb

    contributions = model.get_booster().predict(
        xgb.DMatrix(features, nthread=1), pred_contribs=True, strict_shape=True
    )[0]
    return contributions[:, :-1].T, contributions[:, -1]


def _compute_permutation_importance(
    model: Any,
    X: np.ndarray,
    y: np.ndarray,
    feature_names: list[str],
    n_repeats: int = 5,
) -> dict[str, Any]:
    """Compute permutation feature importance."""
    try:
        from sklearn.inspection import permutation_importance

        r = permutation_importance(model, X, y, n_repeats=n_repeats, random_state=42, n_jobs=1)

        rankings = []
        for i, name in enumerate(feature_names):
            rankings.append(
                {
                    "feature": name,
                    "label": _label(name),
                    "importance": round(float(r.importances_mean[i]), 6),
                    "std": round(float(r.importances_std[i]), 6),
                }
            )
        rankings.sort(key=lambda x: -x["importance"])  # type: ignore[operator]

        # XGBoost native gain-based importance
        gain_importance = model.feature_importances_
        gain_rankings = []
        for i, name in enumerate(feature_names):
            gain_rankings.append(
                {
                    "feature": name,
                    "label": _label(name),
                    "importance": round(float(gain_importance[i]), 6),
                }
            )
        gain_rankings.sort(key=lambda x: -x["importance"])  # type: ignore[operator]

        return {
            "permutation": rankings,
            "gain": gain_rankings,
            "top_permutation": rankings[:15],
            "top_gain": gain_rankings[:15],
        }
    except Exception:
        return {"permutation": [], "gain": [], "top_permutation": [], "top_gain": []}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def get_feature_importance(
    conn: Any = None,
    method: str = "permutation",
    top_n: int = 20,
) -> dict[str, Any]:
    """获取特征重要性排名。

    Args:
        conn: 保留旧调用兼容；读取工件不再使用数据库连接
        method: "permutation" | "gain" | "both"
        top_n: 返回前 N 个特征

    Returns:
        {"status": "ok", "method": str, "rankings": [...], "model_accuracy": float}
    """
    state = explanation_artifact.read_state()
    info = _model_info(state)
    if info["status"] == "error":
        return info
    importance = state["artifact"]["importance"]
    if method in ("permutation", "gain"):
        rankings = importance[method][:top_n]
    else:
        rankings = {m: importance[m][:top_n] for m in ("permutation", "gain")}
    return {
        "status": "ok",
        "method": method,
        "rankings": rankings,
        "model_accuracy": info["train_accuracy"],
        "n_features": info["n_features"],
        "model_info": info,
    }


def explain_prediction(
    conn: Any,
    match_id: int,
    top_n: int = 15,
) -> dict[str, Any]:
    """为单场比赛提供 SHAP 解释。

    Args:
        conn: DB 连接
        match_id: 比赛 ID
        top_n: 返回前 N 个重要特征

    Returns:
        SHAP 贡献和 base_values 为原始模型分数；不可用时均为空列表。
        predicted_probs 为 home/draw/away 概率，独立于可选 SHAP 是否可用。
    """
    state = explanation_artifact.read_state()
    info = _model_info(state)
    if info["status"] == "error":
        return info
    artifact = state["artifact"]
    try:
        model = explanation_artifact.load_classifier(artifact)
    except Exception:
        return {"status": "error", "error": "解释模型无法加载，等待后台重新训练"}
    feature_names = artifact["features"]

    # Load feature row for this match
    col_refs = ", ".join(f"fs.{c}" for c in FEATURE_COLUMNS)

    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT
                fs.match_id,
                m.home_team_name,
                m.away_team_name,
                {col_refs}
            FROM match_feature_snapshots fs
            JOIN official_matches m ON m.id = fs.match_id
            WHERE fs.match_id = %(match_id)s
              AND fs.feature_version IN %(feature_versions)s
              AND fs.snapshot_time < m.kickoff_time
            ORDER BY fs.snapshot_time DESC, fs.id DESC
            LIMIT 1
        """,
            {"match_id": match_id, "feature_versions": COMPATIBLE_SNAPSHOT_VERSIONS},
        )
        row = cur.fetchone()

    if not row:
        return {"status": "error", "error": f"未找到比赛 {match_id} 的特征快照"}

    home_team = row[1] or ""
    away_team = row[2] or ""
    raw_features = row[3:]

    # Build feature vector matching training columns
    full_vec = np.array([numeric_feature_value(v) for v in raw_features], dtype=np.float64)

    # Map to training feature subset
    train_indices = [FEATURE_COLUMNS.index(f) for f in feature_names]
    X_single = full_vec[train_indices].reshape(1, -1)

    # Predict
    probs = model.predict_proba(X_single)[0]  # [away, draw, home]

    # SHAP values
    shap_data: list[dict[str, Any]] = []
    base_values: list[float] = []

    try:
        raw_values, baseline = _single_match_scores(model, X_single)
        if raw_values.shape != (len(feature_names), 3) or not np.isfinite(raw_values).all():
            raise ValueError("Expected finite away/draw/home contributions")
        if baseline.shape != (3,) or not np.isfinite(baseline).all():
            raise ValueError("Expected three finite baseline scores")

        # For multi-class, aggregate absolute SHAP across classes
        agg_shap = np.abs(raw_values).sum(axis=1)  # shape: (n_features,)

        base_values = baseline.tolist()  # (n_classes,)

        # Preserve the legacy home score alongside all three named classes.
        for j in range(len(feature_names)):
            scores = {
                key: round(float(raw_values[j, index]), 6)
                for index, key in enumerate(("away", "draw", "home"))
            }
            shap_data.append(
                {
                    "feature": feature_names[j],
                    "label": _label(feature_names[j]),
                    "shap_value": scores["home"],
                    "outcome_scores": scores,
                    "shap_abs": round(float(agg_shap[j]), 6),
                    "feature_value": round(float(X_single[0, j]), 4)
                    if np.isfinite(X_single[0, j])
                    else None,
                }
            )
        shap_data.sort(key=lambda x: -x["shap_abs"])
        shap_data = shap_data[:top_n]

        # Re-sort by shap_value for waterfall display
        shap_data.sort(key=lambda x: x["shap_value"])
    except Exception:
        shap_data = []
        base_values = []

    return {
        "status": "ok",
        "match_id": match_id,
        "artifact_id": info["artifact_id"],
        "trained_at": info["trained_at"],
        "warning": info["warning"],
        "home_team": home_team,
        "away_team": away_team,
        "predicted_probs": {
            "home": round(float(probs[2]), 4),
            "draw": round(float(probs[1]), 4),
            "away": round(float(probs[0]), 4),
        },
        "base_values": [round(float(b), 4) for b in base_values],
        "shap_values": shap_data,
        "n_features_used": len(feature_names),
    }


def get_model_comparison_data(conn: Any) -> dict[str, Any]:
    """获取模型对比数据（用于雷达图）。

    从 market_efficiency_metrics + backtest 数据聚合各模型指标。

    Returns:
        {"status": "ok", "models": [{"name": str, "brier": float, ...}, ...]}
    """
    models_data: dict[str, dict[str, Any]] = {}

    from scripts.market_metric_validation import finite_number

    def known_metric(value: Any, digits: int = 4) -> float | None:
        parsed = finite_number(value)
        return round(parsed, digits) if parsed is not None else None

    pairs = []
    # 1. Evaluation metrics from market_efficiency_metrics
    with conn.cursor() as cur:
        cur.execute(f"""
            {_LATEST_METRICS_CTE}
            , paired AS (
                SELECT a.canonical_model_name AS first_model,
                       b.canonical_model_name AS second_model,
                       COUNT(*) AS matches,
                       COUNT(*) FILTER (WHERE a.brier_score < b.brier_score) AS first_lower,
                       COUNT(*) FILTER (WHERE b.brier_score < a.brier_score) AS second_lower,
                       AVG(a.brier_score - b.brier_score) AS mean_gap,
                       STDDEV_SAMP(a.brier_score - b.brier_score) AS gap_sd,
                       AVG(a.brier_score) AS first_brier,
                       AVG(b.brier_score) AS second_brier
                FROM latest_metrics a JOIN latest_metrics b USING (match_id)
                WHERE a.canonical_model_name < b.canonical_model_name
                  AND a.brier_score BETWEEN 0 AND 2
                  AND b.brier_score BETWEEN 0 AND 2
                GROUP BY a.canonical_model_name, b.canonical_model_name
            )
            SELECT
                mem.canonical_model_name AS model_name,
                (SELECT json_agg(p ORDER BY p.second_model)
                 FROM paired p WHERE p.first_model = mem.canonical_model_name) AS comparisons,
                COUNT(DISTINCT mem.match_id) AS n_predictions,
                AVG(mem.brier_score) AS avg_brier,
                AVG(mem.log_loss) AS avg_log_loss,
                AVG(mem.rps) AS avg_rps,
                AVG(mem.clv_score) AS avg_market_probability_move,
                AVG(mem.probability_gap) AS avg_closing_edge,
                AVG(mem.favourite_longshot_score) AS avg_flb_score
            FROM latest_metrics mem
            WHERE mem.brier_score IS NOT NULL
            GROUP BY mem.canonical_model_name
            ORDER BY mem.canonical_model_name
        """)
        columns = [desc[0] for desc in cur.description]
        for row in cur.fetchall():
            d = dict(zip(columns, row, strict=False))
            name = d["model_name"]
            for pair in d.get("comparisons") or []:
                # Signed difference is first minus second, before rounding the means.
                gap = finite_number(pair.pop("mean_gap", None))
                sd = finite_number(pair.pop("gap_sd", None))
                interval = None
                if pair["matches"] >= 100 and gap is not None and sd is not None:
                    margin = 1.96 * sd / pair["matches"] ** 0.5
                    interval = [round(gap - margin, 6), round(gap + margin, 6)]
                pairs.append(
                    {
                        **pair,
                        "gap_ci": interval,
                        "first_brier": known_metric(pair["first_brier"]),
                        "second_brier": known_metric(pair["second_brier"]),
                    }
                )
            models_data[name] = {
                "name": name,
                "n_predictions": int(d["n_predictions"] or 0),
                "brier": known_metric(d["avg_brier"]),
                "log_loss": known_metric(d["avg_log_loss"]),
                "rps": known_metric(d["avg_rps"]),
                "market_probability_move": known_metric(d["avg_market_probability_move"]),
                "closing_edge": known_metric(d["avg_closing_edge"]),
                "odds_clv": None,
                "flb_score": known_metric(d["avg_flb_score"]),
            }

    # 2. Backtest performance (latest aggregate)
    with conn.cursor() as cur:
        cur.execute("""
            SELECT DISTINCT ON (brr.model_name)
                brr.model_name,
                brr.hit_rate,
                brr.roi,
                brr.sharpe_ratio,
                brr.max_drawdown_pct,
                brr.profit_factor,
                brr.total_profit
            FROM backtest_run_results brr
            JOIN backtest_runs br ON br.id = brr.run_id
            WHERE brr.window_index IS NULL
              AND br.status = 'completed'
            ORDER BY brr.model_name, br.created_at DESC, br.id DESC
        """)
        columns = [desc[0] for desc in cur.description]
        for row in cur.fetchall():
            d = dict(zip(columns, row, strict=False))
            name = d["model_name"]
            if name in models_data:
                models_data[name].update(
                    {
                        "hit_rate": known_metric(d["hit_rate"]),
                        "roi": known_metric(d["roi"]),
                        "sharpe": known_metric(d["sharpe_ratio"]),
                        "max_drawdown_pct": known_metric(d["max_drawdown_pct"]),
                        "profit_factor": known_metric(d["profit_factor"]),
                        "total_profit": known_metric(d["total_profit"], 2),
                    }
                )

    models_list = list(models_data.values())
    models_list.sort(key=lambda m: (m.get("roi") is not None, m.get("roi") or 0), reverse=True)

    return {
        "status": "ok",
        "models": models_list,
        "pairs": pairs,
        "total_models": len(models_list),
        # Radar chart dimensions
        "radar_dimensions": [
            {"key": "brier_inv", "label": "Brier (越低越好)", "invert": True},
            {"key": "log_loss_inv", "label": "LogLoss (越低越好)", "invert": True},
            {"key": "roi", "label": "ROI"},
            {"key": "sharpe", "label": "夏普比率"},
            {"key": "hit_rate", "label": "胜率"},
            {"key": "profit_factor", "label": "盈利因子"},
        ],
    }


def get_evaluation_summary(conn: Any) -> dict[str, Any]:
    """获取模型评估摘要（Brier/LogLoss/RPS per model + 整体统计）。

    Returns:
        {"status": "ok", "models": [...], "overall": {...}}
    """
    with conn.cursor() as cur:
        cur.execute(f"""
            {_LATEST_METRICS_CTE}
            {MARKET_BASELINE_BRIER_CTES}
            , paired_metrics AS (
                SELECT
                    mem.*,
                    baseline.brier_score AS market_brier_score, baseline.market_vector,
                    fixture.kickoff_time AS played_at,
                    fixture.home_team_name, fixture.away_team_name, baseline.actual_spf,
                    NULLIF(BTRIM(fixture.league_name), '') AS league,
                    ROW_NUMBER() OVER (
                        PARTITION BY mem.canonical_model_name, baseline.match_id IS NOT NULL
                        ORDER BY fixture.kickoff_time DESC, mem.match_id DESC
                    ) AS pair_rank
                FROM latest_metrics mem
                JOIN official_matches fixture ON fixture.id = mem.match_id
                LEFT JOIN market_baseline_scores baseline
                  ON baseline.match_id = mem.match_id
            ), trend_vectors AS (
                SELECT p.match_id, p.model_version_id, p.predict_time,
                       JSON_OBJECT_AGG(p.option_code, p.model_probability) AS model_vector
                FROM canonical_prediction_rows p
                JOIN paired_metrics m ON m.match_id = p.match_id
                    AND m.model_version_id = p.model_version_id AND m.snapshot_time = p.predict_time
                WHERE m.pair_rank <= 40 AND m.market_brier_score IS NOT NULL
                    AND p.play_type = 'spf' AND p.validation_status = 'valid'
                    AND p.option_code IN ('3','1','0') AND p.model_probability BETWEEN 0 AND 1
                GROUP BY p.match_id, p.model_version_id, p.predict_time
                HAVING COUNT(*) = 3 AND COUNT(DISTINCT p.option_code) = 3
                   AND ABS(SUM(p.model_probability) - 1) <= 0.00001
                   AND ABS(SUM(POWER(p.model_probability -
                       CASE WHEN p.option_code = m.actual_spf THEN 1 ELSE 0 END, 2))
                       - MAX(m.brier_score)) <= 0.000001
            ), trend_matches AS (
                SELECT m.canonical_model_name, m.league, m.pair_rank,
                    m.brier_score, m.market_brier_score,
                    JSON_BUILD_OBJECT(
                        'match_id', m.match_id, 'date', played_at::date,
                        'home', home_team_name, 'away', away_team_name,
                        'result', actual_spf, 'model', brier_score,
                        'market', market_brier_score, 'model_vector', v.model_vector,
                        'market_vector', market_vector
                    ) AS detail
                FROM paired_metrics m
                LEFT JOIN trend_vectors v ON v.match_id = m.match_id
                    AND v.model_version_id = m.model_version_id AND v.predict_time = m.snapshot_time
                WHERE pair_rank <= 40 AND market_brier_score IS NOT NULL
            ), league_periods AS (
                SELECT canonical_model_name, league,
                    COUNT(*) FILTER (WHERE pair_rank > 20) AS previous_count,
                    COUNT(*) FILTER (WHERE pair_rank <= 20) AS recent_count,
                    SUM(brier_score - market_brier_score)
                        FILTER (WHERE pair_rank > 20) AS previous_gap,
                    SUM(brier_score - market_brier_score)
                        FILTER (WHERE pair_rank <= 20) AS recent_gap,
                    JSON_AGG(detail ORDER BY pair_rank) FILTER (WHERE pair_rank <= 20) AS recent_matches,
                    JSON_AGG(detail ORDER BY pair_rank) FILTER (WHERE pair_rank > 20) AS previous_matches
                FROM trend_matches
                GROUP BY canonical_model_name, league
            ), league_summary AS (
                SELECT canonical_model_name, JSON_AGG(JSON_BUILD_OBJECT(
                    'league', league, 'previous_count', previous_count,
                    'recent_count', recent_count, 'previous_gap', previous_gap,
                    'recent_gap', recent_gap, 'recent_matches', recent_matches,
                    'previous_matches', previous_matches
                ) ORDER BY league) AS breakdown
                FROM league_periods GROUP BY canonical_model_name
            )
            SELECT
                mem.canonical_model_name AS model_name,
                COUNT(DISTINCT mem.match_id) AS n,
                ROUND(AVG(mem.brier_score)::numeric, 4) AS avg_brier,
                ROUND(AVG(mem.log_loss)::numeric, 4) AS avg_logloss,
                ROUND(AVG(mem.rps)::numeric, 4) AS avg_rps,
                ROUND(AVG(mem.clv_score)::numeric, 4) AS avg_market_probability_move,
                ROUND(AVG(mem.probability_gap)::numeric, 4) AS avg_closing_edge,
                NULL::numeric AS avg_odds_clv,
                CASE WHEN COUNT(mem.market_brier_score) >= 40 THEN JSON_BUILD_OBJECT(
                    'leagues', (SELECT breakdown FROM league_summary
                                WHERE canonical_model_name = mem.canonical_model_name),
                    'start', MIN(played_at::date) FILTER (WHERE pair_rank <= 40 AND market_brier_score IS NOT NULL),
                    'end', MAX(played_at::date) FILTER (WHERE market_brier_score IS NOT NULL),
                    'previous_model', ROUND((AVG(brier_score) FILTER (
                        WHERE pair_rank BETWEEN 21 AND 40 AND market_brier_score IS NOT NULL
                    ))::numeric, 4),
                    'recent_model', ROUND((AVG(brier_score) FILTER (
                        WHERE pair_rank <= 20 AND market_brier_score IS NOT NULL
                    ))::numeric, 4),
                    'previous_market', ROUND((AVG(market_brier_score) FILTER (
                        WHERE pair_rank BETWEEN 21 AND 40 AND market_brier_score IS NOT NULL
                    ))::numeric, 4),
                    'recent_market', ROUND((AVG(market_brier_score) FILTER (
                        WHERE pair_rank <= 20 AND market_brier_score IS NOT NULL
                    ))::numeric, 4)
                ) END AS paired_trend,
                COUNT(mem.market_brier_score) AS paired_market_samples,
                ROUND(AVG(mem.market_brier_score - mem.brier_score)::numeric, 4)
                    AS brier_improvement_vs_market,
                ROUND((
                    AVG(mem.market_brier_score - mem.brier_score)
                    - 1.96 * STDDEV_SAMP(mem.market_brier_score - mem.brier_score)
                      / NULLIF(SQRT(COUNT(mem.market_brier_score)), 0)
                )::numeric, 4) AS brier_improvement_ci_low,
                ROUND((
                    AVG(mem.market_brier_score - mem.brier_score)
                    + 1.96 * STDDEV_SAMP(mem.market_brier_score - mem.brier_score)
                      / NULLIF(SQRT(COUNT(mem.market_brier_score)), 0)
                )::numeric, 4) AS brier_improvement_ci_high
            FROM paired_metrics mem
            WHERE mem.brier_score IS NOT NULL
            GROUP BY mem.canonical_model_name
            ORDER BY brier_improvement_vs_market DESC NULLS LAST, avg_brier ASC
        """)
        columns = [desc[0] for desc in cur.description]
        models = []
        for row in cur.fetchall():
            d = dict(zip(columns, row, strict=False))
            sample_count = int(d["n"])
            models.append(
                {
                    "model_name": d["model_name"],
                    "n": sample_count,
                    "avg_brier": float(d["avg_brier"] or 0),
                    "avg_logloss": float(d["avg_logloss"] or 0),
                    "avg_rps": float(d["avg_rps"] or 0),
                    "avg_market_probability_move": (
                        float(d["avg_market_probability_move"])
                        if d["avg_market_probability_move"] is not None
                        else None
                    ),
                    "avg_closing_edge": (
                        float(d["avg_closing_edge"]) if d["avg_closing_edge"] is not None else None
                    ),
                    "avg_odds_clv": None,
                    "paired_trend": d.get("paired_trend"),
                    "paired_market_samples": int(d["paired_market_samples"] or 0),
                    "brier_improvement_vs_market": (
                        float(d["brier_improvement_vs_market"])
                        if d["brier_improvement_vs_market"] is not None
                        else None
                    ),
                    "brier_improvement_ci_low": (
                        float(d["brier_improvement_ci_low"])
                        if d["brier_improvement_ci_low"] is not None
                        else None
                    ),
                    "brier_improvement_ci_high": (
                        float(d["brier_improvement_ci_high"])
                        if d["brier_improvement_ci_high"] is not None
                        else None
                    ),
                    "sample_status": _model_sample_status(sample_count),
                    "is_publishable": sample_count >= MODEL_PUBLICATION_MIN_SAMPLES,
                }
            )

        # Overall stats
        cur.execute(f"""
            {_LATEST_METRICS_CTE}
            SELECT
                COUNT(*) AS total_evaluated,
                ROUND(AVG(brier_score)::numeric, 4) AS overall_brier,
                ROUND(AVG(log_loss)::numeric, 4) AS overall_logloss
            FROM latest_metrics
        """)
        overall_row = cur.fetchone()
        overall = {
            "total_evaluated": int(overall_row[0] or 0),
            "overall_brier": float(overall_row[1] or 0),
            "overall_logloss": float(overall_row[2] or 0),
            "publication_min_samples": MODEL_PUBLICATION_MIN_SAMPLES,
            "publishable_models": sum(bool(model["is_publishable"]) for model in models),
        }

    return {"status": "ok", "models": models, "overall": overall}


def get_calibration_data(
    conn: Any,
    model_name: str | None = None,
    n_bins: int = 10,
) -> dict[str, Any]:
    """获取校准曲线数据。

    Args:
        conn: DB 连接
        model_name: 模型名称（None = 所有模型聚合）
        n_bins: 分箱数

    Returns:
        {"status": "ok", "model_name": str, "bins": [...], "ece": float, "mce": float}
    """
    from scripts.evaluation_metrics import compute_calibration

    with conn.cursor() as cur:
        if model_name:
            cur.execute(
                f"""
                {CALIBRATION_PREDICTIONS_CTE}
                SELECT
                    mp.model_probability,
                    CASE WHEN mp.option_code = mp.actual_result THEN 1 ELSE 0 END AS is_correct
                FROM calibration_predictions mp
                WHERE mp.canonical_model_name = %s
                ORDER BY mp.predict_time DESC
                LIMIT 2000
            """,
                (model_name,),
            )
        else:
            cur.execute(f"""
                {CALIBRATION_PREDICTIONS_CTE}
                SELECT
                    mp.model_probability,
                    CASE WHEN mp.option_code = mp.actual_result THEN 1 ELSE 0 END AS is_correct
                FROM calibration_predictions mp
                ORDER BY mp.predict_time DESC
                LIMIT 5000
            """)

        predictions = [(float(row[0]), int(row[1])) for row in cur.fetchall()]

    if len(predictions) < n_bins:
        return {
            "status": "ok",
            "model_name": model_name or "all",
            "bins": [],
            "ece": 0.0,
            "mce": 0.0,
            "n_predictions": len(predictions),
            "note": "insufficient data",
        }

    cal = compute_calibration(predictions, n_bins=n_bins)

    return {
        "status": "ok",
        "model_name": model_name or "all",
        "bins": cal["bins"],
        "ece": cal["ece"],
        "mce": cal["mce"],
        "n_predictions": len(predictions),
    }


def get_condition_performance(
    conn: Any,
    dimension: str = "league",
) -> dict[str, Any]:
    """按条件（联赛/赔率区间/信心度）分段的模型表现。

    Args:
        conn: DB 连接
        dimension: "league" | "odds_range" | "confidence"

    Returns:
        {"status": "ok", "dimension": str, "segments": [...]}
    """
    if dimension == "league":
        with conn.cursor() as cur:
            cur.execute(f"""
                {_LATEST_METRICS_CTE}
                SELECT
                    m.league_name,
                    mem.canonical_model_name AS model_name,
                    COUNT(*) AS n,
                    ROUND(AVG(mem.brier_score)::numeric, 4) AS avg_brier,
                    ROUND(AVG(mem.log_loss)::numeric, 4) AS avg_logloss
                FROM latest_metrics mem
                JOIN official_matches m ON m.id = mem.match_id
                WHERE mem.brier_score IS NOT NULL
                  AND m.league_name IS NOT NULL
                GROUP BY m.league_name, mem.canonical_model_name
                HAVING COUNT(*) >= 5
                ORDER BY m.league_name, avg_brier ASC
            """)
            columns = [desc[0] for desc in cur.description]
            segments = [dict(zip(columns, row, strict=False)) for row in cur.fetchall()]

    elif dimension == "odds_range":
        with conn.cursor() as cur:
            cur.execute(f"""
                {_LATEST_METRICS_CTE}
                {METRIC_HOME_PREDICTIONS_CTE}
                SELECT
                    CASE
                        WHEN mp_home.market_probability IS NULL THEN '未知'
                        WHEN mp_home.market_probability < 0.30 THEN '低概率 (<30%)'
                        WHEN mp_home.market_probability < 0.45 THEN '中低概率 (30-45%)'
                        WHEN mp_home.market_probability < 0.55 THEN '中概率 (45-55%)'
                        WHEN mp_home.market_probability < 0.70 THEN '中高概率 (55-70%)'
                        ELSE '高概率 (≥70%)'
                    END AS odds_range,
                    mem.canonical_model_name AS model_name,
                    COUNT(*) AS n,
                    ROUND(AVG(mem.brier_score)::numeric, 4) AS avg_brier
                FROM latest_metrics mem
                JOIN metric_home_predictions mp_home ON mp_home.match_id = mem.match_id
                    AND mp_home.model_version_id = mem.model_version_id
                    AND mp_home.play_type = mem.play_type
                    AND mp_home.option_code = '3'
                    AND mp_home.predict_time = mem.snapshot_time
                WHERE mem.brier_score IS NOT NULL
                GROUP BY odds_range, mem.canonical_model_name
                HAVING COUNT(*) >= 3
                ORDER BY odds_range, avg_brier ASC
            """)
            columns = [desc[0] for desc in cur.description]
            segments = [dict(zip(columns, row, strict=False)) for row in cur.fetchall()]

    elif dimension == "confidence":
        with conn.cursor() as cur:
            cur.execute(f"""
                {_LATEST_METRICS_CTE}
                {METRIC_HOME_PREDICTIONS_CTE}
                SELECT
                    CASE
                        WHEN mp_home.confidence_score IS NULL THEN '未校准/未知'
                        WHEN mp_home.confidence_score < 0.3 THEN '低信心 (<30%)'
                        WHEN mp_home.confidence_score < 0.5 THEN '中低信心 (30-50%)'
                        WHEN mp_home.confidence_score < 0.7 THEN '中高信心 (50-70%)'
                        ELSE '高信心 (≥70%)'
                    END AS confidence_range,
                    mem.canonical_model_name AS model_name,
                    COUNT(*) AS n,
                    ROUND(AVG(mem.brier_score)::numeric, 4) AS avg_brier
                FROM latest_metrics mem
                JOIN metric_home_predictions mp_home ON mp_home.match_id = mem.match_id
                    AND mp_home.model_version_id = mem.model_version_id
                    AND mp_home.play_type = mem.play_type
                    AND mp_home.option_code = '3'
                    AND mp_home.predict_time = mem.snapshot_time
                WHERE mem.brier_score IS NOT NULL
                GROUP BY confidence_range, mem.canonical_model_name
                HAVING COUNT(*) >= 3
                ORDER BY confidence_range, avg_brier ASC
            """)
            columns = [desc[0] for desc in cur.description]
            segments = [dict(zip(columns, row, strict=False)) for row in cur.fetchall()]
    else:
        return {"status": "error", "error": f"未知维度: {dimension}"}

    # Convert to serializable
    result_segments = []
    for s in segments:
        result_segments.append(
            {k: (float(v) if isinstance(v, (float, int)) and k != "n" else v) for k, v in s.items()}
        )

    return {"status": "ok", "dimension": dimension, "segments": result_segments}


def recommend_best_combos(conn: Any, min_samples: int = 5, top_n: int = 15) -> list[dict[str, Any]]:
    """Rank model+play_type combos by hit rate from settled predictions.

    Joins model_predictions → model_versions (model_name) + official_results (actual).
    Handles per-play-type result column mapping (spf/rqspf/total_goals/score/half_full).
    Only includes combos with ≥ min_samples settled predictions.
    """
    sql = f"""
        {_LATEST_PREDICTIONS_CTE}
        SELECT
            mp.canonical_model_name AS model_name,
            mp.play_type,
            COUNT(*) AS total,
            SUM(
                CASE
                    WHEN mp.play_type = 'spf' AND mp.option_code = r.spf_result THEN 1
                    WHEN mp.play_type = 'rqspf' AND mp.option_code = r.rqspf_result THEN 1
                    WHEN mp.play_type IN ('zjq', 'total_goals') AND mp.option_code = r.total_goals_result THEN 1
                    WHEN mp.play_type IN ('bf', 'score') AND mp.option_code = r.score_result THEN 1
                    WHEN mp.play_type IN ('bqc', 'half_full') AND mp.option_code = r.half_full_result THEN 1
                    ELSE 0
                END
            ) AS wins,
            ROUND(
                SUM(
                    CASE
                        WHEN mp.play_type = 'spf' AND mp.option_code = r.spf_result THEN 1
                        WHEN mp.play_type = 'rqspf' AND mp.option_code = r.rqspf_result THEN 1
                        WHEN mp.play_type IN ('zjq', 'total_goals') AND mp.option_code = r.total_goals_result THEN 1
                        WHEN mp.play_type IN ('bf', 'score') AND mp.option_code = r.score_result THEN 1
                        WHEN mp.play_type IN ('bqc', 'half_full') AND mp.option_code = r.half_full_result THEN 1
                        ELSE 0
                    END
                )::numeric / NULLIF(COUNT(*), 0)::numeric, 4
            ) AS hit_rate
        FROM latest_predictions mp
        JOIN official_results r ON r.match_id = mp.match_id
        WHERE r.result_status = 'final'
          AND mp.play_type IN ('spf', 'rqspf', 'bf', 'zjq', 'bqc')
        GROUP BY mp.canonical_model_name, mp.play_type
        HAVING COUNT(*) >= %(min_samples)s
        ORDER BY hit_rate DESC, total DESC
        LIMIT %(top_n)s
    """
    with conn.cursor() as cur:
        cur.execute(sql, {"min_samples": min_samples, "top_n": top_n})
        rows = cur.fetchall()

    return [
        {
            "rank": i + 1,
            "model_name": r[0],
            "play_type": r[1],
            "total": r[2],
            "wins": r[3],
            "hit_rate": float(r[4]) if r[4] is not None else 0.0,
        }
        for i, r in enumerate(rows)
    ]
