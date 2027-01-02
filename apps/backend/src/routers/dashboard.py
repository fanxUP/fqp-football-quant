"""FQP Dashboard API — aggregated data views for data visualization."""

from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from apps.backend.src.db import get_db
from apps.backend.src.services.odds_movement import list_odds_movements
from apps.backend.src.services.prediction_source import TODAY_SQL
from apps.backend.src.services.read_performance import ReadSnapshotCache
from scripts.business_time import business_now
from scripts.sporttery_sales import get_sporttery_sales_window

router = APIRouter(tags=["dashboard"])
_read_snapshots = ReadSnapshotCache()


def _meta(source: str) -> dict:
    return {
        "updated_at": business_now().isoformat(timespec="seconds"),
        "source": source,
    }


def _empty(title: str, reason: str = "暂无数据") -> dict:
    return {
        "chart_type": "empty",
        "title": title,
        "empty": True,
        "empty_reason": reason,
        "series": [],
        "meta": _meta("view"),
    }


# ---------------------------------------------------------------------------
# GET /api/dashboard/today — KPI summary for homepage
# ---------------------------------------------------------------------------
@router.get("/api/dashboard/today")
def get_today_summary():
    key = f"today:{business_now().date().isoformat()}"
    summary = _read_snapshots.get(key, _read_today_summary, ttl_seconds=20)
    # Sales boundaries must remain current even on a KPI cache hit.
    summary["data"]["extras"]["sales_window"] = get_sporttery_sales_window().as_dict()
    return summary


def _read_today_summary():
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(TODAY_SQL)
                row = cur.fetchone()
                columns = [desc[0] for desc in cur.description]
    except Exception as exc:
        raise HTTPException(503, "今日总览暂时无法读取，请稍后重试") from exc

    if not row:
        raise HTTPException(503, "今日总览尚无可读取的统计")

    data = dict(zip(columns, row, strict=False))
    return {
        "code": 0,
        "data": {
            "chart_type": "kpi",
            "title": "今日总览",
            "empty": False,
            "kpis": [
                {
                    "key": "match_count",
                    "label": "在售比赛",
                    "value": data.get("match_count", 0),
                },
                {
                    "key": "predicted_match_count",
                    "label": "已预测比赛",
                    "value": data.get("predicted_match_count", 0),
                },
                *[
                    {"key": key, "label": label, "value": data[key]}
                    for key, label in (
                        ("baseline_count", "仅市场基线"),
                        ("independent_count", "有独立判断"),
                        ("non_independent_count", "含派生或回退且无独立判断"),
                        ("unknown_count", "来源待核"),
                    )
                    if key in data
                ],
                {
                    "key": "ai_stake_today",
                    "label": "AI 模拟投入",
                    "value": float(data.get("ai_stake_today", 0)),
                    "prefix": "¥",
                },
                {
                    "key": "pending_settlement_count",
                    "label": "待开奖",
                    "value": data.get("pending_settlement_count", 0),
                },
            ],
            "meta": _meta("v_dashboard_today_summary"),
            "extras": {
                "business_date": str(data.get("business_date", "")),
            },
        },
    }


@router.get("/api/dashboard/odds/movements")
def get_odds_movements(
    scope: Literal["current", "history"] = Query("current"),
    business_date: str | None = Query(None),
    play_type: Literal["spf", "rqspf", "bf", "zjq", "bqc"] = Query("spf"),
    resolution: Literal["raw", "hour"] = Query("raw"),
    limit: int = Query(200, ge=1, le=200),
    include_reference: bool = Query(False),
):
    """Return all date-scoped matches and their selected-play odds in one request."""
    if scope == "history" and not business_date:
        raise HTTPException(status_code=422, detail="历史走势必须指定 business_date")
    if business_date:
        try:
            date.fromisoformat(business_date)
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail="business_date 格式必须为 YYYY-MM-DD"
            ) from exc
    return list_odds_movements(
        scope=scope,
        business_date=business_date,
        play_type=play_type,
        resolution=resolution,
        limit=limit,
        include_reference=include_reference,
    )


# ---------------------------------------------------------------------------
# GET /api/dashboard/backtest/equity — backtest equity curves
# ---------------------------------------------------------------------------
@router.get("/api/dashboard/backtest/equity")
def get_backtest_equity(
    run_id: int = Query(..., description="回测运行 ID"),
    model_name: str | None = Query(None, description="模型名称（可选）"),
):
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                if model_name:
                    cur.execute(
                        """SELECT * FROM v_dashboard_backtest_equity
                           WHERE run_id = %s AND model_name = %s
                           ORDER BY window_index""",
                        (run_id, model_name),
                    )
                else:
                    cur.execute(
                        """SELECT * FROM v_dashboard_backtest_equity
                           WHERE run_id = %s
                           ORDER BY window_index""",
                        (run_id,),
                    )
                rows = cur.fetchall()
                columns = [desc[0] for desc in cur.description]
    except Exception:
        return _empty("回测资金曲线", "无法读取回测视图")

    if not rows:
        return _empty("回测资金曲线", "该回测运行暂无数据")

    series = [dict(zip(columns, r, strict=False)) for r in rows]
    return {
        "code": 0,
        "data": {
            "chart_type": "mixed",
            "title": "回测资金曲线",
            "empty": False,
            "series": series,
            "meta": _meta("v_dashboard_backtest_equity"),
        },
    }
