"""Bounded official and saved market odds evidence for one match."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from apps.backend.src.db import get_db
from apps.backend.src.services.odds_market_reference import read_market_reference
from scripts.play_type_registry import CANONICAL_CODES

BUSINESS_TIMEZONE = ZoneInfo("Asia/Shanghai")


def _business_iso(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=BUSINESS_TIMEZONE)
        else:
            value = value.astimezone(BUSINESS_TIMEZONE)
        return value.isoformat()
    return str(value)


_MATCH_SNAPSHOTS_SQL = """
WITH ordered AS (
    SELECT snapshot.id, snapshot.match_id, snapshot.play_type, snapshot.option_code,
           snapshot.option_name, snapshot.sp_value, snapshot.handicap,
           snapshot.snapshot_time,
           ROW_NUMBER() OVER (
               PARTITION BY snapshot.play_type, snapshot.option_code,
                            COALESCE(snapshot.handicap, -9999)
               ORDER BY snapshot.snapshot_time, snapshot.id
           ) AS first_rank,
           ROW_NUMBER() OVER (
               PARTITION BY snapshot.play_type, snapshot.option_code,
                            COALESCE(snapshot.handicap, -9999)
               ORDER BY snapshot.snapshot_time DESC, snapshot.id DESC
           ) AS last_rank,
           NTILE(24) OVER (
               PARTITION BY snapshot.play_type, snapshot.option_code,
                            COALESCE(snapshot.handicap, -9999)
               ORDER BY snapshot.snapshot_time, snapshot.id
           ) AS time_bucket
    FROM official_odds_snapshots snapshot
    WHERE snapshot.match_id = %(match_id)s
      AND snapshot.play_type = ANY(%(play_types)s)
), sampled AS (
    SELECT ordered.*,
           ROW_NUMBER() OVER (
               PARTITION BY ordered.play_type, ordered.option_code,
                            COALESCE(ordered.handicap, -9999), ordered.time_bucket
               ORDER BY ordered.snapshot_time DESC, ordered.id DESC
           ) AS bucket_rank
    FROM ordered
)
SELECT id, match_id, play_type, option_code, option_name, sp_value, handicap,
       snapshot_time
FROM sampled
WHERE first_rank = 1 OR last_rank = 1 OR bucket_rank = 1
ORDER BY play_type, option_code, handicap NULLS LAST, snapshot_time, id
"""


def _snapshot_point(row: tuple[Any, ...]) -> dict[str, Any]:
    value = float(row[5]) if row[5] is not None else None
    return {
        "snapshot_id": int(row[0]),
        "play_type": str(row[2]),
        "option_code": str(row[3]),
        "option_name": str(row[4]),
        "sp_value": value,
        "handicap": float(row[6]) if row[6] is not None else None,
        "snapshot_time": _business_iso(row[7]),
        "implied_probability": 1.0 / value if value and value > 0 else None,
        "prev_sp_value": None,
    }


def get_match_odds_overview(match_id: int) -> dict[str, Any]:
    """Read one match's official odds, preserving first/last and sampled points."""
    with get_db() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT match.id, capture.status, capture.capture_kind, capture.failure_reason
            FROM official_matches match
            LEFT JOIN LATERAL (
                SELECT batch.status, batch.capture_kind, batch.failure_reason
                FROM official_odds_capture_batches batch
                WHERE batch.match_id = match.id
                ORDER BY batch.attempted_at DESC, batch.id DESC
                LIMIT 1
            ) capture ON TRUE
            WHERE match.id = %s
            """,
            (match_id,),
        )
        match = cur.fetchone()
        if match is None:
            return {"status": "not_found", "match_id": match_id}

        cur.execute(
            _MATCH_SNAPSHOTS_SQL,
            {"match_id": match_id, "play_types": list(CANONICAL_CODES)},
        )
        rows = cur.fetchall()

    plays: dict[str, list[dict[str, Any]]] = {play_type: [] for play_type in CANONICAL_CODES}
    seen: set[int] = set()
    for row in rows:
        snapshot_id = int(row[0])
        if snapshot_id in seen:
            continue
        seen.add(snapshot_id)
        plays.setdefault(str(row[2]), []).append(_snapshot_point(row))

    references = read_market_reference([match_id])
    reference = references.get(match_id, {}) if references is not None else {}
    return {
        "status": "ok",
        "match_id": int(match[0]),
        "capture_status": {
            "status": match[1],
            "capture_kind": match[2],
            "failure_reason": match[3],
        } if match[1] else None,
        "plays": plays,
        "reference_1x2": reference,
        "reference_unavailable": references is None,
    }
