from __future__ import annotations

import json
from typing import Any

# ---------------------------------------------------------------------------
# Agent registry
# ---------------------------------------------------------------------------


def seed_agent_registry(conn: Any, agents: list[dict]) -> int:
    """Idempotent seed of agent_registry from YAML config. Returns count inserted."""
    sql = """
        INSERT INTO agent_registry (agent_name, agent_type, description,
                                    permission_level, is_active, created_at, updated_at)
        VALUES (%(agent_name)s, %(agent_type)s, %(description)s,
                %(permission_level)s, true, now(), now())
        ON CONFLICT (agent_name) DO NOTHING
    """
    count = 0
    with conn.cursor() as cur:
        for a in agents:
            cur.execute(
                sql,
                {
                    "agent_name": a.get("name", ""),
                    "agent_type": a.get("type", ""),
                    "description": a.get("description", ""),
                    "permission_level": a.get("permission_level", "P2"),
                },
            )
            if cur.rowcount and cur.rowcount > 0:
                count += 1
    conn.commit()
    return count


def start_job_run(conn: Any, job: dict) -> int | None:
    """Insert a new ai_job_run and return its id."""
    sql = """
        INSERT INTO ai_job_runs (
            job_code, job_name, owner_agent, schedule_type, environment,
            input_snapshot_refs, status, started_at, created_at
        ) VALUES (
            %(job_code)s, %(job_name)s, %(owner_agent)s, %(schedule_type)s,
            %(environment)s, %(input_snapshot_refs)s, 'running', now(), now()
        )
        RETURNING id
    """
    params = {
        "job_code": job.get("job_code", ""),
        "job_name": job.get("job_name", ""),
        "owner_agent": job.get("owner_agent", ""),
        "schedule_type": job.get("schedule_type", "cron"),
        "environment": job.get("environment", "prod"),
        "input_snapshot_refs": json.dumps(job.get("input_snapshot_refs", {}))
        if job.get("input_snapshot_refs")
        else None,
    }
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    conn.commit()
    return row[0] if row else None


def finish_job_run(
    conn: Any,
    run_id: int,
    status: str,
    output_refs: dict | None = None,
    error: str | None = None,
) -> bool:
    """Finish this running audit once; preserve terminal facts on late retries."""
    sql = """
        WITH finish_clock AS MATERIALIZED (SELECT clock_timestamp() AS finished)
        UPDATE ai_job_runs
        SET status = %(status)s,
            output_refs = %(output_refs)s,
            error_message = %(error)s,
            finished_at = finished,
            duration_ms = CASE WHEN
                EXTRACT(EPOCH FROM (finished - started_at)) * 1000 BETWEEN 0 AND 2147483647
                THEN FLOOR(EXTRACT(EPOCH FROM (finished - started_at)) * 1000)::BIGINT
                ELSE NULL END
        FROM finish_clock
        WHERE id = %(run_id)s AND status = 'running'
    """
    params = {
        "run_id": run_id,
        "status": status,
        "output_refs": json.dumps(output_refs, ensure_ascii=False) if output_refs else None,
        "error": error,
    }
    with conn.cursor() as cur:
        cur.execute(sql, params)
        updated = cur.rowcount == 1
    conn.commit()
    return updated


def list_job_runs(
    conn: Any,
    status: str | None = None,
    job_code: str | None = None,
    limit: int = 50,
) -> list[dict]:
    """List AI job runs, optionally filtered."""
    clauses = []
    params: dict = {"limit": limit}
    if status:
        clauses.append("status = %(status)s")
        params["status"] = status
    if job_code:
        clauses.append("job_code = %(job_code)s")
        params["job_code"] = job_code
    where = " AND ".join(clauses) if clauses else "TRUE"

    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT id, job_code, job_name, owner_agent, schedule_type,
                   environment, status, retry_count, started_at,
                   finished_at, duration_ms, error_message, created_at
            FROM ai_job_runs
            WHERE {where}
            ORDER BY created_at DESC
            LIMIT %(limit)s
            """,
            params,
        )
        rows = cur.fetchall()

    def _ts(v: Any) -> str | None:
        if v is None:
            return None
        return v.isoformat() if hasattr(v, "isoformat") else str(v)

    return [
        {
            "id": r[0],
            "job_code": r[1],
            "job_name": r[2],
            "owner_agent": r[3],
            "schedule_type": r[4],
            "environment": r[5],
            "status": r[6],
            "retry_count": r[7],
            "started_at": _ts(r[8]),
            "finished_at": _ts(r[9]),
            "duration_ms": r[10],
            "error_message": r[11],
            "created_at": _ts(r[12]),
        }
        for r in rows
    ]


def get_agent_summary(conn: Any) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute("""
            SELECT COUNT(*) FILTER (WHERE status = 'running'),
                   COUNT(*) FILTER (WHERE status = 'running' AND started_at < now() - interval '30 minutes'),
                   COUNT(*) FILTER (WHERE status = 'failed' AND created_at >= now() - interval '24 hours')
            FROM ai_job_runs
            WHERE status = 'running' OR (status = 'failed' AND created_at >= now() - interval '24 hours')
        """)
        running, stale, failed = cur.fetchone()
    return {
        "running_jobs": running,
        "stale_jobs": stale,
        "failed_jobs_24h": failed,
    }


def list_stale_jobs(conn: Any, threshold_minutes: int = 30, limit: int = 50) -> list[dict]:
    """List running jobs older than the operational timeout threshold."""
    if threshold_minutes < 1:
        raise ValueError("threshold_minutes must be positive")
    with conn.cursor() as cur:
        cur.execute(
            """SELECT id, job_code, job_name, owner_agent, started_at,
                      EXTRACT(EPOCH FROM (now() - started_at)) / 60,
                      input_snapshot_refs
               FROM ai_job_runs
               WHERE status = 'running'
                 AND started_at < now() - (%s * interval '1 minute')
               ORDER BY started_at ASC LIMIT %s""",
            (threshold_minutes, limit),
        )
        rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "job_code": r[1],
            "job_name": r[2],
            "owner_agent": r[3],
            "started_at": r[4].isoformat() if hasattr(r[4], "isoformat") else str(r[4]),
            "running_minutes": round(float(r[5] or 0), 1),
            "input_refs": r[6],
        }
        for r in rows
    ]
