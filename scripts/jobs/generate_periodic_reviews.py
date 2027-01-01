"""Generate weekly and monthly review rows from daily_reviews."""

from __future__ import annotations

import json
import math
from datetime import date, timedelta
from typing import Any

from apps.backend.src.db import get_db
from apps.backend.src.services.report_performance import build_periodic_performance
from apps.backend.src.services.report_snapshot import (
    build_periodic_research_breakdowns,
    build_periodic_research_metrics,
)
from scripts.business_time import business_today
from scripts.jobs.report_generation import (
    assess_periodic_report_readiness,
    has_completed_report_generation_run,
    upsert_report_generation_run,
)
from scripts.real_ticket_storage import upsert_monthly_review, upsert_weekly_review
from scripts.review_generator import monthly_summary


def _previous_week(today: date | None = None) -> tuple[str, str]:
    base = today or business_today()
    this_monday = base - timedelta(days=base.weekday())
    week_start = this_monday - timedelta(days=7)
    week_end = week_start + timedelta(days=6)
    return week_start.isoformat(), week_end.isoformat()


def _previous_month(today: date | None = None) -> str:
    base = today or business_today()
    first_this_month = base.replace(day=1)
    last_previous_month = first_this_month - timedelta(days=1)
    return last_previous_month.strftime("%Y-%m")


def _aggregate_review_rows(rows: list[tuple]) -> dict[str, float | int]:
    """Aggregate daily P&L with drawdown and losing streaks."""
    total_stake = 0.0
    total_prize = 0.0
    profit_loss = 0.0
    peak = 0.0
    max_drawdown = 0.0
    losing_days = 0
    current_losing_streak = 0
    longest_losing_streak = 0

    for _review_date, stake, prize, daily_profit in sorted(rows, key=lambda row: str(row[0])):
        stake_value = float(stake or 0)
        prize_value = float(prize or 0)
        profit_value = float(daily_profit or 0)
        total_stake += stake_value
        total_prize += prize_value
        profit_loss += profit_value
        peak = max(peak, profit_loss)
        max_drawdown = max(max_drawdown, peak - profit_loss)

        if profit_value < 0:
            losing_days += 1
            current_losing_streak += 1
            longest_losing_streak = max(longest_losing_streak, current_losing_streak)
        else:
            current_losing_streak = 0

    return {
        "total_stake": round(total_stake, 2),
        "total_prize": round(total_prize, 2),
        "profit_loss": round(profit_loss, 2),
        "max_drawdown": round(max_drawdown, 2),
        "losing_days_count": losing_days,
        "longest_losing_streak": longest_losing_streak,
    }


def _load_completed_daily_snapshots(conn: Any, start: str, end: str) -> list[dict[str, Any]]:
    """Read immutable daily snapshots that make up a closed report period."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT period_key, source_snapshot_json
            FROM report_generation_runs
            WHERE report_type = 'daily'
              AND status = 'completed'
              AND period_key::date BETWEEN %s AND %s
            ORDER BY period_key ASC
            """,
            (start, end),
        )
        rows = cur.fetchall()
    snapshots: list[dict[str, Any]] = []
    for period_key, raw_snapshot in rows:
        snapshot = json.loads(raw_snapshot) if isinstance(raw_snapshot, str) else raw_snapshot
        if isinstance(snapshot, dict):
            snapshots.append({"periodKey": str(period_key), **snapshot})
    return snapshots


def _settled_stake(rows: list[tuple], daily: list[dict[str, Any]]) -> float | None:
    """Only combine profits and stakes covering exactly the same archived dates."""
    dates = {str(row[0]) for row in rows}
    if not dates or dates != {day["periodKey"] for day in daily} or len(dates) != len(daily):
        return None
    total = 0.0
    for day in daily:
        review = day.get("dailyReview")
        stake = review.get("settledStake") if isinstance(review, dict) else None
        if (
            isinstance(stake, bool)
            or not isinstance(stake, (int, float))
            or not math.isfinite(stake)
            or stake < 0
        ):
            return None
        total += stake
    return round(total, 2)


def scheduled_weekly() -> dict[str, Any]:
    """Retry missing daily reports through their normal readiness checks."""
    from scripts.jobs.generate_daily_review import run as daily

    start, end = _previous_week()
    with get_db() as conn:
        if has_completed_report_generation_run(conn, report_type="weekly", period_key=start):
            return {"status": "skipped", "reason": "already_completed"}
        readiness = assess_periodic_report_readiness(conn, start=start, end=end)
    for day in readiness["pendingDailyReportDates"]:
        daily(review_date=day)
    return run_weekly(start, end)


def run_weekly(
    week_start: str | None = None, week_end: str | None = None, dry_run: bool = False
) -> dict[str, Any]:
    if dry_run:
        return {"status": "dry_run", "message": "generate weekly review (dry run)"}
    start, end = (week_start, week_end) if week_start and week_end else _previous_week()
    return _generate_period(start, end)


def run_monthly(month: str | None = None, dry_run: bool = False) -> dict[str, Any]:
    if dry_run:
        return {"status": "dry_run", "message": "generate monthly review (dry run)"}
    target = month or _previous_month()
    start = date.fromisoformat(f"{target}-01")
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return _generate_period(start.isoformat(), end.isoformat(), month=target)


def _generate_period(start: str, end: str, *, month: str | None = None) -> dict[str, Any]:
    kind = "monthly" if month else "weekly"
    key = month or start
    dates = {"month": month} if month else {"week_start": start, "week_end": end}
    with get_db() as conn:
        if has_completed_report_generation_run(conn, report_type=kind, period_key=key):
            return {"status": "skipped", **dates, "reason": "already_completed"}
        readiness = assess_periodic_report_readiness(conn, start=start, end=end)
        if not readiness["canGenerate"]:
            upsert_report_generation_run(
                conn,
                report_type=kind,
                period_key=key,
                status=readiness["status"],
                readiness=readiness,
            )
            return {"status": readiness["status"], **dates, "readiness": readiness}

        daily = _load_completed_daily_snapshots(conn, start, end)
        with conn.cursor() as cur:
            cur.execute(
                """SELECT review_date, actual_stake, real_prize, real_profit_loss
                   FROM daily_reviews WHERE review_date BETWEEN %s AND %s ORDER BY review_date""",
                (start, end),
            )
            rows = cur.fetchall()
        totals = _aggregate_review_rows(rows)
        settled = _settled_stake(rows, daily)
        roi = round(totals["profit_loss"] / settled, 4) if settled else None
        aggregate = {**totals, "settled_stake": settled, "roi": roi}
        performance = build_periodic_performance(daily)
        data: dict[str, Any] = {**dates, **aggregate}
        if month:
            data["model_calibration_score"] = performance["performanceMetrics"]["calibrationError"]
            data["summary_text"] = monthly_summary(data)
            review_id = upsert_monthly_review(conn, data)
        else:
            review_id = upsert_weekly_review(conn, data)
        snapshot = {
            "schemaVersion": 4,
            "reviewId": review_id,
            **({"month": month} if month else {"weekStart": start, "weekEnd": end}),
            "aggregate": aggregate,
            "researchMetrics": build_periodic_research_metrics(daily),
            "researchBreakdowns": build_periodic_research_breakdowns(daily),
            **performance,
            "dailyReportRefs": [day["periodKey"] for day in daily],
        }
        upsert_report_generation_run(
            conn,
            report_type=kind,
            period_key=key,
            status="completed",
            readiness=readiness,
            snapshot=snapshot,
        )
    return {"status": "ok", "review_id": review_id, **dates}


if __name__ == "__main__":
    import sys

    dry = "--dry-run" in sys.argv
    if "--monthly" in sys.argv:
        print(run_monthly(dry_run=dry))
    else:
        print(run_weekly(dry_run=dry))
