"""Detect sales-window disruptions from completed Sporttery collection runs."""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any, TypedDict

from scripts.business_time import utc_now_naive
from scripts.odds_capture_policy import PARTIAL_RETRY_INTERVAL
from scripts.sporttery_sales import LIVE_STATUS_MAX_AGE, SportterySalesWindow

_SCHEDULE_JOB = "official_schedule"
_ODDS_JOB = "official_odds_snapshot"
_FAILED = {"error", "failed"}
_ODDS_FAILURE_RECENCY = 2 * PARTIAL_RETRY_INTERVAL


class CollectionIssue(TypedDict):
    code: str
    message: str
    alert: bool


def get_sporttery_collection_issues(
    conn: Any, sales_window: SportterySalesWindow
) -> list[CollectionIssue]:
    """Distinguish live collection problems from an empty official market."""
    if not sales_window.is_open:
        return []
    if os.getenv("OFFICIAL_SOURCE_ENABLED", "true").lower() != "true":
        return [{"code": "disabled", "message": "体彩采集已停用，无法确认在售信息", "alert": False}]

    now = utc_now_naive(sales_window.current_time)
    opened = utc_now_naive(sales_window.opens_at)
    business_date = sales_window.current_time.date().isoformat()
    with conn.cursor() as cur:
        cur.execute(
            """SELECT job_code, status, finished_at, output_refs
               FROM ai_job_runs
               WHERE job_code IN (%s, %s) AND created_at >= %s AND finished_at <= %s
                 AND status IN ('completed', 'ok', 'success', 'failed', 'error')
                 AND input_snapshot_refs->>'dry_run' IS DISTINCT FROM 'true'
                 AND (job_code <> %s OR COALESCE(input_snapshot_refs->>'business_date', %s) = %s)
               ORDER BY finished_at, id""",
            (
                _SCHEDULE_JOB,
                _ODDS_JOB,
                now - 2 * LIVE_STATUS_MAX_AGE,
                now,
                _SCHEDULE_JOB,
                business_date,
                business_date,
            ),
        )
        rows = cur.fetchall()

    issues: list[CollectionIssue] = []
    last_schedule_success: datetime | None = None
    schedule_failed = False
    last_odds_run = opened
    odds_failures: list[datetime] = []
    for code, status, finished_at, output in rows:
        failed = status in _FAILED
        if code == _SCHEDULE_JOB:
            schedule_failed = failed
            if not failed:
                last_schedule_success = finished_at
            continue

        last_odds_run = max(last_odds_run, finished_at)
        result = output or {}
        matches_due = result.get("matches_due") or 0
        if failed or (matches_due > 0 and (result.get("matches_complete") or 0) < matches_due):
            if finished_at >= opened:
                odds_failures.append(finished_at)
        elif matches_due > 0:
            odds_failures.clear()

    stale_schedule = now - max(last_schedule_success or opened, opened) >= LIVE_STATUS_MAX_AGE
    if stale_schedule or schedule_failed or last_schedule_success is None:
        issues.append(
            {
                "code": "schedule",
                "message": (
                    "体彩赛程采集已连续 20 分钟未成功"
                    if stale_schedule
                    else "体彩赛程采集暂未确认最新在售信息"
                ),
                "alert": stale_schedule,
            }
        )

    if now - last_odds_run >= LIVE_STATUS_MAX_AGE:
        issues.append(
            {"code": "odds", "message": "体彩赔率采集任务已连续 20 分钟无完成记录", "alert": True}
        )
    elif odds_failures and now - odds_failures[-1] <= _ODDS_FAILURE_RECENCY:
        sustained = len(odds_failures) >= 2 and now - odds_failures[0] >= LIVE_STATUS_MAX_AGE
        issues.append(
            {
                "code": "odds",
                "message": (
                    "体彩赔率采集持续异常，过去至少 20 分钟内多次失败或不完整"
                    if sustained
                    else "体彩赔率采集近期有失败或不完整的场次"
                ),
                "alert": sustained,
            }
        )
    return issues
