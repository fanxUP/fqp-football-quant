"""Model and recommendation storage layer.

CRUD for Stage 4 tables:
  - model_predictions
  - model_committee_votes
  - simulation_tickets + simulation_ticket_items

Same psycopg2 pattern as official_storage.py and feature_storage.py.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from typing import Any

from scripts.agents.human_review_gate import assert_recommendation_publishable
from scripts.business_time import business_now

MAX_SINGLE_TICKET_MULTIPLE = 50
# model_predictions.fair_odds is NUMERIC(10,4). Very small valid
# probabilities still belong in history even when their reciprocal cannot fit.
MAX_STORABLE_FAIR_ODDS = 999_999.9999


def safe_fair_odds(model_probability: float) -> float | None:
    """Return a representable fair odd without changing the model probability."""
    if not math.isfinite(model_probability) or model_probability <= 0:
        return None
    fair_odds = 1.0 / model_probability
    if not math.isfinite(fair_odds) or fair_odds > MAX_STORABLE_FAIR_ODDS:
        return None
    return round(fair_odds, 4)


def _now() -> str:
    return business_now().replace(tzinfo=None).isoformat(timespec="seconds")


_REQUIRED_VALID_PREDICTION_FIELDS = (
    "odds_snapshot_id",
    "feature_snapshot_id",
    "model_probability",
    "market_probability",
    "break_even_probability",
    "market_edge",
    "breakeven_edge",
    "ev",
)


def _validate_prediction_payload(pred: dict) -> None:
    """Fail closed when a publishable prediction lacks auditable evidence."""
    if "validation_status" not in pred or "calculation_version" not in pred:
        raise ValueError("预测必须显式声明校验状态和计算版本")

    if pred["calculation_version"] == "legacy":
        raise ValueError("不允许写入 legacy 预测")

    if pred["validation_status"] != "valid":
        return

    missing = [name for name in _REQUIRED_VALID_PREDICTION_FIELDS if pred.get(name) is None]
    if missing:
        raise ValueError(f"有效预测缺少必要证据: {', '.join(missing)}")

    for name in ("model_probability", "market_probability", "break_even_probability"):
        value = float(pred[name])
        if not 0.0 <= value <= 1.0:
            raise ValueError(f"{name} 必须在 0~1 之间")


# ---------------------------------------------------------------------------
# model_predictions (append-only — each run creates new predictions)
# ---------------------------------------------------------------------------


def store_model_prediction(
    conn: Any,
    pred: dict,
    *,
    commit: bool = True,
    bound_input_fence: Mapping[str, Any] | None = None,
) -> int | None:
    """Insert a prediction row; callers may defer commit for a full output group."""
    _validate_prediction_payload(pred)
    reason = dict(pred.get("uncertainty_reason") or {})
    if "input_fence" in pred:
        token = pred["input_fence"]
        if bound_input_fence is None:
            from scripts.prediction_input_fence import bind_prediction_input_fence

            bound_input_fence = bind_prediction_input_fence(
                conn,
                pred["match_id"],
                token,
                odds_snapshot_id=pred.get("odds_snapshot_id"),
            )
        else:
            if not isinstance(bound_input_fence, Mapping) or bound_input_fence != token.payload():
                raise ValueError("bound prediction input fence does not match its internal token")
        if "input_fence" in reason and reason["input_fence"] != dict(bound_input_fence):
            raise ValueError("prediction input fence evidence differs from its bound token")
        reason["input_fence"] = dict(bound_input_fence)
    elif bound_input_fence is not None:
        raise ValueError("bound prediction input fence requires its internal token")
    elif "input_fence" in reason:
        raise ValueError("input_fence is reserved for the internal pre-computation token")
    sql = """
        INSERT INTO model_predictions (
            match_id, model_version_id, odds_snapshot_id, feature_snapshot_id, predict_time,
            play_type, option_code,
            raw_model_probability, model_probability, market_probability,
            probability_lower_bound, probability_upper_bound,
            uncertainty_score, adjusted_probability,
            fair_odds, ev, confidence_score, risk_score,
            break_even_probability, market_edge, breakeven_edge,
            validation_status, validation_errors, calculation_version,
            uncertainty_reason, created_at
        ) VALUES (
            %(match_id)s, %(model_version_id)s, %(odds_snapshot_id)s, %(feature_snapshot_id)s, %(predict_time)s,
            %(play_type)s, %(option_code)s,
            %(raw_model_probability)s, %(model_probability)s, %(market_probability)s,
            %(probability_lower_bound)s, %(probability_upper_bound)s,
            %(uncertainty_score)s, %(adjusted_probability)s,
            %(fair_odds)s, %(ev)s, %(confidence_score)s, %(risk_score)s,
            %(break_even_probability)s, %(market_edge)s, %(breakeven_edge)s,
            %(validation_status)s, %(validation_errors)s, %(calculation_version)s,
            %(uncertainty_reason)s, now()
        )
        RETURNING id
    """
    with conn.cursor() as cur:
        cur.execute(
            sql,
            {
                "match_id": pred["match_id"],
                "model_version_id": pred["model_version_id"],
                "odds_snapshot_id": pred.get("odds_snapshot_id"),
                "feature_snapshot_id": pred.get("feature_snapshot_id"),
                "predict_time": pred.get("predict_time", _now()),
                "play_type": pred["play_type"],
                "option_code": pred["option_code"],
                "raw_model_probability": pred.get(
                    "raw_model_probability", pred.get("model_probability")
                ),
                "model_probability": pred.get("model_probability"),
                "market_probability": pred.get("market_probability"),
                "probability_lower_bound": pred.get("probability_lower_bound"),
                "probability_upper_bound": pred.get("probability_upper_bound"),
                "uncertainty_score": pred.get("uncertainty_score"),
                "adjusted_probability": pred.get("adjusted_probability"),
                "fair_odds": pred.get("fair_odds"),
                "ev": pred.get("ev"),
                "confidence_score": pred.get("confidence_score"),
                "risk_score": pred.get("risk_score"),
                "break_even_probability": pred.get("break_even_probability"),
                "market_edge": pred.get("market_edge"),
                "breakeven_edge": pred.get("breakeven_edge"),
                "validation_status": pred["validation_status"],
                "validation_errors": json.dumps(
                    pred.get("validation_errors", []), ensure_ascii=False
                ),
                "calculation_version": pred["calculation_version"],
                "uncertainty_reason": json.dumps(reason, ensure_ascii=False),
            },
        )
        row = cur.fetchone()
    if commit:
        conn.commit()
    return row[0] if row else None


# ---------------------------------------------------------------------------
# model_committee_votes
# ---------------------------------------------------------------------------


def store_committee_vote(conn: Any, vote: dict) -> int | None:
    """Insert a committee vote row. Returns the new id."""
    sql = """
        INSERT INTO model_committee_votes (
            match_id, play_type, option_code, prediction_time,
            model_version_id, model_name,
            model_probability, vote_direction, vote_weight, created_at
        ) VALUES (
            %(match_id)s, %(play_type)s, %(option_code)s, %(prediction_time)s,
            %(model_version_id)s, %(model_name)s,
            %(model_probability)s, %(vote_direction)s, %(vote_weight)s, now()
        )
        RETURNING id
    """
    with conn.cursor() as cur:
        cur.execute(
            sql,
            {
                "match_id": vote["match_id"],
                "play_type": vote["play_type"],
                "option_code": vote["option_code"],
                "prediction_time": vote.get("prediction_time", _now()),
                "model_version_id": vote.get("model_version_id"),
                "model_name": vote["model_name"],
                "model_probability": vote.get("model_probability"),
                "vote_direction": vote.get("vote_direction"),
                "vote_weight": vote.get("vote_weight", 1.0),
            },
        )
        row = cur.fetchone()
    conn.commit()
    return row[0] if row else None


# ---------------------------------------------------------------------------
# simulation_tickets + simulation_ticket_items
# ---------------------------------------------------------------------------


def store_simulation_ticket(
    conn: Any,
    ticket: dict,
    items: list[dict],
    *,
    budget_plan_id: int | None = None,
    commit: bool = True,
) -> int | None:
    """Insert a ticket and its items, optionally inside a caller-owned transaction."""
    if not items:
        if commit:
            conn.rollback()
        return None
    try:
        multiple = int(ticket.get("multiple", 1))
    except TypeError, ValueError:
        if commit:
            conn.rollback()
        return None
    if not 1 <= multiple <= MAX_SINGLE_TICKET_MULTIPLE:
        if commit:
            conn.rollback()
        return None

    with conn.cursor() as cur:
        # 1. Get today's budget plan
        if budget_plan_id is None:
            cur.execute(
                """SELECT id FROM daily_budget_plans
                   WHERE plan_date = timezone('Asia/Shanghai', NOW())::date
                   LIMIT 1"""
            )
            plan_row = cur.fetchone()
            budget_plan_id = plan_row[0] if plan_row else None

        # 2. Insert ticket
        cur.execute(
            """
            INSERT INTO simulation_tickets (
                budget_plan_id, strategy_pool, ticket_type, pass_type,
                suggested_stake, multiple, estimated_return, max_return,
                expected_value, risk_level, ticket_status, bet_count, rule_metadata, created_at
            ) VALUES (
                %(budget_plan_id)s, %(strategy_pool)s, %(ticket_type)s, %(pass_type)s,
                %(suggested_stake)s, %(multiple)s, %(estimated_return)s, %(max_return)s,
                %(expected_value)s, %(risk_level)s, %(ticket_status)s, %(bet_count)s, %(rule_metadata)s, now()
            )
            RETURNING id
            """,
            {
                "budget_plan_id": budget_plan_id,
                "strategy_pool": ticket.get("strategy_pool", "main"),
                "ticket_type": ticket.get("ticket_type", "single"),
                "pass_type": ticket.get("pass_type", "single"),
                "suggested_stake": ticket["suggested_stake"],
                "multiple": multiple,
                "estimated_return": ticket.get("estimated_return"),
                "max_return": ticket.get("max_return"),
                "expected_value": ticket.get("expected_value"),
                "risk_level": ticket.get("risk_level", "medium"),
                "ticket_status": ticket.get("ticket_status", "generated"),
                "bet_count": ticket.get("bet_count", 1),
                "rule_metadata": json.dumps(ticket.get("rule_metadata", {}), ensure_ascii=False),
            },
        )
        row = cur.fetchone()
        if not row:
            if commit:
                conn.rollback()
            return None
        ticket_id = row[0]

        # 3. Insert ticket items
        for item in items:
            cur.execute(
                """
                INSERT INTO simulation_ticket_items (
                    ticket_id, match_id, odds_snapshot_id, model_prediction_id, feature_snapshot_id,
                    play_type, option_code, option_name,
                    sp_value, model_probability, market_probability,
                    ev, confidence_score, risk_score, odds_source, created_at
                ) VALUES (
                    %(ticket_id)s, %(match_id)s, %(odds_snapshot_id)s, %(model_prediction_id)s, %(feature_snapshot_id)s,
                    %(play_type)s, %(option_code)s, %(option_name)s,
                    %(sp_value)s, %(model_probability)s, %(market_probability)s,
                    %(ev)s, %(confidence_score)s, %(risk_score)s, %(odds_source)s, now()
                )
                """,
                {
                    "ticket_id": ticket_id,
                    "match_id": item["match_id"],
                    "odds_snapshot_id": item.get("odds_snapshot_id"),
                    "model_prediction_id": item.get("model_prediction_id"),
                    "feature_snapshot_id": item.get("feature_snapshot_id"),
                    "play_type": item["play_type"],
                    "option_code": item["option_code"],
                    "option_name": item.get("option_name", item["option_code"]),
                    "sp_value": item["sp_value"],
                    "model_probability": item.get("model_probability"),
                    "market_probability": item.get("market_probability"),
                    "ev": item.get("ev"),
                    "confidence_score": item.get("confidence_score"),
                    "risk_score": item.get("risk_score"),
                    "odds_source": item.get(
                        "odds_source",
                        "official" if item.get("odds_snapshot_id") else "synthetic_model",
                    ),
                },
            )

    if commit:
        conn.commit()
    return ticket_id


def activate_simulation_ticket(conn: Any, ticket_id: int, review_status: str | None) -> bool:
    """Activate a generated ticket only after Risk/human approval."""
    assert_recommendation_publishable(review_status)
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE simulation_tickets
               SET ticket_status = 'activated'
               WHERE id = %s AND ticket_status = 'generated'
               RETURNING id""",
            (ticket_id,),
        )
        row = cur.fetchone()
    conn.commit()
    return bool(row)
