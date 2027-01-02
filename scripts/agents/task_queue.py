from __future__ import annotations

from apps.backend.src.db import get_db
from scripts.agent_storage import (
    finish_job_run,
    start_job_run,
)

MANUAL_JOBS = {
    "train_feature_explanation",
    "train_probability_calibration",
    "evidence_chain_validation",
    "data_contamination_audit",
}


def check_job_dependencies(job_codes: list[str]) -> None:
    """Require the latest local run of each dependency to be completed.

    An absent dependency or a latest run that is not completed blocks the new
    job before it writes a ``running`` record.
    """
    if not job_codes:
        return
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT DISTINCT ON (job_code) job_code, status
                   FROM ai_job_runs
                   WHERE job_code = ANY(%s)
                   ORDER BY job_code, created_at DESC, id DESC""",
                (job_codes,),
            )
            latest = {row[0]: row[1] for row in cur.fetchall()}
    # Jobs in this repo use both ``completed`` (generic wrappers) and ``ok``
    # (self-tracked data/model jobs) for a successful terminal state.  Both
    # must satisfy downstream dependencies; otherwise recommendation jobs are
    # blocked even though model prediction finished successfully.
    successful_statuses = {"completed", "ok"}
    blocked = [code for code in job_codes if latest.get(code) not in successful_statuses]
    if blocked:
        raise RuntimeError("Job dependencies not completed: " + ", ".join(blocked))


def start_tracked_job(
    job_code: str,
    owner_agent: str,
    input_refs: dict,
    dependencies: list[str] | None = None,
) -> int | None:
    """Start a local job run for a real scheduler/worker entrypoint."""
    dependency_list = dependencies or []
    check_job_dependencies(dependency_list)
    tracked_input_refs = dict(input_refs)
    if dependency_list:
        tracked_input_refs["dependencies"] = dependency_list
    with get_db() as conn:
        # Matching job codes do not prove that a previous execution stopped.
        # Only protocol-specific owners may reconcile their own interrupted runs.
        return start_job_run(
            conn,
            {
                "job_code": job_code,
                "job_name": job_code,
                "owner_agent": owner_agent,
                "schedule_type": "manual" if job_code in MANUAL_JOBS else "scheduled",
                "environment": "local",
                "input_snapshot_refs": tracked_input_refs,
            },
        )


def finish_tracked_job(
    run_id: int | None,
    status: str,
    output_refs: dict | None = None,
    error: str | None = None,
) -> None:
    """Finish a tracked job without hiding a missing tracking id."""
    if run_id is None:
        return
    with get_db() as conn:
        finish_job_run(conn, run_id, status, output_refs=output_refs, error=error)
