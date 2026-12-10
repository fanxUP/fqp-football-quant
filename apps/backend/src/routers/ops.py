"""Operational health, metrics, evidence-chain, contamination, and backup endpoints (Stage 8)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Query

from apps.backend.src.db import get_db
from apps.backend.src.services.pipeline_status import get_pipeline_snapshot, utc_iso
from scripts.local.service_health import get_live_service_status
from scripts.ops_storage import (
    get_backup_success_rate,
    get_broken_chains,
    get_contamination_stats,
    get_evidence_chain_stats,
    get_health_history,
    get_latest_backup_log,
    get_latest_health_snapshot,
    get_recent_contamination_issues,
    is_latest_backup_healthy,
)
from scripts.sporttery_collection_health import get_sporttery_collection_issues
from scripts.sporttery_sales import get_sporttery_sales_window

router = APIRouter(tags=["ops"])


@router.get("/api/ops/pipeline")
def get_pipeline_status():
    """Get data source health + latest job run statuses for the Data Health dashboard."""
    with get_db() as conn:
        snapshot = get_pipeline_snapshot(conn)
        issues = get_sporttery_collection_issues(conn, get_sporttery_sales_window())
    return {**snapshot, "collection_alerts": [issue for issue in issues if issue["alert"]]}


@router.get("/api/ops/health")
def get_operational_health():
    """Get current operational health status (Stage 8 KPIs)."""
    with get_db() as conn:
        snapshot = get_latest_health_snapshot(conn)

    if not snapshot:
        return {
            "status": "no_data",
            "message": "No health snapshots yet. Run collect_health_metrics job first.",
            "metrics": {},
        }

    live_services = get_live_service_status(api_responding=True, db_responding=True)
    status = snapshot.get("overall_health_status", "unknown")
    notes = str(snapshot.get("health_notes") or "")
    offline_labels = [
        label
        for key, label in {
            "scheduler_running": "Scheduler 心跳中断",
            "worker_running": "Worker 心跳中断",
            "api_responding": "API 不可用",
            "db_responding": "数据库不可用",
        }.items()
        if not live_services[key]
    ]
    if offline_labels:
        status = "critical"
        notes = "; ".join(filter(None, [notes, *offline_labels]))

    snapshot_time = utc_iso(snapshot.get("snapshot_time"))
    parsed_snapshot = None
    if snapshot_time:
        try:
            parsed_snapshot = datetime.fromisoformat(snapshot_time.replace("Z", "+00:00"))
        except ValueError:
            pass
    if parsed_snapshot and datetime.now(UTC) - parsed_snapshot > timedelta(hours=30):
        if status == "healthy":
            status = "degraded"
        notes = "; ".join(filter(None, [notes, "健康指标快照超过30小时未更新"]))

    return {
        "status": status,
        "snapshot_date": snapshot.get("snapshot_date"),
        "snapshot_time": snapshot_time,
        "live_checked_at": utc_iso(datetime.now(UTC)),
        "metrics": {
            "uptime_days": snapshot.get("continuous_uptime_days"),
            "official_collection_rate": snapshot.get("official_collection_success_rate"),
            "odds_missing_rate": snapshot.get("odds_snapshot_missing_rate"),
            "review_generation_rate": snapshot.get("review_generation_success_rate"),
            "backup_success": snapshot.get("backup_success"),
            "evidence_chain_completeness": snapshot.get("evidence_chain_completeness_rate"),
            "data_contamination_count": snapshot.get("data_contamination_count"),
        },
        "services": {
            "scheduler": live_services["scheduler_running"],
            "worker": live_services["worker_running"],
            "api": live_services["api_responding"],
            "db": live_services["db_responding"],
        },
        "disk_usage_pct": snapshot.get("disk_usage_pct"),
        "notes": notes,
    }


@router.get("/api/ops/metrics")
def get_operational_metrics(days: int = Query(30)):
    """Get historical operational health metrics."""
    with get_db() as conn:
        history = get_health_history(conn, days=min(days, 90))

    return {
        "days": days,
        "metrics": [
            {
                "date": h.get("snapshot_date"),
                "overall": h.get("overall_health_status"),
                "official_rate": h.get("official_collection_success_rate"),
                "odds_missing_rate": h.get("odds_snapshot_missing_rate"),
                "review_rate": h.get("review_generation_success_rate"),
                "backup_ok": h.get("backup_success"),
                "evidence_completeness": h.get("evidence_chain_completeness_rate"),
                "contamination": h.get("data_contamination_count"),
                "uptime_days": h.get("continuous_uptime_days"),
                "disk_pct": h.get("disk_usage_pct"),
            }
            for h in history
        ],
        "total": len(history),
    }


@router.get("/api/ops/evidence-chain")
def get_evidence_chain_audit(
    days: int = Query(7),
    show_broken: bool = Query(False),
):
    """Get evidence chain audit results."""
    with get_db() as conn:
        stats = get_evidence_chain_stats(conn, days=days)
        broken = get_broken_chains(conn, limit=50) if show_broken else []

    return {
        "status": "ok" if stats["has_data"] else "no_data",
        "period_days": days,
        "stats": stats,
        "broken_chains": broken if show_broken else [],
        "passes_stage8": bool(
            stats["has_data"]
            and stats["completeness_rate"] is not None
            and stats["completeness_rate"] >= 1.0
        ),
    }


@router.get("/api/ops/contamination-audit")
def get_contamination_audit(days: int = Query(30)):
    """Get data contamination audit results."""
    with get_db() as conn:
        stats = get_contamination_stats(conn, days=days)
        issues = get_recent_contamination_issues(conn, limit=50)

    return {
        "status": (
            "no_data"
            if not stats["has_data"]
            else "ok"
            if stats.get("checks_complete", False)
            else "incomplete"
        ),
        "period_days": days,
        "stats": stats,
        "issues": issues,
        "passes_stage8": bool(
            stats["has_data"]
            and stats.get("checks_complete", False)
            and stats["contamination_found"] == 0
        ),
    }


@router.get("/api/ops/backups")
def get_backup_status(days: int = Query(30)):
    """Get backup execution history and success rate."""
    with get_db() as conn:
        success_rate = get_backup_success_rate(conn, days=days)
        latest = get_latest_backup_log(conn)

    return {
        "period_days": days,
        "success_rate": success_rate,
        "latest_backup": latest,
        "passes_stage8": is_latest_backup_healthy(latest),
    }
