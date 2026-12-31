"""Record up to five positive-EV singles per day, one virtual unit each."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from math import isfinite
from typing import Any, NamedTuple

from apps.backend.src.db import get_db
from scripts.agents.task_queue import finish_tracked_job, start_tracked_job
from scripts.daily_decision_storage import AGENT_DAILY_BUDGET, upsert_agent_daily_decision
from scripts.model_storage import store_simulation_ticket
from scripts.prediction_input_fence import CURRENT_PREDICTION_INPUT_SQL
from scripts.recommendation_checks import checks_available, save_check
from scripts.recommendation_prediction_loader import (
    archive_missing_predictions,
    has_sellable_recommendation_markets,
    load_actionable_predictions,
)
from scripts.simulator_calculator import payout_cap
from scripts.sporttery_collection_health import CollectionIssue, get_sporttery_collection_issues
from scripts.sporttery_sales import SportterySalesWindow, get_sporttery_sales_window

ALL_MODELS = [
    "fixture_independent",
    "market_baseline",
    "elo_rating",
    "dixon_coles",
    "maher_poisson",
]
MIN_EVIDENCE_QUALITY = 30
STAKE_UNIT = 2.0
MAX_DAILY_SELECTIONS = min(5, int(AGENT_DAILY_BUDGET / STAKE_UNIT))
logger = logging.getLogger(__name__)


@dataclass
class CandidatePool:
    status: str
    note: str
    candidates: list[dict[str, Any]] = field(default_factory=list)
    match_check: str | None = None
    value_candidates: list[dict[str, Any]] = field(default_factory=list)


class LockedBudgetPlan(NamedTuple):
    id: int
    status: str | None
    budget_allocated: bool
    reason: str | None
    has_tickets: bool


def _prediction_sp_value(prediction_row: tuple[Any, ...]) -> float:
    """Read SP from the fixed actionable-prediction query layout."""
    value = prediction_row[16]
    return float(value or 0) if value else 0.0


def _market_sp_quality(
    predictions: list[tuple[Any, ...]],
) -> dict[tuple[int, str], bool]:
    """Reject missing or obviously duplicated odds within one market."""
    market_values: dict[tuple[int, str], dict[str, float]] = {}
    for prediction in predictions:
        market_key = (prediction[1], prediction[3])
        market_values.setdefault(market_key, {})[prediction[4]] = _prediction_sp_value(prediction)

    quality: dict[tuple[int, str], bool] = {}
    for market_key, option_values in market_values.items():
        values = list(option_values.values())
        quality[market_key] = not (
            any(value <= 0 for value in values) or (len(values) >= 2 and len(set(values)) == 1)
        )
    return quality


def _load_prediction_feature_quality(
    conn: Any,
    predictions: list[tuple[Any, ...]],
) -> dict[int, float]:
    """Load only the immutable feature snapshots bound to predictions."""
    snapshot_ids = sorted({int(row[11]) for row in predictions if row[11] is not None})
    if not snapshot_ids:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, data_completeness_score
            FROM match_feature_snapshots
            WHERE id = ANY(%s)
            """,
            (snapshot_ids,),
        )
        return {int(row[0]): float(row[1] or 0) for row in cur.fetchall()}


def _select_daily_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Check EV only after identifying each market favorite."""
    by_market: dict[tuple[int, str], dict[str, Any]] = {}
    for candidate in candidates:
        key = (candidate["match_id"], candidate["play_type"])
        current = by_market.get(key)
        if current is None or candidate["model_probability"] > current["model_probability"]:
            by_market[key] = candidate

    def rank(item: dict[str, Any]) -> tuple[float, float]:
        return item["ev"], item["model_probability"]

    by_match: dict[int, dict[str, Any]] = {}
    for item in by_market.values():
        if not (isfinite(item["ev"]) and item["ev"] > 0):
            continue
        current = by_match.get(item["match_id"])
        if current is None or rank(item) > rank(current):
            by_match[item["match_id"]] = item
    return sorted(by_match.values(), key=rank, reverse=True)


def _build_virtual_recommendation_tickets(pool: CandidatePool) -> list[dict[str, Any]]:
    if pool.status != "ready":
        return []
    planned = []
    for pick in pool.candidates[:MAX_DAILY_SELECTIONS]:
        sp, ev = pick["sp_value"], pick["ev"]
        if not (isfinite(sp) and sp > 1 and isfinite(ev) and ev > 0):
            return []
        prize = round(min(STAKE_UNIT * sp, payout_cap(1)), 2)
        ticket = {
            "strategy_pool": "agent_virtual_recommendation",
            "ticket_type": "virtual_recommendation",
            "pass_type": "single",
            "bet_count": 1,
            "multiple": 1,
            "suggested_stake": STAKE_UNIT,
            "estimated_return": prize,
            "max_return": prize,
            "expected_value": round(ev, 4),
            "risk_level": "reference",
            "ticket_status": "generated",
            "rule_metadata": {
                "source": "sporttery_rules",
                "user_decides_real_purchase": True,
            },
        }
        planned.append({"ticket": ticket, "items": [pick]})
    return planned


def _option_label(code: str, play_type: str = "spf") -> str:
    if play_type == "bqc" and len(code) == 2:
        labels = {"3": "胜", "1": "平", "0": "负"}
        return f"{labels.get(code[0], code[0])}{labels.get(code[1], code[1])}"
    if play_type == "zjq":
        return "7+球" if code in {"7", "7+"} else f"{code}球"
    if play_type == "bf":
        return code.replace("_h", "其他胜").replace("_d", "其他平").replace("_a", "其他负")
    if play_type == "rqspf":
        return {"3": "让胜", "1": "让平", "0": "让负"}.get(code, code)
    return {"3": "主胜", "1": "平", "0": "客胜"}.get(code, code)


def _make_item(candidate: dict[str, Any]) -> dict[str, Any]:
    return {
        **candidate,
        "model_prediction_id": candidate["prediction_id"],
        "odds_source": "official",
    }


def _load_reusable_ticket_summary(conn: Any, plan_id: int) -> tuple[int, float]:
    """Reuse only today's tickets whose evidence is still independently valid."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(*), COALESCE(SUM(st.suggested_stake), 0)
            FROM simulation_tickets st
            WHERE st.budget_plan_id = %(plan_id)s
              AND st.ticket_status <> 'invalid'
              AND EXISTS (
                  SELECT 1
                  FROM simulation_ticket_items sti
                  WHERE sti.ticket_id = st.id
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM simulation_ticket_items sti
                  JOIN model_predictions mp ON mp.id = sti.model_prediction_id
                  JOIN model_versions mv ON mv.id = mp.model_version_id
                  JOIN match_feature_snapshots mfs
                    ON mfs.id = COALESCE(sti.feature_snapshot_id, mp.feature_snapshot_id)
                  WHERE sti.ticket_id = st.id
                    AND (
                        mv.is_active IS NOT true
                        OR mp.validation_status <> 'valid'
                        OR mfs.data_completeness_score < %(min_quality)s
                        OR COALESCE(
                            (mp.uncertainty_reason->>'model_independent')::boolean,
                            false
                        ) IS NOT true
                    )
              )
            """,
            {"plan_id": plan_id, "min_quality": MIN_EVIDENCE_QUALITY},
        )
        count, stake = cur.fetchone()
    return int(count or 0), float(stake or 0)


def _has_outdated_ticket_inputs(conn: Any, plan_id: int) -> bool:
    """Keep existing tickets/ledgers intact; do not spend today's budget again."""
    with conn.cursor() as cur:
        cur.execute(
            f"""SELECT EXISTS (
                SELECT 1 FROM simulation_tickets st
                JOIN simulation_ticket_items sti ON sti.ticket_id=st.id
                JOIN model_predictions mp ON mp.id=sti.model_prediction_id
                WHERE st.budget_plan_id=%s
                    AND st.ticket_status<>'invalid'
                    AND st.strategy_pool='agent_virtual_recommendation'
                    AND NOT ({CURRENT_PREDICTION_INPUT_SQL})
            )""",
            (plan_id,),
        )
        return bool(cur.fetchone()[0])


def _parse_candidates(
    predictions: list[tuple[Any, ...]],
    quality_map: dict[int, float],
    market_quality: dict[tuple[int, str], bool],
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for prediction in predictions:
        feature_snapshot_id = prediction[11]
        quality = quality_map.get(int(feature_snapshot_id), 0) if feature_snapshot_id else 0
        match_id = prediction[1]
        play_type = prediction[3]
        if quality < MIN_EVIDENCE_QUALITY or not market_quality.get((match_id, play_type), False):
            continue
        handicap = prediction[18] if len(prediction) > 18 else None
        candidates.append(
            {
                "prediction_id": prediction[0],
                "match_id": match_id,
                "play_type": play_type,
                "option_code": prediction[4],
                "option_name": _option_label(prediction[4], play_type),
                "model_probability": float(prediction[5] or 0),
                "market_probability": float(prediction[6] or 0),
                "ev": float(prediction[7] or 0),
                "confidence_score": float(prediction[8]) if prediction[8] is not None else None,
                "risk_score": float(prediction[9]) if prediction[9] is not None else None,
                "odds_snapshot_id": prediction[10],
                "feature_snapshot_id": feature_snapshot_id,
                "home_team": prediction[12],
                "away_team": prediction[13],
                "league": prediction[14],
                "sp_value": _prediction_sp_value(prediction),
                "model_name": prediction[17],
                "handicap": float(handicap) if handicap is not None else None,
                "data_quality": quality,
            }
        )
    return candidates


def _explain_current_selection(
    match_id, predictions, market_quality, quality_map, qualified, singles, candidates
) -> tuple[str, str]:
    """Explain this read only, using the full pool before API pagination."""
    rows = [row for row in predictions if row[1] == match_id]
    if not rows:
        return "unknown", "未找到同时符合在售、官方赔率和赛前预测要求的记录，无法确定具体缺哪一项。"
    if not any(item["match_id"] == match_id for item in qualified):
        valid = [row for row in rows if market_quality.get((match_id, row[3]))]
        if not valid:
            return "odds", "本场可查玩法的官方赔率缺失、无效或各选项赔率完全相同，未通过检查。"
        scores = [quality_map.get(int(row[11])) if row[11] else None for row in valid]
        if None in scores:
            return (
                "quality",
                f"赔率通过检查，但预测所用的资料评分缺失或低于 {MIN_EVIDENCE_QUALITY} 分。",
            )
        return (
            "quality",
            f"赔率通过检查，但预测所用的资料最高只有 {max(score for score in scores if score is not None):g} 分，低于 {MIN_EVIDENCE_QUALITY} 分。",
        )
    rank = next((n for n, row in enumerate(candidates, 1) if row["match_id"] == match_id), None)
    if rank is None:
        positive = _select_daily_candidates([x for x in qualified if x["match_id"] == match_id])
        if positive:
            return "single", "已进入价值候选池，正期望玩法不支持单关，不自动拼串关。"
        if any(item["match_id"] == match_id for item in singles):
            return "ev", "本场各单关玩法的首选结果均未通过正期望检查。"
        detail = "即使允许单关，首选结果也未通过正期望检查。"
        return "ev", f"{detail}本场也不支持单关。"
    limit = MAX_DAILY_SELECTIONS
    outcome = "会选中本场" if rank <= limit else "本场排在名额之外"
    return ("quota" if rank > limit else "eligible"), (
        f"本场在 {len(candidates)} 场可单独选择的比赛中排第 {rank}，最多选 {limit} 场，{outcome}。"
    )


def load_recommendation_candidates(
    conn: Any,
    *,
    sales_window: SportterySalesWindow | None = None,
    collection_issues: list[CollectionIssue] | None = None,
    explain_match_id: int | None = None,
    read_receipt: dict | None = None,
    archive: dict[int, dict] | None = None,
) -> CandidatePool:
    """Read current qualifying predictions with the same rules used for virtual tickets."""
    predictions = load_actionable_predictions(conn, ALL_MODELS)
    if read_receipt is not None:
        # Capture the actual query result before eligibility and ticket filtering.
        independent = [r for r in predictions if r[17] == "fixture_independent"]
        read_receipt.update(
            prediction_rows=len(predictions),
            independent_rows=len(independent),
            independent_match_ids=sorted({r[1] for r in independent}),
        )
    missing = archive if archive is not None else {}
    included = {row[1] for row in predictions}
    if archive is not None or (explain_match_id is not None and explain_match_id not in included):
        archive_missing_predictions(conn, missing, included)
    missing_note = missing.get(explain_match_id, {}).get("reason") if explain_match_id else None
    if archive is not None:
        for row in predictions:
            archive[row[1]] = {
                "matchId": row[1],
                "home": row[12],
                "away": row[13],
                "selected": False,
                "reasonCode": "closed",
                "reason": "当时可查的预测没有对应的开放玩法。",
            }
    market_permissions = []
    if predictions:
        match_ids = sorted({prediction[1] for prediction in predictions})
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT match_id, play_type, is_single_allowed
                FROM official_markets
                WHERE match_id = ANY(%s) AND is_open = true
                """,
                (match_ids,),
            )
            market_permissions = cur.fetchall()
        open_markets = {(row[0], row[1]) for row in market_permissions}
        predictions = [row for row in predictions if (row[1], row[3]) in open_markets]
    if not predictions:
        if has_sellable_recommendation_markets(conn):
            return CandidatePool("waiting_prediction", "等待可用赛前预测", match_check=missing_note)
        if collection_issues is None:
            collection_issues = get_sporttery_collection_issues(
                conn, sales_window or get_sporttery_sales_window()
            )
        if collection_issues:
            note = "；".join(issue["message"] for issue in collection_issues)
            return CandidatePool("collection_unavailable", f"{note}，暂无法确认推荐条件")
        return CandidatePool(
            "no_sellable_matches", "暂无符合销售条件的官方在售场次", match_check=missing_note
        )

    market_quality = _market_sp_quality(predictions)
    quality_map = _load_prediction_feature_quality(conn, predictions)
    qualified = _parse_candidates(predictions, quality_map, market_quality)
    single_allowed = {(row[0], row[1]) for row in market_permissions if row[2]}
    singles = [
        item for item in qualified if (item["match_id"], item["play_type"]) in single_allowed
    ]
    values = [
        dict(item, single_allowed=(item["match_id"], item["play_type"]) in single_allowed)
        for item in _select_daily_candidates(qualified)
    ]
    # A different eligible market on the same match can still qualify.
    candidates = _select_daily_candidates(singles)
    if read_receipt is not None:
        # Compare before quota. Never feed hypothetical picks into virtual tickets.
        positive = {x["match_id"] for x in values}
        read_receipt["value_candidate_ids"] = sorted(positive)
        read_receipt["single_blocked_candidate_ids"] = sorted(
            positive - {x["match_id"] for x in candidates}
        )

    def explain(match_id: int) -> tuple[str, str]:
        return _explain_current_selection(
            match_id, predictions, market_quality, quality_map, qualified, singles, candidates
        )

    check = missing_note or (explain(explain_match_id)[1] if explain_match_id is not None else None)
    if archive is not None:
        for match_id in {row[1] for row in predictions}:
            entry = archive[match_id]
            entry["reasonCode"], entry["reason"] = explain(match_id)
        for item in values:
            archive[item["match_id"]]["valuePick"] = {
                key: item[key]
                for key in (
                    "play_type",
                    "option_code",
                    "model_probability",
                    "sp_value",
                    "ev",
                    "single_allowed",
                    "prediction_id",
                    "odds_snapshot_id",
                    "handicap",
                    "model_name",
                    "feature_snapshot_id",
                    "data_quality",
                )
            }
        for candidate in candidates:
            archive[candidate["match_id"]]["pick"] = {
                key: candidate[key]
                for key in (
                    "prediction_id",
                    "odds_snapshot_id",
                    "feature_snapshot_id",
                    "play_type",
                    "option_code",
                    "model_name",
                    "handicap",
                    "model_probability",
                    "sp_value",
                    "ev",
                    "data_quality",
                )
            }
    if candidates:
        return CandidatePool("ready", "", candidates, match_check=check, value_candidates=values)
    if values:
        note = "价值候选仅供观察，正期望玩法无单关资格"
    elif singles:
        note = "暂无首选结果预计回报率为正的单关"
    elif qualified:
        note = "首选结果无正期望，且不支持单关"
    else:
        note = f"官方赔率不可用或模型证据完整度未达到 {MIN_EVIDENCE_QUALITY} 分"
    return CandidatePool(
        "insufficient_conditions", note, match_check=check, value_candidates=values
    )


def _lock_daily_budget_plan(conn: Any, decision_date: date) -> LockedBudgetPlan:
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO daily_budget_plans (
                plan_date, total_budget, suggested_stake, unused_budget, risk_mode, status
            ) VALUES (%s, %s, 0, %s, 'virtual', 'active')
            ON CONFLICT (plan_date) DO NOTHING""",
            (decision_date, AGENT_DAILY_BUDGET, AGENT_DAILY_BUDGET),
        )
        cur.execute(
            """SELECT id, status, COALESCE(suggested_stake, 0) > 0, reason
               FROM daily_budget_plans WHERE plan_date = %s FOR UPDATE""",
            (decision_date,),
        )
        plan_id, status, budget_allocated, reason = cur.fetchone()
        cur.execute(
            "SELECT EXISTS (SELECT 1 FROM simulation_tickets WHERE budget_plan_id = %s)",
            (plan_id,),
        )
        return LockedBudgetPlan(plan_id, status, budget_allocated, reason, cur.fetchone()[0])


def _existing_decision(conn: Any, plan: LockedBudgetPlan) -> dict[str, Any] | None:
    if not (plan.has_tickets or plan.status == "purchased" or plan.budget_allocated):
        return None
    if plan.has_tickets:
        if _has_outdated_ticket_inputs(conn, plan.id):
            return {
                "status": "ok",
                "tickets": 0,
                "quality_status": "input_invalidated",
                "note": "今日历史推荐的输入已更新，保留原记录，本次不重复生成或分配虚拟预算",
            }
        count, stake = _load_reusable_ticket_summary(conn, plan.id)
        if count:
            return {
                "status": "ok",
                "tickets": count,
                "total_stake": stake,
                "reused": True,
                "note": f"今日已存在 {count} 张 Agent 虚拟推荐票，本次不重复创建",
            }
    return {
        "status": "ok",
        "tickets": 0,
        "quality_status": "already_decided",
        "note": "今日虚拟预算已分配",
    }


def _generate_daily_tickets(
    conn: Any, plan_id: int, sales_window: SportterySalesWindow
) -> dict[str, Any]:
    archive: dict[int, dict] | None = {} if checks_available(conn) else None
    if archive is None:
        logger.warning("Recommendation checks unavailable: apply migration 142")
    receipt: dict = {}
    pool = load_recommendation_candidates(
        conn, sales_window=sales_window, archive=archive, read_receipt=receipt
    )
    result = _issue_from_pool(conn, plan_id, sales_window, pool, archive)
    result["prediction_read"] = receipt
    result["pool_status"] = pool.status
    result["candidate_ids"] = sorted({item["match_id"] for item in pool.candidates})
    if archive is not None and result.get("quality_status") != "not_due":
        save_check(conn, sales_window.current_time, result, list(archive.values()))
    return result


def _issue_from_pool(
    conn: Any,
    plan_id: int,
    sales_window: SportterySalesWindow,
    pool: CandidatePool,
    archive: dict[int, dict] | None,
) -> dict[str, Any]:
    decision_date = sales_window.current_time.date()
    if pool.status != "ready" or not pool.candidates:
        return {"status": "ok", "tickets": 0, "quality_status": pool.status, "note": pool.note}
    planned = _build_virtual_recommendation_tickets(pool)
    if not planned:
        return {
            "status": "ok",
            "tickets": 0,
            "quality_status": "insufficient_conditions",
            "note": "单关赔率或预计回报率未通过检查",
        }

    current_window = get_sporttery_sales_window()
    if not current_window.is_open or current_window.current_time.date() != decision_date:
        return {
            "status": "ok",
            "tickets": 0,
            "quality_status": "not_due",
            "note": current_window.message,
        }

    total_stake = 0.0
    for entry in planned:
        ticket = entry["ticket"]
        items = [_make_item(candidate) for candidate in entry["items"]]
        store_simulation_ticket(conn, ticket, items, budget_plan_id=plan_id)
        if archive is not None:
            for candidate in entry["items"]:
                archive[candidate["match_id"]]["selected"] = True
        total_stake += float(ticket["suggested_stake"])
    return {
        "status": "ok",
        "tickets": len(planned),
        "total_stake": round(total_stake, 2),
        "total_budget": AGENT_DAILY_BUDGET,
        "unused": round(AGENT_DAILY_BUDGET - total_stake, 2),
        "candidate_count": len(pool.candidates),
        "note": f"已用 {total_stake:.0f} 元虚拟资金生成 {len(planned)} 张 Agent 推荐票",
    }


def _run_impl(
    dry_run: bool = False, *, sales_window: SportterySalesWindow | None = None
) -> dict[str, Any]:
    if dry_run:
        return {"status": "dry_run", "message": "recommendation candidate (dry run)"}

    sales_window = sales_window or get_sporttery_sales_window()
    if sales_window.current_time < sales_window.opens_at:
        return {
            "status": "ok",
            "tickets": 0,
            "quality_status": "not_due",
            "note": sales_window.message,
            "sales_window": sales_window.as_dict(),
        }

    decision_date = sales_window.current_time.date()
    with get_db() as conn, conn:
        plan = _lock_daily_budget_plan(conn, decision_date)
        existing = _existing_decision(conn, plan)
        if existing is not None:
            return existing

        if sales_window.is_open:
            result = _generate_daily_tickets(conn, plan.id, sales_window)
            if result.get("quality_status") == "not_due":
                return result
            status = "purchased" if result["tickets"] else result["quality_status"]
        else:
            status = "abstained"
            reason = "今日竞彩销售已结束，未生成虚拟推荐票"
            if plan.reason:
                reason = plan.reason if plan.status == "abstained" else f"{reason}。{plan.reason}"
            result = {"status": "ok", "tickets": 0, "quality_status": status, "note": reason}
        upsert_agent_daily_decision(
            conn, decision_date, status, result.get("total_stake", 0), result["note"], commit=False
        )
        return result


def run(
    dry_run: bool = False, *, sales_window: SportterySalesWindow | None = None
) -> dict[str, Any]:
    run_id = None
    sales_window = None if dry_run else (sales_window or get_sporttery_sales_window())
    try:
        run_id = start_tracked_job(
            "recommendation_candidate",
            "recommendation_agent",
            {"dry_run": dry_run, "models": ALL_MODELS},
        )
        result = _run_impl(dry_run=dry_run, sales_window=sales_window)
    except Exception as exc:
        try:
            finish_tracked_job(run_id, "failed", error=str(exc))
            if sales_window is not None and sales_window.is_open:
                with get_db() as conn:
                    upsert_agent_daily_decision(
                        conn,
                        sales_window.current_time.date(),
                        "failed",
                        0,
                        "推荐任务执行失败",
                    )
        except Exception:
            logger.exception("Failed to record recommendation job failure: %s", run_id)
        raise
    finish_tracked_job(run_id, result.get("status", "completed"), {"result": result})
    return result


if __name__ == "__main__":
    import sys

    print(run(dry_run="--dry-run" in sys.argv))
