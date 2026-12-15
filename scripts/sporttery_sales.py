"""Official Sporttery football sales-window rules.

Sporttery publishes match-level sale flags separately from its nationwide
retail sales hours.  A match is actionable only when both are open.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

from scripts.business_time import business_now
from scripts.odds_capture_policy import CAPTURE_INTERVAL

WEEKDAY_OPEN_TIME = time(11, 0)
WEEKDAY_CLOSE_TIME = time(22, 0)
WEEKEND_OPEN_TIME = time(11, 0)
WEEKEND_CLOSE_TIME = time(23, 0)
LIVE_STATUS_MAX_AGE = timedelta(minutes=20)
LIVE_ODDS_MAX_AGE = CAPTURE_INTERVAL + timedelta(minutes=5)


def live_official_status_sql(status_since: str, utc_now: str) -> str:
    """Require a recent official selling observation (match alias m)."""
    return f"""
        m.updated_at BETWEEN {status_since} AND {utc_now}
        AND m.raw_json->>'matchStatus' = 'Selling'
        AND m.raw_json->>'sellStatus' = '1'
    """


def fixture_quote_identity_sql(quote: str) -> str:
    return f"""
        {quote}.raw_json->>'_sporttery_match_id' = m.source_match_id
        AND {quote}.raw_json->>'_scheduled_kickoff' =
            to_char(m.kickoff_time, 'YYYY-MM-DD"T"HH24:MI:SS')
    """


MISSING_OFFICIAL_CUTOFF_SQL = """
    m.sale_stop_time IS NULL
    AND NOT jsonb_path_exists(m.raw_json, '$.**.poolCloseDate ? (@ != "")')
    AND NOT jsonb_path_exists(m.raw_json, '$.**.poolCloseTime ? (@ != "")')
"""


def live_match_sale_sql(local_now: str, status_since: str, utc_now: str) -> str:
    """Require an active fixture with a current official selling status (alias m)."""
    return f"""
        m.sale_status = 'selling'
        AND LOWER(COALESCE(m.match_status, '')) IN ('scheduled', 'selling', 'not_started')
        AND m.kickoff_time > {local_now}
        AND ({live_official_status_sql(status_since, utc_now)})
        AND (m.sale_stop_time > {local_now} OR ({MISSING_OFFICIAL_CUTOFF_SQL}))
    """


def fresh_official_quote_sql(quote: str, local_now: str) -> str:
    """Require a current official snapshot using Shanghai-local timestamps."""
    seconds = int(LIVE_ODDS_MAX_AGE.total_seconds())
    return (
        f"{quote}.snapshot_time BETWEEN {local_now} - interval '{seconds} seconds' AND {local_now}"
    )


def missing_cutoff_quote_sql(quote: str, local_now: str) -> str:
    """Check the fresh quote and matching pool when no cutoff was published."""
    return f"""
        {fresh_official_quote_sql(quote, local_now)}
        AND ({fixture_quote_identity_sql(quote)})
        AND EXISTS (
            SELECT 1 FROM jsonb_array_elements(
                CASE WHEN jsonb_typeof(m.raw_json->'poolList') = 'array'
                     THEN m.raw_json->'poolList' ELSE '[]'::jsonb END
            ) pool
            WHERE pool->>'poolCode' = {quote}.raw_json->'_pool'->>'poolCode'
              AND pool->>'poolStatus' = 'Selling'
              AND COALESCE(pool->>'poolCloseDate', '') = ''
              AND COALESCE(pool->>'poolCloseTime', '') = ''
              AND COALESCE({quote}.raw_json->'_pool'->>'poolCloseDate', '') = ''
              AND COALESCE({quote}.raw_json->'_pool'->>'poolCloseTime', '') = ''
        )
    """


def live_match_quote_sql(quote: str, local_now: str) -> str:
    """Check the latest option against the selling fixture's cutoff evidence."""
    return f"""
        {quote}.is_open AND {quote}.sp_value > 1 AND {quote}.sp_value < 'Infinity'::numeric
        AND (
            (m.sale_stop_time IS NOT NULL AND ({fresh_official_quote_sql(quote, local_now)}))
            OR (({MISSING_OFFICIAL_CUTOFF_SQL}) AND ({missing_cutoff_quote_sql(quote, local_now)}))
        )
    """


@dataclass(frozen=True)
class SportterySalesWindow:
    is_open: bool
    current_time: datetime
    opens_at: datetime
    closes_at: datetime
    next_opens_at: datetime
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "is_open": self.is_open,
            "current_time": self.current_time.isoformat(),
            "opens_at": self.opens_at.isoformat(),
            "closes_at": self.closes_at.isoformat(),
            "next_opens_at": self.next_opens_at.isoformat(),
            "message": self.message,
            "schedule": {
                "weekday": "11:00-22:00",
                "weekend": "11:00-23:00",
                "timezone": "Asia/Shanghai",
            },
        }


def _day_window(current: datetime) -> tuple[datetime, datetime]:
    weekend = current.weekday() >= 5
    open_at = WEEKEND_OPEN_TIME if weekend else WEEKDAY_OPEN_TIME
    close_at = WEEKEND_CLOSE_TIME if weekend else WEEKDAY_CLOSE_TIME
    return current.replace(
        hour=open_at.hour,
        minute=open_at.minute,
        second=0,
        microsecond=0,
    ), current.replace(
        hour=close_at.hour,
        minute=close_at.minute,
        second=0,
        microsecond=0,
    )


def get_sporttery_sales_window(value: datetime | None = None) -> SportterySalesWindow:
    """Return the effective official football sales window in Shanghai time."""
    current = business_now(value)
    opens_at, closes_at = _day_window(current)
    is_open = opens_at <= current < closes_at

    if current < opens_at:
        next_opens_at = opens_at
        reopen_label = "今日"
    elif current >= closes_at:
        next_day = current + timedelta(days=1)
        next_opens_at, _ = _day_window(next_day)
        reopen_label = "明日"
    else:
        next_opens_at = opens_at
        reopen_label = "今日"

    message = (
        f"官方竞彩开售中，今日 {closes_at:%H:%M} 停售"
        if is_open
        else f"官方竞彩休市中，{reopen_label} {next_opens_at:%H:%M} 恢复开售"
    )
    return SportterySalesWindow(
        is_open=is_open,
        current_time=current,
        opens_at=opens_at,
        closes_at=closes_at,
        next_opens_at=next_opens_at,
        message=message,
    )
