from __future__ import annotations

from fastapi import APIRouter, HTTPException, Path, Query

from apps.backend.src.db import get_db
from apps.backend.src.services.execution_evidence import get_execution_detail as _execution_detail
from scripts.agent_storage import (
    get_agent_summary as _get_summary,
)
from scripts.agent_storage import (
    list_job_runs as _list_jobs,
)
from scripts.agent_storage import (
    list_stale_jobs as _list_stale_jobs,
)
from scripts.local.scheduler_heartbeat import get_scheduler_status

router = APIRouter(tags=["agents"])


@router.get("/api/ai-jobs")
def list_ai_jobs(
    status: str | None = Query(None),
    job_code: str | None = Query(None),
    limit: int = Query(50),
):
    """List AI job runs, optionally filtered."""
    with get_db() as conn:
        jobs = _list_jobs(conn, status=status, job_code=job_code, limit=limit)
    return {"jobs": jobs, "total": len(jobs)}


@router.get("/api/agent-summary")
def agent_summary():
    """Return counts for the Agent operations overview."""
    with get_db() as conn:
        summary = _get_summary(conn)
    return {"summary": summary, "scheduler": get_scheduler_status()}


@router.get("/api/agent-stale-jobs")
def stale_agent_jobs(
    threshold_minutes: int = Query(30, ge=1),
    limit: int = Query(50, ge=1, le=200),
):
    """List running jobs exceeding the operational timeout threshold."""
    with get_db() as conn:
        jobs = _list_stale_jobs(conn, threshold_minutes=threshold_minutes, limit=limit)
    return {"jobs": jobs, "total": len(jobs), "threshold_minutes": threshold_minutes}


@router.get("/api/ai-jobs/{run_id}")
def execution_detail(run_id: int = Path(..., ge=1, le=9_223_372_036_854_775_807)):
    """Existing run metadata plus an allowlisted reference projection."""
    with get_db() as conn:
        detail = _execution_detail(conn, run_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Execution not found")
    return detail
