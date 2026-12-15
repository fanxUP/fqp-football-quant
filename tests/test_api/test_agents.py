from unittest.mock import MagicMock, patch


def test_agent_summary_endpoint_returns_counts(client):
    status = {"running": False, "heartbeat_at": None, "pid": None, "pid_alive": False}
    summary = {
        "running_jobs": 1,
        "stale_jobs": 0,
        "failed_jobs_24h": 0,
    }
    mock_conn = MagicMock()
    with (
        patch("apps.backend.src.routers.agents.get_db", return_value=mock_conn),
        patch("apps.backend.src.routers.agents.get_scheduler_status", return_value=status),
        patch("apps.backend.src.routers.agents._get_summary", return_value=summary),
    ):
        resp = client.get("/api/agent-summary")
    assert resp.status_code == 200
    assert resp.json() == {"summary": summary, "scheduler": status}


def test_stale_jobs_endpoint_returns_diagnostics(client):
    jobs = [{"id": 4, "job_code": "weather_collection", "running_minutes": 42.5}]
    mock_conn = MagicMock()
    with (
        patch("apps.backend.src.routers.agents.get_db", return_value=mock_conn),
        patch("apps.backend.src.routers.agents._list_stale_jobs", return_value=jobs),
    ):
        resp = client.get("/api/agent-stale-jobs?threshold_minutes=30")
    assert resp.status_code == 200
    assert resp.json() == {"jobs": jobs, "total": 1, "threshold_minutes": 30}
