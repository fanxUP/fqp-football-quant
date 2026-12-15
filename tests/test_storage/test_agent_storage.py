"""Unit tests for agent_storage.py — agent registry and job runs."""

from __future__ import annotations

from unittest.mock import MagicMock

from scripts.agent_storage import (
    finish_job_run,
    get_agent_summary,
    list_job_runs,
    seed_agent_registry,
    start_job_run,
)


def _mock_conn(fetchone=None, fetchall=None, rowcount=1):
    """Create a mock connection with cursor."""
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_cur.fetchone.return_value = fetchone
    mock_cur.fetchall.return_value = fetchall if fetchall is not None else []
    mock_cur.rowcount = rowcount
    return mock_conn, mock_cur


class TestSeedAgentRegistry:
    def test_inserts_new_agents(self):
        agents = [
            {"name": "orchestrator", "type": "system", "description": "Main orchestrator"},
            {"name": "data_collector", "type": "worker", "description": "Collects data"},
        ]
        mock_conn, mock_cur = _mock_conn(rowcount=1)

        count = seed_agent_registry(mock_conn, agents)
        assert count == 2
        assert mock_cur.execute.call_count == 2
        mock_conn.commit.assert_called_once()

    def test_skips_existing_agents(self):
        agents = [{"name": "existing_agent", "type": "worker"}]
        mock_conn, mock_cur = _mock_conn(rowcount=0)  # ON CONFLICT DO NOTHING → 0 rows

        count = seed_agent_registry(mock_conn, agents)
        assert count == 0

    def test_uses_default_permission_level(self):
        agents = [{"name": "test_agent", "type": "worker"}]
        mock_conn, mock_cur = _mock_conn(rowcount=1)

        seed_agent_registry(mock_conn, agents)
        call_args = mock_cur.execute.call_args[0][1]
        assert call_args["permission_level"] == "P2"


class TestJobRuns:
    def test_finish_does_not_claim_to_change_a_terminal_or_missing_run(self):
        mock_conn, _ = _mock_conn(rowcount=0)
        assert finish_job_run(mock_conn, 100, "failed", error="late error") is False
        mock_conn.commit.assert_called_once()

    def test_finish_only_updates_running_run_and_uses_wall_clock(self):
        mock_conn, mock_cur = _mock_conn()
        assert finish_job_run(mock_conn, 100, "completed") is True
        query = mock_cur.execute.call_args.args[0]
        assert "status = 'running'" in query
        assert "clock_timestamp()" in query
        assert "2147483647" in query

    def test_start_job_run_returns_id(self):
        mock_conn, mock_cur = _mock_conn(fetchone=[100])

        job = {"job_code": "JOB-001", "job_name": "Test job", "owner_agent": "agent_x"}
        result = start_job_run(mock_conn, job)
        assert result == 100
        mock_conn.commit.assert_called_once()

    def test_finish_job_run_updates_and_returns_true(self):
        mock_conn, mock_cur = _mock_conn()

        result = finish_job_run(mock_conn, 100, "completed", output_refs={"count": 5})
        assert result is True
        mock_conn.commit.assert_called_once()

    def test_finish_job_run_with_error(self):
        mock_conn, mock_cur = _mock_conn()

        result = finish_job_run(mock_conn, 100, "failed", error="Something went wrong")
        assert result is True
        call_args = mock_cur.execute.call_args[0][1]
        assert call_args["error"] == "Something went wrong"

    def test_list_job_runs_with_filters(self):
        now = MagicMock(isoformat=lambda: "2025-01-01T00:00:00")
        mock_conn, mock_cur = _mock_conn(
            fetchall=[
                (
                    1,
                    "J-001",
                    "Job",
                    "agent",
                    "cron",
                    "prod",
                    "completed",
                    0,
                    now,
                    now,
                    5000,
                    None,
                    now,
                ),
            ]
        )

        result = list_job_runs(mock_conn, status="completed")
        assert len(result) == 1
        assert result[0]["status"] == "completed"

    def test_start_job_run_returns_none_on_failure(self):
        mock_conn, mock_cur = _mock_conn(fetchone=None)

        job = {"job_code": "JOB-FAIL"}
        result = start_job_run(mock_conn, job)
        assert result is None


def test_summary_uses_one_query_for_job_counts():
    conn, cur = _mock_conn(fetchone=(3, 1, 2))
    assert get_agent_summary(conn) == {
        "running_jobs": 3,
        "stale_jobs": 1,
        "failed_jobs_24h": 2,
    }
    cur.execute.assert_called_once()
