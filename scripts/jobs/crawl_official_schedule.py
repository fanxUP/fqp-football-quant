"""Recurring job: crawl official match schedule from sporttery.cn.

Uses uniform API (WAF-free) as primary source, falls back to V1 API.
Called by the scheduler every 30 minutes because Sporttery can publish or reopen
matches after the first snapshot of the business day.
Can also be invoked manually: python -m scripts.jobs.crawl_official_schedule [YYYY-MM-DD]
"""

from __future__ import annotations

import logging
import sys
from datetime import date

from scripts.agents.task_queue import finish_tracked_job, start_tracked_job
from scripts.business_time import business_today
from scripts.official_crawler import crawl_official_schedule_v2
from scripts.sporttery_schedule_notices import refresh_jc_notices

logger = logging.getLogger(__name__)


def run(business_date: str | None = None) -> dict:
    """Fetch and store today's official match schedule.

    Uses uniform API (V2, no WAF) with fallback to legacy V1.

    Args:
        business_date: Date in YYYY-MM-DD format. Defaults to today.
    """
    if business_date is None:
        business_date = business_today().isoformat()

    print(f"[crawl_official_schedule] running for {business_date}")
    run_id = start_tracked_job("official_schedule", "data_agent", {"business_date": business_date})
    try:
        try:
            notice_count = refresh_jc_notices()
        except Exception:
            logger.exception(
                "Official bulletins unavailable; keeping previously confirmed evidence"
            )
            notice_count = None
        result = crawl_official_schedule_v2(business_date)
        ids = result.pop("listed_ids", [])
        if ids:
            seeds: dict[tuple[int, int, date], dict[str, object]] = {}
            try:
                from scripts.features.listed_identity import supplement

                result["identity"] = supplement(ids, seeds=seeds)
            except Exception as exc:
                logger.exception("Schedule saved, identity supplement deferred")
                result["identity"] = {"error": type(exc).__name__}
            try:
                from scripts.features.listed_context import supplement as supplement_context

                result["context"] = supplement_context(ids, seeds=seeds)
            except Exception as exc:
                logger.exception("Schedule saved, match context deferred")
                result["context"] = {"error": type(exc).__name__}
        result["schedule_notices"] = notice_count
        finish_tracked_job(
            run_id, "completed" if result.get("status") == "ok" else "failed", result
        )
        print(f"[crawl_official_schedule] done: {result}")
        return result
    except Exception as exc:
        finish_tracked_job(run_id, "failed", error=str(exc))
        raise


if __name__ == "__main__":
    date_arg = sys.argv[1] if len(sys.argv) > 1 else None
    result = run(business_date=date_arg)
    if result["status"] != "ok":
        sys.exit(1)
