"""Operational health storage layer.

Stage 8: CRUD for operational monitoring tables:
  - operational_health_snapshots
  - backup_logs
  - evidence_chain_audit_logs
  - data_contamination_audit_logs

Follows the same psycopg2 pattern as scripts/official_storage.py and
scripts/feature_storage.py.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from scripts.business_time import utc_now_iso

# ---------------------------------------------------------------------------
# operational_health_snapshots
# ---------------------------------------------------------------------------


_HEALTH_FIELDS = (
    "snapshot_date",
    "snapshot_time",
    "official_collection_success_rate",
    "odds_snapshot_missing_rate",
    "backup_success",
    "evidence_chain_completeness_rate",
    "data_contamination_count",
    "total_official_matches",
    "successful_official_collections",
    "total_odds_snapshots_expected",
    "missing_odds_snapshots",
    "total_recommendations",
    "recommendations_with_full_chain",
    "contamination_issues_found",
    "scheduler_running",
    "worker_running",
    "api_responding",
    "db_responding",
    "disk_usage_pct",
    "last_backup_at",
    "overall_health_status",
    "health_notes",
    "raw_details",
)


def store_health_snapshot(conn: Any, snapshot: dict) -> int:
    """One atomic daily write for startup and scheduled probes."""
    params = {name: snapshot.get(name) for name in _HEALTH_FIELDS}
    params.update(
        snapshot_date=snapshot["snapshot_date"],
        snapshot_time=snapshot.get("snapshot_time") or utc_now_iso(),
        data_contamination_count=snapshot.get("data_contamination_count", 0),
        overall_health_status=snapshot.get("overall_health_status", "degraded"),
        raw_details=json.dumps(snapshot.get("raw_details", {}), ensure_ascii=False),
    )
    columns = ", ".join(_HEALTH_FIELDS)
    values = ", ".join(f"%({name})s" for name in _HEALTH_FIELDS)
    updates = ", ".join(
        f"{name}=EXCLUDED.{name}" for name in _HEALTH_FIELDS if name != "snapshot_date"
    )
    with conn.cursor() as cur:
        cur.execute(
            f"""INSERT INTO operational_health_snapshots ({columns}) VALUES ({values})
                ON CONFLICT (snapshot_date) DO UPDATE SET {updates}
                RETURNING id""",
            params,
        )
        snapshot_id = cur.fetchone()[0]
    conn.commit()
    return snapshot_id


def get_latest_health_snapshot(conn: Any) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(f"""SELECT {", ".join(_HEALTH_FIELDS)}
                       FROM operational_health_snapshots ORDER BY snapshot_date DESC LIMIT 1""")
        row = cur.fetchone()
    return _row_to_dict(row, list(_HEALTH_FIELDS)) if row else None


def store_backup_log(conn: Any, log_entry: dict) -> int:
    """Insert a backup execution log entry. Returns the log id."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO backup_logs (
                backup_type, backup_path, backup_size_bytes,
                started_at, finished_at, success,
                integrity_check_passed, restore_test_passed,
                error_message, backup_command
            ) VALUES (
                %(backup_type)s, %(backup_path)s, %(backup_size_bytes)s,
                %(started_at)s, %(finished_at)s, %(success)s,
                %(integrity_check_passed)s, %(restore_test_passed)s,
                %(error_message)s, %(backup_command)s
            ) RETURNING id
            """,
            {
                "backup_type": log_entry.get("backup_type", "full"),
                "backup_path": log_entry.get("backup_path"),
                "backup_size_bytes": log_entry.get("backup_size_bytes"),
                "started_at": log_entry.get("started_at", utc_now_iso()),
                "finished_at": log_entry.get("finished_at"),
                "success": log_entry.get("success", False),
                "integrity_check_passed": log_entry.get("integrity_check_passed"),
                "restore_test_passed": log_entry.get("restore_test_passed"),
                "error_message": log_entry.get("error_message"),
                "backup_command": log_entry.get("backup_command"),
            },
        )
        log_id = cur.fetchone()[0]
    conn.commit()
    return log_id


def get_latest_backup_log(conn: Any) -> dict | None:
    """Get the most recent backup log entry."""
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM backup_logs ORDER BY started_at DESC LIMIT 1")
        row = cur.fetchone()
    if not row:
        return None
    return _row_to_dict(
        row,
        [
            "id",
            "backup_type",
            "backup_path",
            "backup_size_bytes",
            "started_at",
            "finished_at",
            "success",
            "integrity_check_passed",
            "restore_test_passed",
            "error_message",
            "backup_command",
            "created_at",
        ],
    )


def is_latest_backup_healthy(latest: dict | None, *, max_age_hours: int = 36) -> bool:
    """Judge current recoverability separately from the rolling success KPI."""
    return (
        latest is not None
        and is_archive_healthy(latest, max_age_hours=max_age_hours)
        and latest.get("restore_test_passed") is True
    )


def is_archive_healthy(latest: dict | None, *, max_age_hours: int = 36) -> bool:
    if not latest:
        return False
    if not all(latest.get(field) is True for field in ("success", "integrity_check_passed")):
        return False

    started_at = latest.get("started_at")
    if isinstance(started_at, str):
        try:
            started_at = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        except ValueError:
            return False
    if not isinstance(started_at, datetime):
        return False
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=UTC)
    return (
        timedelta(0)
        <= datetime.now(UTC) - started_at.astimezone(UTC)
        <= timedelta(hours=max_age_hours)
    )


def get_backup_success_rate(conn: Any, days: int = 30) -> dict:
    """Get backup success rate for the last N days."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                COUNT(*) AS total_backups,
                SUM(CASE WHEN success THEN 1 ELSE 0 END) AS successful_backups,
                SUM(CASE WHEN integrity_check_passed THEN 1 ELSE 0 END) AS integrity_passed
            FROM backup_logs
            WHERE started_at >= CURRENT_DATE - INTERVAL '%s days'
            """,
            (days,),
        )
        row = cur.fetchone()
    total = row[0] or 0
    success = row[1] or 0
    return {
        "total_backups": total,
        "successful_backups": success,
        "integrity_passed": row[2] or 0,
        "success_rate": round(success / total, 4) if total > 0 else 0.0,
    }


# ---------------------------------------------------------------------------
# evidence_chain_audit_logs
# ---------------------------------------------------------------------------


def get_evidence_chain_stats(conn: Any, days: int = 30) -> dict:
    """Get evidence chain completeness statistics."""
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH latest AS (
                SELECT DISTINCT ON (ticket_id, chain_details->>'item_id')
                       ticket_id, chain_complete
                FROM evidence_chain_audit_logs
                WHERE audit_time >= CURRENT_DATE - %s * INTERVAL '1 day'
                  AND ticket_id IS NOT NULL
                ORDER BY ticket_id, chain_details->>'item_id', audit_time DESC, id DESC
            ), tickets AS (
                SELECT ticket_id, bool_and(chain_complete) AS complete FROM latest GROUP BY ticket_id
            )
            SELECT count(*), count(*) FILTER (WHERE complete) FROM tickets
            """,
            (days,),
        )
        row = cur.fetchone()
    total = row[0] or 0
    complete = row[1] or 0
    return {
        "total_audited": total,
        "complete_chains": complete,
        "unique_recommendations": total,
        "has_data": total > 0,
        "completeness_rate": round(complete / total, 4) if total > 0 else None,
    }


def get_broken_chains(conn: Any, limit: int = 50) -> list[dict]:
    """Get recent recommendations with broken evidence chains."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT * FROM evidence_chain_audit_logs
            WHERE chain_complete = false
            ORDER BY audit_time DESC
            LIMIT %s
            """,
            (limit,),
        )
        rows = cur.fetchall()
    cols = [
        "id",
        "audit_time",
        "recommendation_id",
        "ticket_id",
        "odds_snapshot_id",
        "model_version_id",
        "feature_snapshot_id",
        "prediction_id",
        "chain_complete",
        "broken_link_at",
        "chain_details",
        "odds_snapshot_age_seconds",
        "feature_snapshot_age_seconds",
        "model_version_is_current",
        "created_at",
    ]
    return [_row_to_dict(r, cols) for r in rows]


# ---------------------------------------------------------------------------
# data_contamination_audit_logs
# ---------------------------------------------------------------------------


CONTAMINATION_CHECK_TYPES = (
    "pre_match_lineup",
    "post_match_odds",
    "result_leak",
    "feature_leak",
    "post_match_prediction",
    "error_analysis_scope",
)


def store_contamination_audit(conn: Any, audit: dict, *, commit: bool = True) -> int:
    """Insert a data contamination audit entry. Returns the audit id."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO data_contamination_audit_logs (
                audit_time, check_type, match_id, severity,
                contamination_detected, detail, evidence, resolved, resolution_notes
            ) VALUES (
                %(audit_time)s, %(check_type)s, %(match_id)s, %(severity)s,
                %(contamination_detected)s, %(detail)s, %(evidence)s,
                %(resolved)s, %(resolution_notes)s
            ) RETURNING id
            """,
            {
                "audit_time": audit.get("audit_time", utc_now_iso()),
                "check_type": audit["check_type"],
                "match_id": audit.get("match_id"),
                "severity": audit.get("severity", "info"),
                "contamination_detected": audit.get("contamination_detected", False),
                "detail": audit.get("detail"),
                "evidence": json.dumps(audit.get("evidence", {}), ensure_ascii=False),
                "resolved": audit.get("resolved", False),
                "resolution_notes": audit.get("resolution_notes"),
            },
        )
        audit_id = cur.fetchone()[0]
    if commit:
        conn.commit()
    return audit_id


def get_contamination_stats(conn: Any, days: int = 30) -> dict:
    """Get data contamination audit statistics."""
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH audit_rows AS MATERIALIZED (
                SELECT * FROM data_contamination_audit_logs
                WHERE audit_time >= CURRENT_DATE - %s * INTERVAL '1 day'
                  AND check_type = ANY(%s)
            ), latest_checks AS (
                SELECT DISTINCT ON (check_type, COALESCE(match_id, -1))
                       contamination_detected, severity, resolved
                FROM audit_rows
                ORDER BY check_type, COALESCE(match_id, -1), audit_time DESC, id DESC
            ), latest_time AS (
                SELECT MAX(audit_time) AS audit_time FROM audit_rows
            ), check_states AS (
                SELECT DISTINCT ON (check_type) check_type, audit_time, evidence
                FROM audit_rows
                ORDER BY check_type, audit_time DESC, id DESC
            )
            SELECT
                COUNT(*) AS total_checks,
                SUM(CASE WHEN contamination_detected AND NOT resolved THEN 1 ELSE 0 END)
                    AS contamination_found,
                SUM(CASE WHEN severity = 'critical' AND contamination_detected AND NOT resolved
                         THEN 1 ELSE 0 END) AS critical_found,
                (SELECT COUNT(*) FROM check_states
                 WHERE evidence->>'check_status' = 'failed'
                   AND audit_time = (SELECT audit_time FROM latest_time)) AS failed_checks,
                %s - (SELECT COUNT(*) FROM check_states
                      WHERE evidence->>'check_status' = 'passed'
                        AND audit_time = (SELECT audit_time FROM latest_time)
                        AND audit_time >= timezone('UTC', NOW()) - INTERVAL '30 hours'
                     ) AS incomplete_checks,
                (SELECT audit_time FROM latest_time) AS latest_audit_time,
                (SELECT MAX(audit_time) FROM (
                    SELECT audit_time FROM audit_rows
                    WHERE match_id IS NULL AND evidence->>'check_status' = 'passed'
                    GROUP BY audit_time
                    HAVING COUNT(DISTINCT check_type) = %s
                ) completed_audits) AS last_successful_audit_time
            FROM latest_checks
            """,
            (
                days,
                list(CONTAMINATION_CHECK_TYPES),
                len(CONTAMINATION_CHECK_TYPES),
                len(CONTAMINATION_CHECK_TYPES),
            ),
        )
        row = cur.fetchone()
    total = row[0] or 0
    return {
        "total_checks": total,
        "contamination_found": row[1] or 0,
        "critical_found": row[2] or 0,
        "has_data": total > 0,
        "failed_checks": int(row[3] or 0),
        "incomplete_checks": int(row[4]),
        "checks_complete": int(row[4]) == 0,
        "latest_audit_time": row[5].isoformat() if row[5] is not None else None,
        "last_successful_audit_time": row[6].isoformat() if row[6] is not None else None,
    }


def get_recent_contamination_issues(conn: Any, limit: int = 50) -> list[dict]:
    """Get recent contamination issues detected."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT * FROM (
                SELECT DISTINCT ON (check_type, COALESCE(match_id, -1)) *
                FROM data_contamination_audit_logs
                WHERE contamination_detected = true AND NOT resolved
                ORDER BY check_type, COALESCE(match_id, -1), audit_time DESC, id DESC
            ) latest_issues
            ORDER BY audit_time DESC, id DESC
            LIMIT %s
            """,
            (limit,),
        )
        rows = cur.fetchall()
    cols = [
        "id",
        "audit_time",
        "check_type",
        "match_id",
        "severity",
        "contamination_detected",
        "detail",
        "evidence",
        "resolved",
        "resolution_notes",
        "created_at",
    ]
    return [_row_to_dict(r, cols) for r in rows]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _row_to_dict(row: tuple, columns: list[str]) -> dict:
    """Convert a DB row tuple to a dict with named columns."""
    result = {}
    for i, col in enumerate(columns):
        if i < len(row):
            val = row[i]
            # Convert datetime objects to ISO strings
            if isinstance(val, datetime):
                val = val.isoformat()
            result[col] = val
    return result
