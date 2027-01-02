"""Official data storage layer.

CRUD operations for the 6 official tables defined in 01_core_official_schema.sql.
Uses psycopg2 directly — no ORM. Every row stores raw_json + raw_hash.

Key rules:
  - Odds snapshots: INSERT only (append-only, never overwrite).
  - Matches/markets/results: upsert via ON CONFLICT.
  - Every function accepts a connection (from db.get_db()) and normalized dicts.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from psycopg2.extras import Json

from scripts.data_contracts import FactStatus, to_utc
from scripts.football_fixture_identity import IDENTITY_LOCK, resolve_pool_fixture
from scripts.observation_storage import append_observation, capture_observation_cutoff
from scripts.official_season_retention import allows_business_date, load_retained_season_windows
from scripts.pool_issue_state import pool_time

OFFICIAL_MATCH_CODE_RE = re.compile(r"^周[一二三四五六日]\d{3}$")
OFFICIAL_TIMEZONE = ZoneInfo("Asia/Shanghai")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _hash_raw(raw: Any) -> str:
    """MD5 hash of JSON-serialized raw data."""
    return hashlib.md5(json.dumps(raw, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _now() -> str:
    return datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# official_matches
# ---------------------------------------------------------------------------


def store_match_sale_stop_time(conn: Any, match_id: int, match: dict) -> int:
    """Retain an explicit calculator cutoff and its raw evidence for the exact fixture.

    Empty/malformed explicit fields revoke an earlier deadline. Absent fields
    are no new evidence. The caller owns the existing storage commit boundaries;
    this helper does not commit or promise atomicity with the final capture receipt.
    """
    if not match.get("_sale_stop_time_present"):
        return 0
    raw = match.get("raw_json") or {}
    source_id = str(raw.get("matchId") or "").strip()
    if not source_id or not match.get("kickoff_time"):
        return 0
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE official_matches SET sale_stop_time=%(deadline)s,
                source_url=%(source_url)s,raw_json=%(raw)s::jsonb,raw_hash=%(hash)s,updated_at=now()
                WHERE id=%(id)s AND source_match_id=%(source_id)s
                  AND business_date=%(date)s AND official_match_code=%(code)s
                  AND kickoff_time=%(kickoff)s
                  AND home_team_name=%(home)s AND away_team_name=%(away)s
                  AND (sale_stop_time IS DISTINCT FROM %(deadline)s::timestamp
                    OR source_url IS DISTINCT FROM %(source_url)s
                    OR raw_json IS DISTINCT FROM %(raw)s::jsonb)""",
            dict(
                id=match_id,
                source_id=source_id,
                date=match["business_date"],
                code=match["official_match_code"],
                kickoff=match["kickoff_time"],
                home=match["home_team_name"],
                away=match["away_team_name"],
                deadline=match.get("sale_stop_time"),
                source_url=match["source_url"],
                raw=json.dumps(raw, ensure_ascii=False),
                hash=_hash_raw(raw),
            ),
        )
        return max(0, int(cur.rowcount))


def store_matches(
    conn: Any, matches: list[dict], *, commit: bool = True, current_list: bool = False
) -> dict[str, Any]:
    """Insert or update matches in official_matches.

    Each match dict must have:
      business_date, official_match_code, league_name,
      home_team_name, away_team_name, kickoff_time

    Unique key: (business_date, official_match_code)
    With commit=False the caller must roll back on any returned errors.
    """
    if not commit and conn.autocommit:
        raise ValueError("Caller-owned transaction required")
    inserted, updated = 0, 0
    errors: list[dict[str, Any]] = []
    valid_matches: list[dict] = []
    for match in matches:
        match_code = str(match.get("official_match_code") or "").strip()
        raw = match.get("raw_json", {})
        source_match_id = str(match.get("source_match_id") or raw.get("matchId") or "").strip()
        if not OFFICIAL_MATCH_CODE_RE.fullmatch(match_code):
            errors.append(
                {
                    "match_code": match_code,
                    "error": "missing or invalid Sporttery match code",
                }
            )
            continue
        if not source_match_id:
            errors.append(
                {
                    "match_code": match_code,
                    "error": "missing Sporttery matchId",
                }
            )
            continue
        valid_matches.append(match)

    if not valid_matches:
        return {"inserted": 0, "updated": 0, "errors": errors}

    season_targets = load_retained_season_windows(conn)
    if season_targets:
        season_valid: list[dict] = []
        for match in valid_matches:
            raw_date = match["business_date"]
            business_date = (
                raw_date if isinstance(raw_date, date) else date.fromisoformat(str(raw_date))
            )
            if (
                current_list
                and match.get("kickoff_time")
                and match.get("raw_json", {}).get("matchId")
            ):
                kickoff = datetime.fromisoformat(str(match["kickoff_time"]))
                if kickoff.tzinfo is None:
                    kickoff = kickoff.replace(tzinfo=OFFICIAL_TIMEZONE)
                if kickoff > datetime.now(OFFICIAL_TIMEZONE):
                    season_valid.append(match)
                    continue
            if not allows_business_date(
                season_targets, str(match.get("league_name") or ""), business_date
            ):
                errors.append(
                    {
                        "match_code": str(match["official_match_code"]),
                        "error": "outside retained event seasons",
                    }
                )
                continue
            season_valid.append(match)
        valid_matches = season_valid

    if not valid_matches:
        return {"inserted": 0, "updated": 0, "errors": errors}

    sql = """
        INSERT INTO official_matches (
            sport_type, business_date, official_match_code, source_match_id, league_name,
            home_team_name, away_team_name, kickoff_time, sale_stop_time,
            sale_status, match_status, source_url, raw_hash, raw_json, updated_at
        ) VALUES (
            %(sport_type)s, %(business_date)s, %(official_match_code)s, %(source_match_id)s, %(league_name)s,
            %(home_team_name)s, %(away_team_name)s, %(kickoff_time)s, %(sale_stop_time)s,
            %(sale_status)s, %(match_status)s, %(source_url)s, %(raw_hash)s, %(raw_json)s, now()
        )
        ON CONFLICT (business_date, official_match_code) DO UPDATE SET
            league_name = EXCLUDED.league_name,
            home_team_name = EXCLUDED.home_team_name,
            away_team_name = EXCLUDED.away_team_name,
            kickoff_time = EXCLUDED.kickoff_time,
            sale_stop_time = EXCLUDED.sale_stop_time,
            sale_status = EXCLUDED.sale_status,
            match_status = CASE WHEN lower(official_matches.match_status)='settled'
                                THEN official_matches.match_status ELSE EXCLUDED.match_status END,
            source_url = EXCLUDED.source_url,
            raw_hash = EXCLUDED.raw_hash,
            raw_json = EXCLUDED.raw_json,
            updated_at = now()
        WHERE official_matches.source_match_id = EXCLUDED.source_match_id
        RETURNING id, (xmax = 0) AS is_inserted
    """
    with conn.cursor() as cur:
        for m in valid_matches:
            try:
                raw = m.get("raw_json", {})
                params: dict[str, Any] = {
                    "sport_type": m.get("sport_type", "football"),
                    "business_date": m["business_date"],
                    "official_match_code": m["official_match_code"],
                    "source_match_id": m.get("source_match_id")
                    or str(raw.get("matchId") or "").strip()
                    or None,
                    "league_name": m["league_name"],
                    "home_team_name": m["home_team_name"],
                    "away_team_name": m["away_team_name"],
                    "kickoff_time": m.get("kickoff_time"),
                    "sale_stop_time": m.get("sale_stop_time"),
                    "sale_status": m.get("sale_status", "unknown"),
                    "match_status": m.get("match_status", "scheduled"),
                    "source_url": m.get("source_url", ""),
                    "raw_hash": _hash_raw(raw),
                    "raw_json": json.dumps(raw, ensure_ascii=False),
                }
                cur.execute(
                    sql,
                    params,
                )
                row = cur.fetchone()
                if row is None:
                    cur.execute(
                        """UPDATE official_matches SET match_status='schedule_conflict', updated_at=now()
                           WHERE business_date=%s AND official_match_code=%s
                             AND lower(match_status) IN ('scheduled','selling','not_started')""",
                        (m["business_date"], m["official_match_code"]),
                    )
                    errors.append(
                        {
                            "match_code": m["official_match_code"],
                            "error": "official display code reused with a different match ID",
                        }
                    )
                elif row[1]:
                    inserted += 1
                else:
                    updated += 1
            except Exception as e:
                errors.append({"match_code": m.get("official_match_code"), "error": str(e)})
    if commit:
        conn.commit()
    return {"inserted": inserted, "updated": updated, "errors": errors}


# ---------------------------------------------------------------------------
# official_markets
# ---------------------------------------------------------------------------


def store_markets(conn: Any, match_id: int, markets: list[dict]) -> dict[str, Any]:
    """Insert or update markets for a match.

    Each market dict must have: play_type.
    Optional: handicap, is_open, is_single_allowed, market_status.

    Unique key: (match_id, play_type, COALESCE(handicap, 9999))
    """
    inserted, updated, errors = 0, 0, []
    sql = """
        INSERT INTO official_markets (
            match_id, play_type, handicap, is_open, is_single_allowed,
            market_status, raw_json, updated_at
        ) VALUES (
            %(match_id)s, %(play_type)s, %(handicap)s, %(is_open)s, %(is_single_allowed)s,
            %(market_status)s, %(raw_json)s, now()
        )
        ON CONFLICT (match_id, play_type, COALESCE(handicap, 9999)) DO UPDATE SET
            is_open = EXCLUDED.is_open,
            is_single_allowed = EXCLUDED.is_single_allowed,
            market_status = EXCLUDED.market_status,
            raw_json = EXCLUDED.raw_json,
            updated_at = now()
        RETURNING id, (xmax = 0) AS is_inserted
    """
    with conn.cursor() as cur:
        for mkt in markets:
            try:
                raw = mkt.get("raw_json", {})
                cur.execute(
                    sql,
                    {
                        "match_id": match_id,
                        "play_type": mkt["play_type"],
                        "handicap": mkt.get("handicap"),
                        "is_open": mkt.get("is_open", True),
                        "is_single_allowed": mkt.get("is_single_allowed", False),
                        "market_status": mkt.get("market_status", "open"),
                        "raw_json": json.dumps(raw, ensure_ascii=False),
                    },
                )
                row = cur.fetchone()
                if row and row[1]:
                    inserted += 1
                else:
                    updated += 1
            except Exception as e:
                errors.append({"play_type": mkt.get("play_type"), "error": str(e)})
    conn.commit()
    return {"inserted": inserted, "updated": updated, "errors": errors}


# ---------------------------------------------------------------------------
# official_odds_snapshots (append-only)
# ---------------------------------------------------------------------------


def store_odds_snapshots(
    conn: Any,
    match_id: int,
    market_id: int | None,
    snapshots: list[dict],
    *,
    commit: bool = True,
) -> dict[str, Any]:
    """Append a complete write batch or roll it all back.

    With commit=False, the caller commits the snapshots together with its capture
    receipt. The connection must contain no unrelated pending writes.
    """
    if conn.autocommit is True:
        raise RuntimeError("Odds batch writes require a transaction")

    sql = """
        INSERT INTO official_odds_snapshots (
            match_id, market_id, snapshot_time, snapshot_label,
            minutes_before_stop, play_type, option_code, option_name,
            sp_value, handicap, is_open, is_single_allowed,
            raw_json, raw_hash, created_at
        ) VALUES (
            %(match_id)s, %(market_id)s, %(snapshot_time)s, %(snapshot_label)s,
            %(minutes_before_stop)s, %(play_type)s, %(option_code)s, %(option_name)s,
            %(sp_value)s, %(handicap)s, %(is_open)s, %(is_single_allowed)s,
            %(raw_json)s, %(raw_hash)s, now()
        )
    """
    option_code = None
    try:
        with conn.cursor() as cur:
            for snap in snapshots:
                option_code = snap.get("option_code")
                raw = snap.get("raw_json", {})
                cur.execute(
                    sql,
                    {
                        "match_id": match_id,
                        "market_id": market_id,
                        "snapshot_time": snap["snapshot_time"],
                        "snapshot_label": snap.get("snapshot_label"),
                        "minutes_before_stop": snap.get("minutes_before_stop"),
                        "play_type": snap["play_type"],
                        "option_code": snap["option_code"],
                        "option_name": snap["option_name"],
                        "sp_value": snap["sp_value"],
                        "handicap": snap.get("handicap"),
                        "is_open": snap.get("is_open", True),
                        "is_single_allowed": snap.get("is_single_allowed", False),
                        "raw_json": json.dumps(raw, ensure_ascii=False),
                        "raw_hash": _hash_raw(raw),
                    },
                )
        option_code = None
        if commit:
            conn.commit()
    except Exception as exc:
        conn.rollback()
        return {"inserted": 0, "errors": [{"option_code": option_code, "error": str(exc)}]}
    return {"inserted": len(snapshots), "errors": []}


# ---------------------------------------------------------------------------
# official_results
# ---------------------------------------------------------------------------


def _official_result_published_at(value: Any) -> tuple[datetime | None, str]:
    """Normalize a Sporttery publication timestamp without guessing invalid values."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, "missing"
    try:
        parsed = (
            datetime.fromisoformat(value.replace("Z", "+00:00"))
            if isinstance(value, str)
            else value
        )
        if not isinstance(parsed, datetime):
            return None, "invalid"
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            parsed = parsed.replace(tzinfo=OFFICIAL_TIMEZONE)
        return to_utc(parsed), "known"
    except TypeError, ValueError, OverflowError:
        return None, "invalid"


def _result_observation(result: dict) -> tuple[FactStatus, dict | None]:
    status = str(result.get("result_status") or "pending").strip().lower()
    home, away = result.get("full_home_goals"), result.get("full_away_goals")
    if status == "void":
        return FactStatus.NOT_APPLICABLE, None
    if (
        status == "confirmed"
        and type(home) is int
        and home >= 0
        and type(away) is int
        and away >= 0
    ):
        return FactStatus.VALUE, {
            "away_goals": away,
            "home_goals": home,
            "result_status": "confirmed",
        }
    return FactStatus.UNKNOWN, None


def store_results(
    conn: Any,
    results: list[dict],
    *,
    source_acquired_at: datetime | None = None,
    commit: bool = True,
) -> dict[str, Any]:
    """Insert or update match results.

    Each result dict must have: match_id
    Unique key: (match_id)

    Live official crawls pass a capture timestamp to atomically append the score
    to P104's point-in-time evidence store. Historical file imports omit it and
    therefore never masquerade as a live observation. Historical callers may
    pass commit=False and must roll back the batch on any returned errors.
    """
    if not commit and (source_acquired_at is not None or conn.autocommit):
        raise ValueError("Caller-owned transaction requires historical results only")
    acquired = to_utc(source_acquired_at) if source_acquired_at is not None else None
    inserted, updated, errors = 0, 0, []
    stored_match_ids: set[int] = set()
    sql = """
        INSERT INTO official_results (
            match_id, half_home_goals, half_away_goals,
            full_home_goals, full_away_goals,
            spf_result, rqspf_result, total_goals_result,
            score_result, half_full_result, result_status,
            official_publish_time, raw_json, updated_at
        ) VALUES (
            %(match_id)s, %(half_home_goals)s, %(half_away_goals)s,
            %(full_home_goals)s, %(full_away_goals)s,
            %(spf_result)s, %(rqspf_result)s, %(total_goals_result)s,
            %(score_result)s, %(half_full_result)s, %(result_status)s,
            %(official_publish_time)s, %(raw_json)s, now()
        )
        ON CONFLICT (match_id) DO UPDATE SET
            half_home_goals = EXCLUDED.half_home_goals,
            half_away_goals = EXCLUDED.half_away_goals,
            full_home_goals = EXCLUDED.full_home_goals,
            full_away_goals = EXCLUDED.full_away_goals,
            spf_result = EXCLUDED.spf_result,
            rqspf_result = EXCLUDED.rqspf_result,
            total_goals_result = EXCLUDED.total_goals_result,
            score_result = EXCLUDED.score_result,
            half_full_result = EXCLUDED.half_full_result,
            result_status = EXCLUDED.result_status,
            official_publish_time = COALESCE(
                EXCLUDED.official_publish_time, official_results.official_publish_time
            ),
            raw_json = EXCLUDED.raw_json,
            updated_at = now()
        RETURNING id, (xmax = 0) AS is_inserted
    """
    with conn.cursor() as cur:
        for index, r in enumerate(results):
            savepoint = f"official_result_{index}"
            cur.execute(f"SAVEPOINT {savepoint}")
            try:
                raw = r.get("raw_json", {})
                cur.execute(
                    sql,
                    {
                        "match_id": r["match_id"],
                        "half_home_goals": r.get("half_home_goals"),
                        "half_away_goals": r.get("half_away_goals"),
                        "full_home_goals": r.get("full_home_goals"),
                        "full_away_goals": r.get("full_away_goals"),
                        "spf_result": r.get("spf_result"),
                        "rqspf_result": r.get("rqspf_result"),
                        "total_goals_result": r.get("total_goals_result"),
                        "score_result": r.get("score_result"),
                        "half_full_result": r.get("half_full_result"),
                        "result_status": r.get("result_status", "pending"),
                        "official_publish_time": r.get("official_publish_time"),
                        "raw_json": json.dumps(raw, ensure_ascii=False),
                    },
                )
                row = cur.fetchone()
                if row is None:
                    raise RuntimeError("official result upsert returned no row")
                if row and acquired is not None:
                    fact_status, value = _result_observation(r)
                    published_at, publish_status = _official_result_published_at(
                        r.get("official_publish_time")
                    )
                    raw_digest = hashlib.sha256(
                        json.dumps(
                            raw,
                            sort_keys=True,
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ).encode("utf-8")
                    ).hexdigest()
                    append_observation(
                        conn,
                        match_id=int(r["match_id"]),
                        source_id="sporttery",
                        domain="results",
                        subject_key="full_time_score",
                        fact_status=fact_status,
                        value=value,
                        acquired_at=acquired,
                        verified_at=acquired,
                        published_at=published_at,
                        evidence={
                            "adapter_version": "sporttery-results-observation/v1",
                            "official_result_id": int(row[0]),
                            "publication_time_status": publish_status,
                            "raw_sha256": raw_digest,
                            "result_status": str(r.get("result_status") or "pending"),
                            "source_match_id": str(raw.get("matchId") or ""),
                        },
                    )
                if row and row[1]:
                    inserted += 1
                else:
                    updated += 1
                stored_match_ids.add(int(r["match_id"]))
                cur.execute(f"RELEASE SAVEPOINT {savepoint}")
            except Exception as e:
                cur.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                cur.execute(f"RELEASE SAVEPOINT {savepoint}")
                errors.append({"match_id": r.get("match_id"), "error": str(e)})
    # ── Update match_status for matches with confirmed results ────────
    settled_ids = [
        int(r["match_id"])
        for r in results
        if r.get("match_id") is not None
        and str(r["match_id"]).isdecimal()
        and int(r["match_id"]) in stored_match_ids
        if r.get("result_status") == "confirmed"
        and r.get("full_home_goals") is not None
        and r.get("full_away_goals") is not None
    ]
    if settled_ids:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE official_matches
                SET match_status = 'Settled', sale_status = 'closed', updated_at = now()
                WHERE id = ANY(%s)
                  AND (match_status != 'Settled' OR sale_status IS DISTINCT FROM 'closed')
                """,
                (settled_ids,),
            )
    if commit:
        conn.commit()
    if acquired is not None and stored_match_ids:
        streams = [
            {
                "match_id": match_id,
                "source_id": "sporttery",
                "domain": "results",
                "subject_key": "full_time_score",
            }
            for match_id in sorted(stored_match_ids)
        ]
        try:
            for offset in range(0, len(streams), 128):
                capture_observation_cutoff(conn, streams=streams[offset : offset + 128])
                conn.commit()
        except Exception as exc:
            conn.rollback()
            raise RuntimeError(
                "official result committed but its visibility receipt could not be persisted"
            ) from exc
    return {
        "inserted": inserted,
        "updated": updated,
        "errors": errors,
        "settled": len(settled_ids),
    }


# ---------------------------------------------------------------------------
# official_crawl_logs
# ---------------------------------------------------------------------------


def log_crawl(
    conn: Any,
    source_name: str,
    crawl_type: str,
    status: str,
    records_found: int = 0,
    records_inserted: int = 0,
    records_updated: int = 0,
    error_message: str | None = None,
    raw_response_hash: str | None = None,
    started_at: str | None = None,
    finished_at: str | None = None,
) -> int:
    """Insert a crawl log row. Returns the new row id."""
    sql = """
        INSERT INTO official_crawl_logs (
            source_name, crawl_type, started_at, finished_at,
            status, records_found, records_inserted, records_updated,
            error_message, raw_response_hash, created_at
        ) VALUES (
            %(source_name)s, %(crawl_type)s, %(started_at)s, %(finished_at)s,
            %(status)s, %(records_found)s, %(records_inserted)s, %(records_updated)s,
            %(error_message)s, %(raw_response_hash)s, now()
        )
        RETURNING id
    """
    with conn.cursor() as cur:
        cur.execute(
            sql,
            {
                "source_name": source_name,
                "crawl_type": crawl_type,
                "started_at": started_at or _now(),
                "finished_at": finished_at or _now(),
                "status": status,
                "records_found": records_found,
                "records_inserted": records_inserted,
                "records_updated": records_updated,
                "error_message": error_message,
                "raw_response_hash": raw_response_hash,
            },
        )
        row = cur.fetchone()
    conn.commit()
    return row[0] if row else -1


# ---------------------------------------------------------------------------
# data_source_health
# ---------------------------------------------------------------------------


def update_health(
    conn: Any,
    source_name: str,
    source_type: str,
    status: str,
    latency_ms: int = 0,
    error_message: str | None = None,
) -> None:
    """Update or insert a data source health record.

    Uses SELECT-then-UPSERT because the table has no UNIQUE constraint
    on (source_name, source_type) — we match by those columns manually.
    """
    now_ts = _now()
    with conn.cursor() as cur:
        # Try to find existing row
        cur.execute(
            "SELECT id, failure_count FROM data_source_health "
            "WHERE source_name = %s AND source_type = %s "
            "ORDER BY id DESC LIMIT 1",
            (source_name, source_type),
        )
        row = cur.fetchone()
        if row:
            health_id, prev_failures = row
            cur.execute(
                """
                UPDATE data_source_health SET
                    status = %(status)s,
                    last_success_time = %(last_success)s,
                    last_failure_time = %(last_failure)s,
                    failure_count = failure_count + %(failure_count)s,
                    latency_ms = %(latency_ms)s,
                    error_message = %(error_message)s
                WHERE id = %(id)s
                """,
                {
                    "status": status,
                    "last_success": now_ts if status == "ok" else None,
                    "last_failure": now_ts if status != "ok" else None,
                    "failure_count": 0 if status == "ok" else 1,
                    "latency_ms": latency_ms,
                    "error_message": error_message,
                    "id": health_id,
                },
            )
        else:
            cur.execute(
                """
                INSERT INTO data_source_health (
                    source_name, source_type, status,
                    last_success_time, last_failure_time,
                    failure_count, latency_ms, error_message, created_at
                ) VALUES (
                    %(source_name)s, %(source_type)s, %(status)s,
                    %(last_success)s, %(last_failure)s,
                    %(failure_count)s, %(latency_ms)s, %(error_message)s, now()
                )
                """,
                {
                    "source_name": source_name,
                    "source_type": source_type,
                    "status": status,
                    "last_success": now_ts if status == "ok" else None,
                    "last_failure": now_ts if status != "ok" else None,
                    "failure_count": 0 if status == "ok" else 1,
                    "latency_ms": latency_ms,
                    "error_message": error_message,
                },
            )
    conn.commit()


# ---------------------------------------------------------------------------
# official_collection_status
# ---------------------------------------------------------------------------


def record_official_collection_status(
    conn: Any,
    business_date: str,
    crawl_type: str,
    source_name: str,
    status: str,
    source_url: str | None = None,
    source_artifact_path: str | None = None,
    source_artifact_hash: str | None = None,
    http_status: int | None = None,
    records_found: int = 0,
    records_inserted: int = 0,
    records_updated: int = 0,
    error_message: str | None = None,
    raw_json: dict | None = None,
) -> int:
    """Record one official-source collection attempt or known gap."""
    sql = """
        INSERT INTO official_collection_status (
            business_date, crawl_type, source_name, status,
            source_url, source_artifact_path, source_artifact_hash, http_status,
            records_found, records_inserted, records_updated,
            error_message, raw_json, created_at, updated_at
        ) VALUES (
            %(business_date)s, %(crawl_type)s, %(source_name)s, %(status)s,
            %(source_url)s, %(source_artifact_path)s, %(source_artifact_hash)s, %(http_status)s,
            %(records_found)s, %(records_inserted)s, %(records_updated)s,
            %(error_message)s, %(raw_json)s, now(), now()
        )
        ON CONFLICT (
            business_date, crawl_type, source_name, COALESCE(source_artifact_hash, '')
        ) DO UPDATE SET
            status = EXCLUDED.status,
            source_url = EXCLUDED.source_url,
            source_artifact_path = EXCLUDED.source_artifact_path,
            http_status = EXCLUDED.http_status,
            records_found = EXCLUDED.records_found,
            records_inserted = EXCLUDED.records_inserted,
            records_updated = EXCLUDED.records_updated,
            error_message = EXCLUDED.error_message,
            raw_json = EXCLUDED.raw_json,
            updated_at = now()
        RETURNING id
    """
    with conn.cursor() as cur:
        cur.execute(
            sql,
            {
                "business_date": business_date,
                "crawl_type": crawl_type,
                "source_name": source_name,
                "status": status,
                "source_url": source_url,
                "source_artifact_path": source_artifact_path,
                "source_artifact_hash": source_artifact_hash,
                "http_status": http_status,
                "records_found": records_found,
                "records_inserted": records_inserted,
                "records_updated": records_updated,
                "error_message": error_message,
                "raw_json": json.dumps(raw_json or {}, ensure_ascii=False),
            },
        )
        row = cur.fetchone()
    conn.commit()
    return row[0] if row else -1


# ---------------------------------------------------------------------------
# football_pool_issues + football_pool_issue_matches
# ---------------------------------------------------------------------------


def store_pool_issue(
    conn: Any,
    issue_no: str,
    game_type: str,
    sale_start: str | None,
    sale_stop: str | None,
    total_matches: int | None,
    official_status: str | None,
    raw_json: dict | None = None,
    source_game_no: int | None = None,
    source_game_no_source: str | None = None,
) -> int | None:
    """Insert or update a football pool issue (期号). Returns the issue ID."""
    now_ts = _now()
    raw_hash = _hash_raw(raw_json or {})
    with conn.cursor() as cur:
        # Lock before the header UPSERT too: every batch uses the same order,
        # rather than holding an issue row while waiting for the identity lock.
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (IDENTITY_LOCK,))
        cur.execute(
            """
            INSERT INTO football_pool_issues
                (issue_no, game_type, source_game_type, source_game_no, source_game_no_source,
                 sale_start_time, sale_stop_time,
                 total_matches, official_status, raw_hash, raw_json,
                 created_at, updated_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb, %s,%s)
            ON CONFLICT (game_type, issue_no) DO UPDATE SET
                source_game_type = EXCLUDED.source_game_type,
                source_game_no = COALESCE(
                    EXCLUDED.source_game_no,football_pool_issues.source_game_no
                ),
                source_game_no_source = COALESCE(
                    EXCLUDED.source_game_no_source,football_pool_issues.source_game_no_source
                ),
                sale_start_time = EXCLUDED.sale_start_time,
                sale_stop_time = EXCLUDED.sale_stop_time,
                total_matches = EXCLUDED.total_matches,
                official_status = EXCLUDED.official_status,
                raw_hash = EXCLUDED.raw_hash,
                raw_json = EXCLUDED.raw_json,
                updated_at = EXCLUDED.updated_at
            RETURNING id
            """,
            (
                issue_no,
                game_type,
                game_type,
                source_game_no,
                source_game_no_source,
                sale_start,
                sale_stop,
                total_matches,
                official_status,
                raw_hash,
                json.dumps(raw_json, ensure_ascii=False) if raw_json else "{}",
                now_ts,
                now_ts,
            ),
        )
        row = cur.fetchone()
    return row[0] if row else None


def store_pool_issue_matches(
    conn: Any,
    issue_id: int,
    matches: list[dict],
) -> int:
    """Store current memberships and append revision evidence, without fabricating JC.

    The caller owns issue+fixtures atomicity. Missing or conflicting identity
    material stays visible with an explicit status; SQL failures propagate.
    """
    stored = 0
    with conn.cursor() as cur:
        # Serialize the small identity allocation section across pool writers.
        # Unique source bindings remain a second database-level safeguard.
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (IDENTITY_LOCK,))
        cur.execute(
            "SELECT game_type,issue_no,source_game_type FROM football_pool_issues WHERE id=%s",
            (issue_id,),
        )
        issue = cur.fetchone()
        if not issue:
            raise ValueError("pool issue does not exist")
        game_type, issue_no, source_game_type = issue
        for m in matches:
            identity = resolve_pool_fixture(
                cur, m, game_type=game_type, issue_no=issue_no, source_game_type=source_game_type
            )
            kickoff = pool_time(m.get("kickoff_time"))
            kickoff_precision = m.get("kickoff_time_precision") or "unknown"
            kickoff_date = m.get("kickoff_date") or (kickoff.date() if kickoff else None)
            if isinstance(kickoff_date, date):
                kickoff_date = kickoff_date.isoformat()
            cur.execute(
                """INSERT INTO football_pool_issue_matches
                    (issue_id,match_order,match_id,source_match_id,league_name,
                     home_team_name,away_team_name,kickoff_time,kickoff_date,
                     kickoff_time_precision,kickoff_evidence,
                     source_full_home_goals,source_full_away_goals,
                     source_half_home_goals,source_half_away_goals,
                     source_product_result_code,source_result_semantics_key,
                     source_result_source,source_result_evidence,
                     home_win_prob,draw_prob,away_win_prob,upset_score,
                     public_heat_home,public_heat_draw,public_heat_away,
                     fixture_id,identity_status,identity_evidence,source_raw_json)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (issue_id,match_order) DO UPDATE SET
                    match_id=EXCLUDED.match_id,source_match_id=EXCLUDED.source_match_id,
                    league_name=EXCLUDED.league_name,
                    home_team_name=EXCLUDED.home_team_name,away_team_name=EXCLUDED.away_team_name,
                    kickoff_time=CASE
                        WHEN EXCLUDED.source_raw_json->>'_source'='sporttery_live_schedule'
                            AND (EXCLUDED.source_raw_json ? '_schedule_head_conflict'
                                OR (EXCLUDED.home_team_name,EXCLUDED.away_team_name)
                                    IS DISTINCT FROM
                                    (football_pool_issue_matches.home_team_name,
                                     football_pool_issue_matches.away_team_name)
                                OR (football_pool_issue_matches.source_raw_json->>'_source'=
                                        'sporttery_live_schedule'
                                    AND EXCLUDED.source_raw_json->>'gmMatchId' IS DISTINCT FROM
                                        football_pool_issue_matches.source_raw_json->>'gmMatchId'))
                        THEN EXCLUDED.kickoff_time
                        WHEN EXCLUDED.kickoff_time_precision='unknown'
                            AND EXCLUDED.kickoff_date IS NULL
                        THEN football_pool_issue_matches.kickoff_time
                        WHEN EXCLUDED.kickoff_time_precision='date_only'
                            AND football_pool_issue_matches.kickoff_time_precision IN ('minute','second')
                            AND COALESCE(
                                football_pool_issue_matches.kickoff_date,
                                football_pool_issue_matches.kickoff_time::date
                            )=EXCLUDED.kickoff_date
                        THEN football_pool_issue_matches.kickoff_time
                        WHEN EXCLUDED.kickoff_time_precision='date_only'
                            AND football_pool_issue_matches.kickoff_time_precision IN ('minute','second')
                            AND COALESCE(
                                football_pool_issue_matches.kickoff_date,
                                football_pool_issue_matches.kickoff_time::date
                            )<>EXCLUDED.kickoff_date
                        THEN NULL
                        ELSE EXCLUDED.kickoff_time END,
                    kickoff_date=COALESCE(
                        EXCLUDED.kickoff_date,football_pool_issue_matches.kickoff_date
                    ),
                    kickoff_time_precision=CASE
                        WHEN EXCLUDED.source_raw_json->>'_source'='sporttery_live_schedule'
                            AND (EXCLUDED.source_raw_json ? '_schedule_head_conflict'
                                OR (EXCLUDED.home_team_name,EXCLUDED.away_team_name)
                                    IS DISTINCT FROM
                                    (football_pool_issue_matches.home_team_name,
                                     football_pool_issue_matches.away_team_name)
                                OR (football_pool_issue_matches.source_raw_json->>'_source'=
                                        'sporttery_live_schedule'
                                    AND EXCLUDED.source_raw_json->>'gmMatchId' IS DISTINCT FROM
                                        football_pool_issue_matches.source_raw_json->>'gmMatchId'))
                        THEN EXCLUDED.kickoff_time_precision
                        WHEN EXCLUDED.kickoff_time_precision='unknown'
                            AND EXCLUDED.kickoff_date IS NULL
                        THEN football_pool_issue_matches.kickoff_time_precision
                        WHEN EXCLUDED.kickoff_time_precision='date_only'
                            AND football_pool_issue_matches.kickoff_time_precision IN ('minute','second')
                            AND COALESCE(
                                football_pool_issue_matches.kickoff_date,
                                football_pool_issue_matches.kickoff_time::date
                            )=EXCLUDED.kickoff_date
                        THEN football_pool_issue_matches.kickoff_time_precision
                        ELSE EXCLUDED.kickoff_time_precision END,
                    kickoff_evidence=CASE
                        WHEN EXCLUDED.source_raw_json->>'_source'='sporttery_live_schedule'
                            AND (EXCLUDED.source_raw_json ? '_schedule_head_conflict'
                                OR (EXCLUDED.home_team_name,EXCLUDED.away_team_name)
                                    IS DISTINCT FROM
                                    (football_pool_issue_matches.home_team_name,
                                     football_pool_issue_matches.away_team_name)
                                OR (football_pool_issue_matches.source_raw_json->>'_source'=
                                        'sporttery_live_schedule'
                                    AND EXCLUDED.source_raw_json->>'gmMatchId' IS DISTINCT FROM
                                        football_pool_issue_matches.source_raw_json->>'gmMatchId'))
                        THEN EXCLUDED.kickoff_evidence
                        WHEN EXCLUDED.kickoff_evidence='{}'::jsonb
                        THEN football_pool_issue_matches.kickoff_evidence
                        WHEN EXCLUDED.kickoff_time_precision='date_only'
                            AND football_pool_issue_matches.kickoff_time_precision IN ('minute','second')
                            AND COALESCE(
                                football_pool_issue_matches.kickoff_date,
                                football_pool_issue_matches.kickoff_time::date
                            )=EXCLUDED.kickoff_date
                        THEN jsonb_set(
                            football_pool_issue_matches.kickoff_evidence,
                            '{source_observations}',
                            CASE
                                WHEN COALESCE(
                                    football_pool_issue_matches.kickoff_evidence->'source_observations',
                                    '[]'::jsonb
                                ) @> jsonb_build_array(jsonb_build_object(
                                    'kickoff_date',EXCLUDED.kickoff_date,
                                    'precision',EXCLUDED.kickoff_time_precision,
                                    'evidence',EXCLUDED.kickoff_evidence
                                ))
                                THEN COALESCE(
                                    football_pool_issue_matches.kickoff_evidence->'source_observations',
                                    '[]'::jsonb
                                )
                                ELSE COALESCE(
                                    football_pool_issue_matches.kickoff_evidence->'source_observations',
                                    '[]'::jsonb
                                ) || jsonb_build_array(jsonb_build_object(
                                    'kickoff_date',EXCLUDED.kickoff_date,
                                    'precision',EXCLUDED.kickoff_time_precision,
                                    'evidence',EXCLUDED.kickoff_evidence
                                ))
                            END,
                            true
                        )
                        WHEN EXCLUDED.kickoff_time_precision='date_only'
                            AND football_pool_issue_matches.kickoff_time_precision IN ('minute','second')
                            AND COALESCE(
                                football_pool_issue_matches.kickoff_date,
                                football_pool_issue_matches.kickoff_time::date
                            )<>EXCLUDED.kickoff_date
                        THEN jsonb_set(
                            jsonb_set(
                                EXCLUDED.kickoff_evidence,
                                '{superseded_exact_kickoffs}',
                                COALESCE(
                                    football_pool_issue_matches.kickoff_evidence->'superseded_exact_kickoffs',
                                    '[]'::jsonb
                                ) || COALESCE(
                                    EXCLUDED.kickoff_evidence->'superseded_exact_kickoffs',
                                    '[]'::jsonb
                                ) || jsonb_build_array(jsonb_build_object(
                                    'kickoff_time',football_pool_issue_matches.kickoff_time,
                                    'kickoff_date',COALESCE(
                                        football_pool_issue_matches.kickoff_date,
                                        football_pool_issue_matches.kickoff_time::date
                                    ),
                                    'precision',football_pool_issue_matches.kickoff_time_precision,
                                    'evidence',football_pool_issue_matches.kickoff_evidence
                                        - 'superseded_exact_kickoffs' - 'source_observations'
                                )),
                                true
                            ),
                            '{source_observations}',
                            COALESCE(
                                football_pool_issue_matches.kickoff_evidence->'source_observations',
                                '[]'::jsonb
                            ) || COALESCE(
                                EXCLUDED.kickoff_evidence->'source_observations',
                                '[]'::jsonb
                            ),
                            true
                        )
                        WHEN EXCLUDED.kickoff_time_precision='date_only'
                            AND football_pool_issue_matches.kickoff_time_precision='date_only'
                            AND COALESCE(
                                football_pool_issue_matches.kickoff_date,
                                football_pool_issue_matches.kickoff_time::date
                            ) IS DISTINCT FROM EXCLUDED.kickoff_date
                        THEN jsonb_set(
                            jsonb_set(
                                EXCLUDED.kickoff_evidence,
                                '{superseded_exact_kickoffs}',
                                COALESCE(
                                    football_pool_issue_matches.kickoff_evidence->'superseded_exact_kickoffs',
                                    '[]'::jsonb
                                ) || COALESCE(
                                    EXCLUDED.kickoff_evidence->'superseded_exact_kickoffs',
                                    '[]'::jsonb
                                ),
                                true
                            ),
                            '{source_observations}',
                            CASE
                                WHEN (
                                    COALESCE(
                                        football_pool_issue_matches.kickoff_evidence->'source_observations',
                                        '[]'::jsonb
                                    ) || COALESCE(
                                        EXCLUDED.kickoff_evidence->'source_observations',
                                        '[]'::jsonb
                                    )
                                ) @> jsonb_build_array(jsonb_build_object(
                                    'kickoff_date',COALESCE(
                                        football_pool_issue_matches.kickoff_date,
                                        football_pool_issue_matches.kickoff_time::date
                                    ),
                                    'precision',football_pool_issue_matches.kickoff_time_precision,
                                    'evidence',football_pool_issue_matches.kickoff_evidence
                                        - 'superseded_exact_kickoffs' - 'source_observations'
                                ))
                                THEN COALESCE(
                                    football_pool_issue_matches.kickoff_evidence->'source_observations',
                                    '[]'::jsonb
                                ) || COALESCE(
                                    EXCLUDED.kickoff_evidence->'source_observations',
                                    '[]'::jsonb
                                )
                                ELSE COALESCE(
                                    football_pool_issue_matches.kickoff_evidence->'source_observations',
                                    '[]'::jsonb
                                ) || COALESCE(
                                    EXCLUDED.kickoff_evidence->'source_observations',
                                    '[]'::jsonb
                                ) || jsonb_build_array(jsonb_build_object(
                                    'kickoff_date',COALESCE(
                                        football_pool_issue_matches.kickoff_date,
                                        football_pool_issue_matches.kickoff_time::date
                                    ),
                                    'precision',football_pool_issue_matches.kickoff_time_precision,
                                    'evidence',football_pool_issue_matches.kickoff_evidence
                                        - 'superseded_exact_kickoffs' - 'source_observations'
                                ))
                            END,
                            true
                        )
                        WHEN EXCLUDED.kickoff_time_precision='date_only'
                            AND football_pool_issue_matches.kickoff_time_precision='date_only'
                            AND (
                                football_pool_issue_matches.kickoff_evidence ? 'superseded_exact_kickoffs'
                                OR football_pool_issue_matches.kickoff_evidence ? 'source_observations'
                                OR EXCLUDED.kickoff_evidence ? 'superseded_exact_kickoffs'
                                OR EXCLUDED.kickoff_evidence ? 'source_observations'
                            )
                        THEN EXCLUDED.kickoff_evidence || jsonb_build_object(
                            'superseded_exact_kickoffs',
                            COALESCE(
                                football_pool_issue_matches.kickoff_evidence->'superseded_exact_kickoffs',
                                '[]'::jsonb
                            ) || COALESCE(
                                EXCLUDED.kickoff_evidence->'superseded_exact_kickoffs',
                                '[]'::jsonb
                            ),
                            'source_observations',
                            COALESCE(
                                football_pool_issue_matches.kickoff_evidence->'source_observations',
                                '[]'::jsonb
                            ) || COALESCE(
                                EXCLUDED.kickoff_evidence->'source_observations',
                                '[]'::jsonb
                            )
                        )
                        ELSE EXCLUDED.kickoff_evidence END,
                    source_full_home_goals=COALESCE(
                        EXCLUDED.source_full_home_goals,
                        football_pool_issue_matches.source_full_home_goals
                    ),
                    source_full_away_goals=COALESCE(
                        EXCLUDED.source_full_away_goals,
                        football_pool_issue_matches.source_full_away_goals
                    ),
                    source_half_home_goals=COALESCE(
                        EXCLUDED.source_half_home_goals,
                        football_pool_issue_matches.source_half_home_goals
                    ),
                    source_half_away_goals=COALESCE(
                        EXCLUDED.source_half_away_goals,
                        football_pool_issue_matches.source_half_away_goals
                    ),
                    source_product_result_code=COALESCE(
                        EXCLUDED.source_product_result_code,
                        football_pool_issue_matches.source_product_result_code
                    ),
                    source_result_semantics_key=COALESCE(
                        EXCLUDED.source_result_semantics_key,
                        football_pool_issue_matches.source_result_semantics_key
                    ),
                    source_result_source=COALESCE(
                        EXCLUDED.source_result_source,
                        football_pool_issue_matches.source_result_source
                    ),
                    source_result_evidence=CASE WHEN EXCLUDED.source_result_evidence='{}'::jsonb
                        THEN football_pool_issue_matches.source_result_evidence
                        ELSE EXCLUDED.source_result_evidence END,
                    home_win_prob=EXCLUDED.home_win_prob,draw_prob=EXCLUDED.draw_prob,
                    away_win_prob=EXCLUDED.away_win_prob,upset_score=EXCLUDED.upset_score,
                    public_heat_home=EXCLUDED.public_heat_home,
                    public_heat_draw=EXCLUDED.public_heat_draw,public_heat_away=EXCLUDED.public_heat_away,
                    fixture_id=EXCLUDED.fixture_id,identity_status=EXCLUDED.identity_status,
                    identity_evidence=EXCLUDED.identity_evidence,source_raw_json=EXCLUDED.source_raw_json""",
                (
                    issue_id,
                    m.get("match_order"),
                    identity["official_match_id"],
                    m.get("source_match_id"),
                    m.get("league_name"),
                    m.get("home_team_name"),
                    m.get("away_team_name"),
                    kickoff.replace(tzinfo=None) if kickoff else None,
                    kickoff_date,
                    kickoff_precision,
                    Json(m.get("kickoff_evidence") or {}),
                    m.get("source_full_home_goals"),
                    m.get("source_full_away_goals"),
                    m.get("source_half_home_goals"),
                    m.get("source_half_away_goals"),
                    m.get("source_product_result_code"),
                    m.get("source_result_semantics_key"),
                    m.get("source_result_source"),
                    Json(m.get("source_result_evidence") or {}),
                    m.get("home_win_prob"),
                    m.get("draw_prob"),
                    m.get("away_win_prob"),
                    m.get("upset_score"),
                    m.get("public_heat_home"),
                    m.get("public_heat_draw"),
                    m.get("public_heat_away"),
                    identity["fixture_id"],
                    identity["identity_status"],
                    Json(identity["evidence"]),
                    Json(m.get("raw_json") or {}),
                ),
            )
            stored += 1
    return stored
