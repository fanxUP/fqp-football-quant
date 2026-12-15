"""Plan only recoverable work and record irrecoverable odds gaps."""

from collections.abc import Mapping
from datetime import datetime, timedelta

# Keep the dependency order used by the executor.
LATEST_MINUTES = {
    "official_schedule": 30,
    "current_odds": 1,
    "build_feature_snapshots": 30,
    "run_model_prediction": 30,
}


def build_recovery_plan(
    outage_start: datetime,
    outage_end: datetime,
    last_success_by_task: Mapping[str, datetime | None],
) -> list[dict]:
    for value in (outage_start, outage_end, *last_success_by_task.values()):
        if value is not None and value.utcoffset() is None:
            raise ValueError("Recovery times must be timezone-aware")
    if outage_end <= outage_start:
        raise ValueError("outage_end must be after outage_start")

    plan = []
    for code, minutes in LATEST_MINUTES.items():
        last = last_success_by_task.get(code)
        due = last is None or outage_end - last > timedelta(minutes=minutes)
        plan.append(
            {
                "task_code": code,
                "strategy": "latest_only",
                "execute": due,
                "windows": [None] if due else [],
                "reason": "refresh_latest" if due else "already_fresh",
            }
        )

    day = timedelta(days=1)
    last_review = last_success_by_task.get("daily_review")
    cursor = last_review + day if last_review else outage_start
    if cursor < outage_start:
        cursor += ((outage_start - cursor) // day) * day
        if cursor < outage_start:
            cursor += day
    windows = []
    while cursor <= outage_end:
        windows.append(cursor)
        cursor += day
    plan.append(
        {
            "task_code": "daily_review",
            "strategy": "each_window",
            "execute": bool(windows),
            "windows": windows,
            "reason": "rebuild missing business dates" if windows else "no_missing_window",
        }
    )
    plan.append(
        {
            "task_code": "minute_odds",
            "strategy": "mark_gap",
            "execute": False,
            "windows": [],
            "reason": "historical minute snapshots cannot be fabricated",
            "gap": {"start": outage_start, "end": outage_end},
        }
    )
    return plan
