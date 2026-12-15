"""Read-only frozen reports and historical interpretations."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Path

from apps.backend.src.db import get_db
from apps.backend.src.services.agent_workspace_store import get_workspace_task_for_source

router = APIRouter(prefix="/api/report-automation", tags=["report-automation"])

_SOURCE_REPORT_TYPES = {
    "post_daily": "daily",
    "post_weekly": "weekly",
    "post_monthly": "monthly",
}


def get_report_snapshot_for_source(
    conn, *, source_type: Literal["post_daily", "post_weekly", "post_monthly"], source_ref: str
) -> dict | None:
    """Expose the small immutable report summary needed by the report page.

    Match cards and stored prompts are intentionally excluded: the detail UI
    receives only confirmed aggregate facts and research-quality metrics.
    """
    report_type = _SOURCE_REPORT_TYPES[source_type]
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT run.source_snapshot_json,
                   COALESCE((
                       SELECT MAX(revision.revision)
                       FROM report_generation_revisions revision
                       WHERE revision.report_type = run.report_type
                         AND revision.period_key = run.period_key
                   ), 0) AS snapshot_revision
            FROM report_generation_runs run
            WHERE run.report_type = %s AND run.period_key = %s AND run.status = 'completed'
            """,
            (report_type, source_ref),
        )
        row = cur.fetchone()
    if not row or not isinstance(row[0], dict):
        return None
    snapshot = row[0]
    report = {
        "sourceType": source_type,
        "sourceRef": source_ref,
        "schemaVersion": snapshot.get("schemaVersion", 1),
        "snapshotRevision": int(row[1] or 0),
        "researchMetrics": snapshot.get("researchMetrics"),
        "researchBreakdowns": snapshot.get("researchBreakdowns"),
        "performanceMetrics": snapshot.get("performanceMetrics"),
        "performanceBreakdowns": snapshot.get("performanceBreakdowns"),
        "evidenceSummary": snapshot.get("evidenceSummary"),
        "upsetSummary": snapshot.get("upsetSummary"),
        "upsetReport": snapshot.get("upsetReport"),
    }
    backfill = snapshot.get("backfill")
    report["interpretationRequiresRefresh"] = bool(
        isinstance(backfill, dict) and backfill.get("interpretationRequiresRefresh")
    )
    if source_type == "post_daily":
        report["dailyReview"] = snapshot.get("dailyReview")
    else:
        report["aggregate"] = snapshot.get("aggregate")
        report["dailyReportRefs"] = snapshot.get("dailyReportRefs", [])
    return report


@router.get("/archive/{source_type}/{source_ref}")
def get_report_automation_archive(
    source_type: Literal["post_daily", "post_weekly", "post_monthly"],
    source_ref: str = Path(min_length=1, max_length=64),
):
    """Return only the dedicated automatic report archived for this fixed source."""
    with get_db() as conn:
        task = get_workspace_task_for_source(
            conn,
            agent_code="post_match_report_agent",
            source_type=source_type,
            source_ref=source_ref,
        )
    return {"task": task}


@router.get("/snapshot/{source_type}/{source_ref}")
def get_report_automation_snapshot(
    source_type: Literal["post_daily", "post_weekly", "post_monthly"],
    source_ref: str = Path(min_length=1, max_length=64),
):
    with get_db() as conn:
        report = get_report_snapshot_for_source(
            conn,
            source_type=source_type,
            source_ref=source_ref,
        )
    return {"report": report}
