"""Read-only Agent decisions at the original public URL."""

from fastapi import APIRouter, Query

from apps.backend.src.db import get_db
from scripts.daily_decision_storage import list_agent_daily_decisions

router = APIRouter(tags=["competition"])


@router.get("/api/competition/decisions")
def get_agent_daily_decisions(limit: int = Query(14, ge=1, le=90), include_pending: bool = False):
    """Return recent Agent daily decision states for review."""
    with get_db() as conn:
        decisions = list_agent_daily_decisions(conn, limit=limit, include_pending=include_pending)
    return {"decisions": decisions, "total": len(decisions)}
