"""Explicit markets and descriptive disagreement, without a calibration claim."""

from __future__ import annotations

import math
from typing import Any

INACTIVE_MODELS = frozenset(
    {
        "bivariate_poisson",
        "glicko2_rating",
        "bayesian_form",
        "negative_binomial_shadow",
        "knn_shadow",
        "hist_gradient_boosting_shadow",
        "random_forest_shadow",
        "adaboost_shadow",
        "naive_bayes_shadow",
        "svm_shadow",
        "mlp_shadow",
        "xgboost_shadow",
        "extra_trees_shadow",
        "lda_shadow",
        "logistic_shadow",
    }
)

# These are conservative source groups, not proof of statistical independence.
MODEL_FAMILIES = {
    "maher_poisson": "maher_goal_rates",
    "dixon_coles": "maher_goal_rates",
    "elo_rating": "historical_ratings",
}
MODEL_MARKETS = {
    "market_baseline": ("spf", "rqspf", "bf", "zjq", "bqc"),
    **{name: ("spf",) for name in MODEL_FAMILIES},
    "maher_poisson": ("spf", "rqspf", "bf", "zjq"),
    "dixon_coles": ("spf", "rqspf", "bf", "zjq"),
}


def supports_market(model: str, play_type: str, handicap: float | None = None) -> bool:
    if play_type not in MODEL_MARKETS.get(model, ()):
        return False
    if play_type == "rqspf" and model != "market_baseline":
        return handicap is not None and math.isfinite(handicap) and handicap.is_integer()
    return True


def disagreement_diagnostic(
    probabilities: dict[str, dict[str, float]],
    eligible: list[str],
    option: str,
) -> dict[str, Any]:
    """Equal weight per eligible family; fewer than two families means unknown."""
    families: dict[str, list[float]] = {}
    models = []
    for model in eligible:
        distribution = probabilities.get(model, {})
        family = MODEL_FAMILIES.get(model)
        value = distribution.get(option)
        if family is None or value is None or not math.isfinite(value) or not 0 <= value <= 1:
            continue
        families.setdefault(family, []).append(value)
        models.append(model)
    values = [sum(v) / len(v) for v in families.values()]
    std = None
    if len(values) >= 2:
        mean = sum(values) / len(values)
        std = round((sum((v - mean) ** 2 for v in values) / len(values)) ** 0.5, 6)
    return {
        "kind": "family_disagreement_not_confidence",
        "model_std": std,
        "family_count": len(families),
        "families": sorted(families),
        "models": sorted(models),
        "status": "measured" if std is not None else "insufficient_families",
        "calibration": "not_available",
    }


def disagreement_models(
    active_models: dict[str, int],
    independence: dict[str, bool],
    rollout_modes: dict[str, str],
    validated_models: set[str],
) -> list[str]:
    return sorted(
        name
        for name in validated_models
        if name in active_models
        and name in MODEL_FAMILIES
        and independence.get(name, False)
        and rollout_modes.get(name, "live") == "live"
    )
