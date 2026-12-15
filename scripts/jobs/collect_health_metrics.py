"""Operational health metrics collection job.

Stores results in operational_health_snapshots for dashboard and alerting.
"""

from __future__ import annotations

import os
import shutil
from datetime import UTC, date, datetime
from typing import Any

from apps.backend.src.db import get_db
from scripts.business_time import business_today
from scripts.local.service_health import get_live_service_status
from scripts.ops_storage import (
    get_backup_success_rate,
    get_contamination_stats,
    get_evidence_chain_stats,
    get_latest_backup_log,
    is_latest_backup_healthy,
    store_health_snapshot,
)


def _now() -> str:
    return datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds")


def _compute_official_collection_rate(conn: Any, business_date: date | None = None) -> dict:
    """Compute official data collection success rate for today."""
    today = business_date or business_today()
    with conn.cursor() as cur:
        # Count matches in Selling status that should have been collected
        cur.execute(
            """
            SELECT COUNT(*) FROM official_matches
            WHERE sale_status = 'selling'
              AND DATE(kickoff_time) >= %(today)s
            """,
            {"today": today},
        )
        total = cur.fetchone()[0] or 0

        # Count successfully collected (have odds snapshots)
        cur.execute(
            """
            SELECT COUNT(DISTINCT m.id) FROM official_matches m
            JOIN official_odds_snapshots os ON os.match_id = m.id
            WHERE m.sale_status = 'selling'
              AND DATE(m.kickoff_time) >= %(today)s
            """,
            {"today": today},
        )
        collected = cur.fetchone()[0] or 0

    rate = round(collected / total, 4) if total > 0 else 1.0
    return {
        "total_official_matches": total,
        "successful_official_collections": collected,
        "rate": rate,
    }


def _compute_odds_missing_rate(conn: Any) -> dict:
    """Compute odds snapshot missing rate.

    An odds snapshot is "missing" if a Selling match has no snapshot
    within 45 minutes, allowing a 15-minute grace over the 30-minute policy.
    """
    with conn.cursor() as cur:
        # Total expected snapshots (one per Selling match)
        cur.execute(
            """SELECT COUNT(*) FROM official_matches
               WHERE sale_status = 'selling'
                 AND kickoff_time > timezone('Asia/Shanghai', NOW())"""
        )
        total = cur.fetchone()[0] or 0

        # Missing: matches outside the 30-minute policy plus 15-minute grace.
        cur.execute(
            """
            SELECT COUNT(*) FROM official_matches m
            WHERE m.sale_status = 'selling'
              AND m.kickoff_time > timezone('Asia/Shanghai', NOW())
              AND NOT EXISTS (
                SELECT 1 FROM official_odds_snapshots os
                WHERE os.match_id = m.id
                  AND os.snapshot_time >= NOW() - INTERVAL '45 minutes'
              )
            """
        )
        missing = cur.fetchone()[0] or 0

    rate = round(missing / total, 4) if total > 0 else 0.0
    return {
        "total_odds_snapshots_expected": total,
        "missing_odds_snapshots": missing,
        "rate": rate,
    }


def _get_disk_usage() -> float | None:
    """Get disk usage percentage for the data directory."""
    data_dir = os.environ.get("FQP_DATA_DIR", "./data")
    for path in (data_dir, "/"):
        try:
            usage = shutil.disk_usage(path)
            return round((usage.used / usage.total) * 100, 2)
        except OSError:
            continue
    return None


def _latest_backup_timestamp(latest_backup: dict[str, Any] | None) -> Any:
    """Expose the latest completed backup time in the normalized health row."""
    if not latest_backup:
        return None
    return (
        latest_backup.get("finished_at")
        or latest_backup.get("started_at")
        or latest_backup.get("created_at")
    )


def run(dry_run: bool = False) -> dict[str, Any]:
    """Collect operational health metrics for today."""
    snap_time = _now()
    today = business_today()

    with get_db() as conn:
        # Official collection success rate
        official = _compute_official_collection_rate(conn, today)

        # Odds snapshot missing rate
        odds_missing = _compute_odds_missing_rate(conn)

        # Backup success rate (last 30 days)
        backups = get_backup_success_rate(conn, days=30)
        latest_backup = get_latest_backup_log(conn)

        # Evidence chain completeness
        evidence = get_evidence_chain_stats(conn, days=30)

        # Data contamination
        contamination = get_contamination_stats(conn, days=30)

        # System services
        services = get_live_service_status()

        # Disk usage
        disk_pct = _get_disk_usage()

        # Determine overall health status
        official_ok = official["rate"] >= 0.98
        odds_ok = odds_missing["rate"] <= 0.02
        backup_ok = is_latest_backup_healthy(latest_backup)
        evidence_ok = bool(
            evidence["has_data"]
            and evidence["completeness_rate"] is not None
            and evidence["completeness_rate"] >= 1.0
        )
        contamination_ok = bool(
            contamination["has_data"]
            and contamination.get("checks_complete", False)
            and contamination["contamination_found"] == 0
        )

        services_ok = all(services.values())
        all_ok = all(
            [
                official_ok,
                odds_ok,
                backup_ok,
                evidence_ok,
                contamination_ok,
                services_ok,
            ]
        )
        any_critical = not official_ok or contamination["critical_found"] > 0 or not services_ok

        if all_ok:
            overall = "healthy"
            notes = "采集、备份、审计和服务检查通过。"
        elif any_critical:
            overall = "critical"
            notes_parts = []
            if not official_ok:
                notes_parts.append(f"官方采集率 {official['rate']:.1%} < 98%")
            if contamination["critical_found"] > 0:
                notes_parts.append(f"数据污染 {contamination['critical_found']} 条")
            offline_services = [
                label
                for key, label in {
                    "scheduler_running": "Scheduler",
                    "worker_running": "Worker",
                    "api_responding": "API",
                    "db_responding": "数据库",
                }.items()
                if not services[key]
            ]
            if offline_services:
                notes_parts.append("服务中断: " + ", ".join(offline_services))
            notes = "; ".join(notes_parts)
        else:
            overall = "degraded"
            notes_parts = []
            if not odds_ok:
                notes_parts.append(f"赔率缺失率 {odds_missing['rate']:.1%} > 2%")
            if not backup_ok:
                notes_parts.append("最近备份超时或未通过恢复校验")
            if not evidence_ok:
                if evidence["has_data"] and evidence["completeness_rate"] is not None:
                    notes_parts.append(f"证据链完整率 {evidence['completeness_rate']:.1%} < 100%")
                else:
                    notes_parts.append("证据链暂无审计样本")
            if not contamination_ok and not contamination["has_data"]:
                notes_parts.append("污染审计暂无样本")
            elif contamination["contamination_found"] > 0:
                notes_parts.append(f"数据污染 {contamination['contamination_found']} 条待处理")
            notes = "; ".join(notes_parts) if notes_parts else "Some metrics below target."

        if contamination["has_data"] and not contamination.get("checks_complete", False):
            notes += "; 污染审计未完成，不能判定全部数据正常"

        contamination_count = (
            contamination["contamination_found"]
            if (
                contamination["has_data"]
                and (
                    contamination.get("checks_complete", False)
                    or contamination["contamination_found"] > 0
                )
            )
            else None
        )

        # Assemble snapshot
        snapshot = {
            "snapshot_date": today.isoformat(),
            "snapshot_time": snap_time,
            "official_collection_success_rate": official["rate"],
            "odds_snapshot_missing_rate": odds_missing["rate"],
            "backup_success": backup_ok,
            "evidence_chain_completeness_rate": evidence["completeness_rate"],
            "data_contamination_count": contamination_count,
            "total_official_matches": official["total_official_matches"],
            "successful_official_collections": official["successful_official_collections"],
            "total_odds_snapshots_expected": odds_missing["total_odds_snapshots_expected"],
            "missing_odds_snapshots": odds_missing["missing_odds_snapshots"],
            "total_recommendations": evidence["unique_recommendations"],
            "recommendations_with_full_chain": evidence["complete_chains"],
            "contamination_issues_found": contamination["contamination_found"],
            "scheduler_running": services["scheduler_running"],
            "worker_running": services["worker_running"],
            "api_responding": services["api_responding"],
            "db_responding": services["db_responding"],
            "disk_usage_pct": disk_pct,
            "last_backup_at": _latest_backup_timestamp(latest_backup),
            "overall_health_status": overall,
            "health_notes": notes,
            "raw_details": {
                "official": official,
                "odds_missing": odds_missing,
                "backups": backups,
                "latest_backup": latest_backup,
                "evidence": evidence,
                "contamination": contamination,
                "services": services,
            },
        }

        if not dry_run:
            store_health_snapshot(conn, snapshot)

    return {
        "status": "ok" if not dry_run else "dry_run",
        "overall_health": overall,
        "metrics": {
            "official_collection_rate": official["rate"],
            "odds_missing_rate": odds_missing["rate"],
            "backup_success_rate": backups["success_rate"],
            "evidence_chain_completeness": evidence["completeness_rate"],
            "data_contamination_count": contamination_count,
            "disk_usage_pct": disk_pct,
        },
        "notes": notes,
    }


if __name__ == "__main__":
    import sys

    dry = "--dry-run" in sys.argv
    result = run(dry_run=dry)
    print(result)
