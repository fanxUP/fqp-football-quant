from unittest.mock import patch

from scripts import official_crawler_stub


def test_worker_cycle_uses_tracked_odds_job_and_publishes_heartbeat(monkeypatch):
    monkeypatch.setenv("OFFICIAL_SOURCE_ENABLED", "true")
    monkeypatch.setenv("FQP_ODDS_DISPATCH_OWNER", "worker")
    expected = {"status": "ok", "matches_due": 0, "snapshots_inserted": 0}

    with (
        patch("scripts.official_crawler_stub.write_worker_heartbeat") as heartbeat,
        patch("scripts.jobs.run_official_odds_snapshot.run", return_value=expected) as run,
    ):
        result = official_crawler_stub.run_once()

    assert result == expected
    run.assert_called_once_with()
    assert heartbeat.call_count == 2


def test_disabled_worker_still_publishes_liveness_without_dispatch(monkeypatch):
    monkeypatch.setenv("OFFICIAL_SOURCE_ENABLED", "false")
    monkeypatch.setenv("FQP_ODDS_DISPATCH_OWNER", "worker")

    with (
        patch("scripts.official_crawler_stub.write_worker_heartbeat") as heartbeat,
        patch("scripts.jobs.run_official_odds_snapshot.run") as run,
    ):
        result = official_crawler_stub.run_once()

    assert result == {"status": "skipped", "reason": "official_source_disabled"}
    heartbeat.assert_called_once_with()
    run.assert_not_called()


def test_worker_stays_idle_when_scheduler_owns_dispatch(monkeypatch):
    monkeypatch.setenv("OFFICIAL_SOURCE_ENABLED", "true")
    monkeypatch.setenv("FQP_ODDS_DISPATCH_OWNER", "scheduler")

    with (
        patch("scripts.official_crawler_stub.write_worker_heartbeat") as heartbeat,
        patch("scripts.jobs.run_official_odds_snapshot.run") as run,
    ):
        result = official_crawler_stub.run_once()

    assert result == {"status": "skipped", "reason": "scheduler_owns_odds_dispatch"}
    heartbeat.assert_called_once_with()
    run.assert_not_called()


def test_restart_checks_now_then_aligns_without_replaying_missed_minutes():
    from threading import Event

    stop = Event()
    delays = []

    def wait(seconds):
        delays.append(seconds)
        if len(delays) == 2:
            stop.set()

    with (
        patch.object(stop, "wait", side_effect=wait),
        patch.object(official_crawler_stub, "run_once", side_effect=[RuntimeError(), {}]) as run,
        patch.object(official_crawler_stub.time, "time", side_effect=[125.25, 300]),
    ):
        official_crawler_stub.serve(stop)
    assert run.call_count == 2
    assert delays == [54.75, 60]


def test_shutdown_during_capture_finishes_current_round_only():
    import signal

    handlers = {}
    completed = []

    def capture():
        handlers[signal.SIGTERM](signal.SIGTERM, None)
        completed.append(True)

    with (
        patch.object(official_crawler_stub.signal, "signal", side_effect=handlers.__setitem__),
        patch.object(official_crawler_stub, "run_once", side_effect=capture),
    ):
        official_crawler_stub.main()
    assert completed == [True]
