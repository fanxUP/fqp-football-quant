"""Complete prediction history for score, total-goals and half/full-time plays."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from scripts.market_metric_validation import (
    MarketMetricValidationError,
    validate_market,
)
from scripts.model_prediction_run_storage import store_prediction_group
from scripts.model_signal_policy import (
    MODEL_MARKETS,
    disagreement_diagnostic,
    disagreement_models,
    supports_market,
)
from scripts.model_storage import safe_fair_odds
from scripts.odds_conversion import normalize_probabilities
from scripts.poisson_model import derive_total_goals
from scripts.prediction_input_fence import PredictionInputFence
from scripts.prematch_schedule import (
    PredictionTask,
    current_official_quote,
    fence_scheduled_match,
)


def _latest_official_odds(
    conn: Any,
    match_id: int,
    predict_time: str,
) -> dict[str, dict[str, tuple[int, float, str]]]:
    with conn.cursor() as cur:
        cur.execute(
            """SELECT DISTINCT ON (play_type, option_code)
                      id, play_type, option_code, sp_value, snapshot_time
               FROM official_odds_snapshots
               WHERE match_id = %s
                 AND play_type IN ('bf', 'zjq', 'bqc')
                 AND is_open = true
                 AND sp_value > 0
                 AND snapshot_time <= %s
               ORDER BY play_type, option_code, snapshot_time DESC, id DESC""",
            (match_id, predict_time),
        )
        rows = cur.fetchall()

    odds: dict[str, dict[str, tuple[int, float, str]]] = {}
    for snapshot_id, play_type, option_code, sp_value, snapshot_time in rows:
        odds.setdefault(str(play_type), {})[str(option_code)] = (
            int(snapshot_id),
            float(sp_value),
            snapshot_time.isoformat()
            if hasattr(snapshot_time, "isoformat")
            else str(snapshot_time),
        )
    return odds


def _derive_probabilities(
    play_type: str, matrix: dict[str, float], official_options: set[str]
) -> dict[str, float]:
    if play_type == "zjq":
        totals = derive_total_goals(matrix)
        totals["7"] = totals.pop("7+")
        result = {opt: totals.get(opt, 0.0) for opt in official_options}
    elif play_type == "bf":
        result = dict.fromkeys(official_options, 0.0)
        for score, value in matrix.items():
            if score not in result:
                h, a = map(int, score.split(":"))
                score = "other_h" if h > a else "other_a" if h < a else "other_d"
            if score in result:
                result[score] += value
    else:
        raise ValueError("no validated joint half/full-time model")
    total = sum(result.values())
    return {k: v / total for k, v in result.items()} if total > 0 else result


Distribution = dict[str, float]


@dataclass(kw_only=True)
class PredictionWriter:
    conn: Any
    prediction_run_id: UUID | str
    match_id: int
    active_models: dict[str, int]
    matrices: dict[str, Distribution]
    feature_snapshot_id: int | None
    predict_time: str
    model_independence: dict[str, bool] = field(default_factory=dict)
    rollout_modes: dict[str, str] = field(default_factory=dict)
    input_fence: PredictionInputFence | None = None
    model_artifact_identities: dict[str, dict[str, Any]] = field(default_factory=dict)
    feature_context: dict[str, Any] | None = None
    schedule_task: PredictionTask | None = None
    failures: dict[str, str] = field(default_factory=dict)

    def publish(
        self,
        play_type: str,
        prices: Distribution,
        snapshot_ids: dict[str, int],
        snapshot_times: dict[str, str],
        market: Distribution,
        results: dict[str, Distribution],
        counts: dict[str, Any],
        reasons: dict[str, dict[str, Any]] | None = None,
        handicap: float | None = None,
    ) -> int:
        """Validate before measuring disagreement. Publish only complete model groups."""
        metrics = {}
        derived = reasons is None
        for name, version in self.active_models.items():
            if not supports_market(name, play_type, handicap):
                continue
            failure = self.failures.get(name, "model_output_not_published")
            if name in results:
                try:
                    metrics[name] = validate_market(
                        model_probabilities=results[name],
                        market_probabilities=market,
                        odds_by_option=prices,
                        snapshot_ids=snapshot_ids,
                    )
                    continue
                except MarketMetricValidationError:
                    failure = "market_validation_failed"
            counts["skipped"].append(
                {
                    "match_id": self.match_id,
                    "model_version_id": version,
                    "model_name": name,
                    "play_type": play_type,
                    "reason": failure,
                }
            )
        eligible = disagreement_models(
            self.active_models, self.model_independence, self.rollout_modes, set(metrics)
        )
        options = list(prices) if derived else ["3", "1", "0"]
        diagnostics = {opt: disagreement_diagnostic(results, eligible, opt) for opt in options}
        for name, distribution in results.items():
            if name not in metrics:
                continue
            version = self.active_models[name]
            rows = []
            for opt in options:
                diagnostic = diagnostics[opt]
                probability = distribution[opt]
                p, m, b = (
                    round(probability, 6),
                    round(market[opt], 6),
                    round(metrics[name][opt].break_even_probability, 6),
                )
                detail = (
                    reasons[name]
                    if reasons is not None
                    else {
                        "derived_from": "official_market"
                        if name == "market_baseline"
                        else "score_matrix",
                        "recommendation_filtered": False,
                    }
                )
                rows.append(
                    {
                        "input_fence": self.input_fence,
                        "match_id": self.match_id,
                        "model_version_id": version,
                        "odds_snapshot_id": snapshot_ids[opt],
                        "feature_snapshot_id": self.feature_snapshot_id,
                        "predict_time": self.predict_time,
                        "play_type": play_type,
                        "option_code": opt,
                        "raw_model_probability": p,
                        "model_probability": p,
                        "market_probability": m,
                        "probability_lower_bound": None,
                        "probability_upper_bound": None,
                        "uncertainty_score": diagnostic["model_std"],
                        "adjusted_probability": p,
                        "fair_odds": safe_fair_odds(probability),
                        "ev": round(p * prices[opt] - 1, 6),
                        "break_even_probability": b,
                        "market_edge": round(p - m, 6),
                        "breakeven_edge": round(p - b, 6),
                        "validation_status": "valid",
                        "validation_errors": [],
                        "calculation_version": "market_metrics_v2",
                        "confidence_score": None,
                        "risk_score": None,
                        "uncertainty_reason": {
                            "model_std": diagnostic["model_std"],
                            "disagreement": diagnostic,
                            "confidence_status": "uncalibrated",
                            "interval_status": "not_estimated",
                            "risk_status": "not_estimated",
                            "model_capability": play_type,
                            "rollout_mode": self.rollout_modes.get(name, "live"),
                            "model_independent": name != "market_baseline"
                            and self.model_independence.get(name, False),
                            **detail,
                        },
                    }
                )
            identity = self.model_artifact_identities.get(name)
            matrix = self.matrices.get(name)
            metadata: dict[str, Any] = {
                "match_id": self.match_id,
                "model_version_id": version,
                "play_type": play_type,
                "market_variant": f"handicap={handicap}" if handicap is not None else "",
                "predict_time": self.predict_time,
                "expected_options": options,
                "odds_snapshot_ids": snapshot_ids,
                "odds_snapshot_times": snapshot_times,
                "feature_snapshot_id": self.feature_snapshot_id,
                "input_fence": self.input_fence.payload() if self.input_fence is not None else None,
                "score_matrix": {"raw": matrix} if matrix else None,
                "artifact_identity": identity,
                "provenance_status": (identity or {}).get("provenance_status", "incomplete"),
            }
            if self.feature_context is not None:
                metadata["feature_context"] = {**self.feature_context, "model_version_id": version}
            if self.schedule_task is not None:
                fence_scheduled_match(self.conn, self.schedule_task)
            store_prediction_group(
                self.conn,
                run_id=self.prediction_run_id,
                metadata=metadata,
                predictions=rows,
                **(
                    {"kickoff_deadline": self.schedule_task.kickoff_at}
                    if self.schedule_task
                    else {}
                ),
            )
            counts["completed"] += 1
            if derived:
                counts["completed_groups"].append((name, version, play_type))
            else:
                counts["completed_model_version_ids"].append(version)
        return len(options) * len(metrics)


def store_derived_play_predictions(
    writer: PredictionWriter, output_group_counts: dict[str, Any]
) -> int:
    if writer.schedule_task is None:
        official_odds = _latest_official_odds(writer.conn, writer.match_id, writer.predict_time)
    else:
        official_odds = {
            play: {
                option: (snapshot, float(price), captured.isoformat())
                for snapshot, option, price, captured, _ in quote
            }
            for play in ("bf", "zjq", "bqc")
            if (
                quote := current_official_quote(
                    writer.conn, writer.match_id, play, writer.predict_time
                )
            )
        }
    # Register every expected group before the first write can be superseded.
    expected = [
        (name, writer.active_models[name], play)
        for play in official_odds
        for name in MODEL_MARKETS
        if name in writer.active_models and supports_market(name, play)
    ]
    counts: dict[str, Any] = {
        "expected": len(expected),
        "completed": 0,
        "expected_models": expected,
        "completed_groups": [],
        "skipped": [],
    }
    output_group_counts["derived"] = counts
    stored = 0
    for play, odds in official_odds.items():
        prices = {opt: value[1] for opt, value in odds.items()}
        market = normalize_probabilities(prices)
        results: dict[str, Distribution] = {}
        if "market_baseline" in writer.active_models:
            results["market_baseline"] = market
        options = set(odds)
        for name, raw in writer.matrices.items():
            if name in writer.active_models and supports_market(name, play):
                results[name] = _derive_probabilities(play, raw, options)
        stored += writer.publish(
            play,
            prices,
            {k: v[0] for k, v in odds.items()},
            {k: v[2] for k, v in odds.items()},
            market,
            results,
            counts,
        )
    return stored
