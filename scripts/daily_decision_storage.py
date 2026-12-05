"""Persistence for the Agent's daily recommendation decision."""

from __future__ import annotations

from datetime import date
from typing import Any

from scripts.competition_storage import AGENT_DAILY_BUDGET

TERMINAL_DECISION_STATUSES = {"purchased", "abstained", "failed"}
DECISION_STATUSES = TERMINAL_DECISION_STATUSES | {"waiting_prediction", "insufficient_conditions"}


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def upsert_agent_daily_decision(
    conn: Any,
    decision_date: date,
    status: str,
    total_stake: float,
    reason: str,
    *,
    commit: bool = True,
) -> None:
    """Store a single auditable decision for the business date."""
    if status not in DECISION_STATUSES:
        raise ValueError(f"unsupported decision status: {status}")
    stake = max(0.0, min(float(total_stake), AGENT_DAILY_BUDGET))
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO daily_budget_plans AS plan (
                plan_date, total_budget, suggested_stake, unused_budget,
                risk_mode, reason, status, created_at, updated_at
            ) VALUES (
                %(decision_date)s, %(total_budget)s, %(total_stake)s, %(unused_budget)s,
                'balanced', %(reason)s, %(status)s, now(), now()
            )
            ON CONFLICT (plan_date) DO UPDATE SET
                total_budget = EXCLUDED.total_budget,
                suggested_stake = EXCLUDED.suggested_stake,
                unused_budget = EXCLUDED.unused_budget,
                reason = EXCLUDED.reason,
                status = EXCLUDED.status,
                updated_at = now()
            WHERE (plan.status, plan.suggested_stake, plan.reason)
                  IS DISTINCT FROM (EXCLUDED.status, EXCLUDED.suggested_stake, EXCLUDED.reason)
              AND (
                  EXCLUDED.status <> 'failed'
                  OR (
                      COALESCE(plan.status, '') NOT IN ('purchased', 'abstained')
                      AND COALESCE(plan.suggested_stake, 0) = 0
                      AND NOT EXISTS (
                          SELECT 1 FROM simulation_tickets st WHERE st.budget_plan_id = plan.id
                      )
                  )
              )
            """,
            {
                "decision_date": decision_date,
                "total_budget": AGENT_DAILY_BUDGET,
                "total_stake": stake,
                "unused_budget": AGENT_DAILY_BUDGET - stake,
                "reason": reason[:1000],
                "status": status,
            },
        )
    if commit:
        conn.commit()


def list_agent_daily_decisions(
    conn: Any, limit: int = 14, *, include_pending: bool = False
) -> list[dict[str, Any]]:
    """Return recent daily decision states, newest first."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT plan_date, total_budget, suggested_stake, unused_budget,
                   status, reason, updated_at,
                   CASE
                       WHEN EXISTS (
                           SELECT 1 FROM simulation_tickets st
                           WHERE st.budget_plan_id = daily_budget_plans.id
                             AND COALESCE(st.ticket_type, '') <> 'training_observation'
                             AND COALESCE(st.strategy_pool, '') NOT LIKE '%%observation%%'
                       ) THEN 'formal'
                       WHEN EXISTS (
                           SELECT 1 FROM simulation_tickets st
                           WHERE st.budget_plan_id = daily_budget_plans.id
                             AND (
                                 st.ticket_type = 'training_observation'
                                 OR COALESCE(st.strategy_pool, '') LIKE '%%observation%%'
                             )
                       ) THEN 'observation'
                       ELSE 'none'
                   END AS decision_type
            FROM daily_budget_plans
            WHERE status = ANY(%(statuses)s)
            ORDER BY plan_date DESC
            LIMIT %(limit)s
            """,
            {
                "limit": limit,
                "statuses": sorted(
                    DECISION_STATUSES if include_pending else TERMINAL_DECISION_STATUSES
                ),
            },
        )
        rows = cur.fetchall()
    return [
        {
            "decisionDate": _iso(row[0]),
            "status": row[4],
            "totalBudget": float(row[1] or 0),
            "totalStake": float(row[2] or 0),
            "unusedBudget": float(row[3] or 0),
            "reason": row[5] or "",
            "updatedAt": _iso(row[6]),
            "decisionType": row[7],
        }
        for row in rows
    ]
