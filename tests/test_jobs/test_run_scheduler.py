import re
from datetime import datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from apps.backend.src.services.pipeline_status import JOB_DEFINITIONS
from scripts.jobs import run_model_prediction, run_scheduler
from scripts.jobs.run_scheduler import (
    MODEL_PREDICTION_CRON,
    MONTHLY_REPORT_CHECK_CRON,
    OFFICIAL_SCHEDULE_CRON,
    PREDICTION_STATISTICS_REFRESH_CRON,
    SEASON_RECONCILIATION_RETRY_TIME,
    WEEKLY_REPORT_CHECK_CRON,
    _audited_job,
    _business_now,
    _odds_dispatch_owner,
    _scheduler_timezone_name,
    _should_retry_season_reconciliation,
    _should_run_recommendation_catchup,
)


def test_history_count_is_monitored_and_scheduled_outside_requests():
    source = Path("scripts/jobs/run_scheduler.py").read_text()
    job_source = source[
        source.index("# Count history off the request path") : source.index(
            "# ----- Stage 2: official data jobs"
        )
    ]
    assert 'id="refresh_prediction_count"' in job_source
    assert PREDICTION_STATISTICS_REFRESH_CRON == {"minute": "18,48"}
    assert '"cron"' in job_source
    assert "**PREDICTION_STATISTICS_REFRESH_CRON" in job_source
    assert "next_run_time=" not in job_source
    assert "max_instances=1" in job_source
    assert "coalesce=True" in job_source
    assert "_audited_job" not in job_source  # producer owns structured audit output
    assert JOB_DEFINITIONS["refresh_prediction_count"].max_age == timedelta(minutes=45)
    assert JOB_DEFINITIONS["refresh_prediction_count"].schedule == ("每30分钟（:18/:48）")


def test_prediction_statistics_trigger_uses_the_configured_minutes() -> None:
    timezone = ZoneInfo("Asia/Shanghai")
    trigger = CronTrigger(**PREDICTION_STATISTICS_REFRESH_CRON, timezone=timezone)
    now = datetime.fromisoformat("2026-11-06T03:17:00+08:00")

    first = trigger.get_next_fire_time(None, now)
    second = trigger.get_next_fire_time(first, first)

    assert first == datetime.fromisoformat("2026-11-06T03:18:00+08:00")
    assert second == datetime.fromisoformat("2026-11-06T03:48:00+08:00")


def test_self_tracked_job_is_not_wrapped_again():
    def job():
        return "tracked"

    wrapped = _audited_job("run_model_prediction", "模型预测", "model_agent", job)
    assert wrapped is job


def test_training_owner_is_not_double_recorded():
    code = "train_feature_explanation"

    def job():
        return {"status": "skipped"}

    assert _audited_job(code, code, "model_agent", job) is job


def test_missing_audit_owner_prevents_untracked_business_execution():
    business = MagicMock()
    with (
        patch("apps.backend.src.db.get_db"),
        patch("scripts.agent_storage.start_job_run", return_value=None),
    ):
        _audited_job("fixture", "固定样本", "qa_agent", business)()
    business.assert_not_called()


def test_legacy_job_still_gets_scheduler_wrapper():
    def job():
        return "legacy"

    wrapped = _audited_job("legacy_job", "旧任务", "qa_agent", job)
    assert wrapped is not job


def test_scheduler_uses_completed_status_for_successful_legacy_jobs():
    # The wrapper's completion status is part of the shared ai_job_runs contract;
    # inspect the source to keep this test free of a real database side effect.
    from pathlib import Path

    source = Path("scripts/jobs/run_scheduler.py").read_text()
    assert 'finish_job_run(conn, run_id, "success"' not in source


@pytest.mark.parametrize(
    "result,expected",
    [
        ({"status": "ok"}, "completed"),
        ({"status": "completed"}, "completed"),
        ({"status": "error", "error": "missing key"}, "failed"),
        ({"status": "failed"}, "failed"),
        ({"status": "partial"}, "failed"),
        ({"status": "store_failed"}, "failed"),
        ({"status": "typo"}, "failed"),
        ({"status": "skipped", "reason": "insufficient_data"}, "skipped"),
        ({"status": "no_data"}, "skipped"),
        ({"status": "dry_run"}, "skipped"),
        (None, "completed"),
        ({}, "completed"),
        (False, "failed"),
    ],
)
def test_generic_scheduler_records_actual_outcome(result, expected):
    conn = MagicMock()
    wrapped = _audited_job("fixture", "固定样本", "qa_agent", lambda: result)
    with (
        patch("apps.backend.src.db.get_db") as database,
        patch("scripts.agent_storage.start_job_run", return_value=81),
        patch("scripts.agent_storage.finish_job_run") as finish,
    ):
        database.return_value.__enter__.return_value = conn
        wrapped()
    assert finish.call_count == 1
    assert finish.call_args.args == (conn, 81, expected)
    if expected == "failed":
        assert finish.call_args.kwargs.get("error")


def test_generic_scheduler_records_exception_once():
    wrapped = _audited_job(
        "fixture", "固定样本", "qa_agent", MagicMock(side_effect=RuntimeError("boom"))
    )
    with (
        patch("apps.backend.src.db.get_db"),
        patch("scripts.agent_storage.start_job_run", return_value=81),
        patch("scripts.agent_storage.finish_job_run") as finish,
    ):
        wrapped()
    assert finish.call_count == 1
    assert finish.call_args.args[2] == "failed"
    assert finish.call_args.kwargs["error"] == "boom"


def test_scheduler_start_does_not_change_other_running_jobs():
    conn = MagicMock()
    wrapped = _audited_job("settle_tickets", "票单结算", "settlement_agent", lambda: {})

    with (
        patch("apps.backend.src.db.get_db") as get_db,
        patch("scripts.agent_storage.start_job_run", return_value=21),
        patch("scripts.agent_storage.finish_job_run") as finish,
    ):
        get_db.return_value.__enter__.return_value = conn
        wrapped()

    conn.cursor.assert_not_called()
    finish.assert_called_once_with(conn, 21, "completed", output_refs={"result": "{}"})


def test_scheduler_has_no_numberless_match_refresh_path():
    from pathlib import Path

    source = Path("scripts/jobs/run_scheduler.py").read_text()
    assert "refresh_supplemental_seasons" not in source
    assert "SUPPLEMENTAL_SEASON_ENABLED" not in source


def test_scheduler_does_not_refresh_numberless_official_season_archive():
    from pathlib import Path

    source = Path("scripts/jobs/run_scheduler.py").read_text()
    assert 'id="refresh_official_seasons"' not in source


def test_scheduler_reconciles_numbered_event_seasons_before_schedule_refresh():
    from pathlib import Path

    source = Path("scripts/jobs/run_scheduler.py").read_text()
    assert 'id="reconcile_event_seasons"' in source
    assert source.index('id="reconcile_event_seasons"') < source.index(
        'id="crawl_official_schedule"'
    )


def test_season_reconciliation_retry_is_limited_to_one_delayed_daily_run():
    source = Path("scripts/jobs/run_scheduler.py").read_text()

    assert SEASON_RECONCILIATION_RETRY_TIME == clock_time(hour=1, minute=5)
    assert 'id="reconcile_event_seasons_retry"' in source


def test_season_reconciliation_retry_requires_a_failed_primary_run_today():
    now = datetime.fromisoformat("2026-08-02T01:05:00+08:00")

    assert (
        _should_retry_season_reconciliation(
            now, "failed", datetime.fromisoformat("2026-08-02T00:05:20+08:00")
        )
        is True
    )
    assert (
        _should_retry_season_reconciliation(
            now, "completed", datetime.fromisoformat("2026-08-02T00:05:20+08:00")
        )
        is False
    )
    assert (
        _should_retry_season_reconciliation(
            now, "failed", datetime.fromisoformat("2026-08-01T00:05:20+08:00")
        )
        is False
    )


def test_scheduler_refreshes_official_schedule_metadata_before_2030_and_every_10_minutes():
    from pathlib import Path

    source = Path("scripts/jobs/run_scheduler.py").read_text()
    assert OFFICIAL_SCHEDULE_CRON == {"minute": "8,18,28,38,48,58"}
    assert "**OFFICIAL_SCHEDULE_CRON" in source


def test_scheduler_collects_lineups_in_the_pre_match_window_every_30_minutes():
    source = Path("scripts/jobs/run_scheduler.py").read_text()

    assert 'id="collect_lineup_data"' in source
    assert 'minute="12,42"' in source
    assert 'hour="10,14"' not in source


def test_pipeline_schedule_labels_match_enrichment_cron():
    assert JOB_DEFINITIONS["injury_collection"].schedule == "每日 00:07"
    assert JOB_DEFINITIONS["lineup_collection"].schedule == "每30分钟（:12/:42）"


def test_scheduler_refreshes_features_after_lineup_collection_before_prediction():
    source = Path("scripts/jobs/run_scheduler.py").read_text()

    assert source.count('id="build_feature_snapshots"') == 1
    assert 'minute="14,44"' in source


def test_scheduler_dispatches_only_due_predictions_each_minute():
    source = Path("scripts/jobs/run_scheduler.py").read_text()

    assert MODEL_PREDICTION_CRON == {"minute": "*"}
    assert "**MODEL_PREDICTION_CRON" in source
    assert "_run_scheduled_prediction," in source


@pytest.mark.parametrize(
    ("prediction_result", "refresh_expected"),
    [
        ({"status": "ok", "predictions": 12}, True),
        ({"status": "ok", "predictions": 0, "output_groups_completed": 1}, True),
        ({"status": "ok", "predictions": 0, "due": 0}, False),
        ({"status": "error", "predictions": 0}, False),
        ({"status": "skipped", "reason": "prediction_execution_in_progress"}, False),
    ],
)
def test_scheduler_refreshes_recommendations_after_committed_predictions(
    monkeypatch, prediction_result, refresh_expected
):
    predict = MagicMock(return_value=prediction_result)
    refresh = MagicMock()
    monkeypatch.setattr(run_model_prediction, "run_due", predict)
    monkeypatch.setattr(run_scheduler, "_run_recommendation_catchup", refresh)

    assert run_scheduler._run_scheduled_prediction() == prediction_result
    predict.assert_called_once_with()
    assert refresh.call_count == int(refresh_expected)


def test_scheduler_retries_periodic_reports_after_daily_reports_can_complete():
    source = Path("scripts/jobs/run_scheduler.py").read_text()

    assert WEEKLY_REPORT_CHECK_CRON == {
        "day_of_week": "mon-tue",
        "hour": "12,14,16,18,20,22",
        "minute": "0",
    }
    assert MONTHLY_REPORT_CHECK_CRON == {
        "day": "2-5",
        "hour": "12,14,16,18,20,22",
        "minute": "0",
    }
    assert "**WEEKLY_REPORT_CHECK_CRON" in source
    assert "**MONTHLY_REPORT_CHECK_CRON" in source


def test_scheduler_keeps_elo_without_paused_glicko2_job_or_alert():
    source = Path("scripts/jobs/run_scheduler.py").read_text()
    assert 'id="update_elo_ratings"' in source
    assert "update_glicko2_ratings" not in source
    assert "update_glicko2_ratings" not in JOB_DEFINITIONS


def test_scheduler_omits_offline_shadow_training() -> None:
    source = Path("scripts/jobs/run_scheduler.py").read_text()
    retired_jobs = {
        "train_negative_binomial_shadow",
        "train_adaboost_shadow",
        "train_extra_trees_shadow",
        "train_hist_gradient_boosting_shadow",
        "train_knn_shadow",
        "train_lda_shadow",
        "train_logistic_shadow",
        "train_mlp_shadow",
        "train_naive_bayes_shadow",
        "train_random_forest_shadow",
        "train_svm_shadow",
        "train_xgboost_shadow",
    }

    assert retired_jobs.isdisjoint(JOB_DEFINITIONS)
    assert all(f'id="{job}"' not in source for job in retired_jobs)


def test_settlement_and_daily_review_are_independent_of_retired_upset_jobs():
    source = Path("scripts/jobs/run_scheduler.py").read_text()
    assert "upset" not in source
    assert not any("upset" in job for job in JOB_DEFINITIONS)
    assert source.index('id="settle_tickets"') < source.index('id="generate_daily_review"')


def test_scheduler_dispatches_odds_by_default_for_host_runtime(monkeypatch):
    monkeypatch.delenv("FQP_ODDS_DISPATCH_OWNER", raising=False)

    assert _odds_dispatch_owner() == "scheduler"


def test_scheduler_can_delegate_odds_dispatch_to_worker(monkeypatch):
    monkeypatch.setenv("FQP_ODDS_DISPATCH_OWNER", "worker")

    assert _odds_dispatch_owner() == "worker"


def test_scheduler_guards_odds_dispatch_with_single_owner_setting():
    source = Path("scripts/jobs/run_scheduler.py").read_text()

    assert 'if _odds_dispatch_owner() == "scheduler"' in source
    assert 'id="crawl_official_odds"' in source


def test_high_frequency_odds_dispatch_has_one_worker_owner():
    scheduler_source = Path("scripts/jobs/run_scheduler.py").read_text()
    worker_source = Path("scripts/official_crawler_stub.py").read_text()

    assert 'if _odds_dispatch_owner() == "scheduler"' in scheduler_source
    assert "POLL_INTERVAL_SECONDS = 60" in worker_source
    assert "scripts.jobs.run_official_odds_snapshot" in worker_source


def test_every_monitored_job_has_a_runtime_owner():
    scheduler_source = Path("scripts/jobs/run_scheduler.py").read_text()
    scheduler_ids = set(re.findall(r'id="([^"]+)"', scheduler_source))

    for canonical, definition in JOB_DEFINITIONS.items():
        assert scheduler_ids.intersection((canonical, *definition.aliases)), canonical


def test_every_business_scheduler_job_is_visible_in_monitoring():
    scheduler_source = Path("scripts/jobs/run_scheduler.py").read_text()
    scheduler_ids = set(re.findall(r'id="([^"]+)"', scheduler_source))
    monitored_ids = {
        code
        for canonical, definition in JOB_DEFINITIONS.items()
        for code in (canonical, *definition.aliases)
    }
    infrastructure_only = {
        "test_heartbeat",
        "startup_recovery",
        "reconcile_event_seasons_retry",
        "monitor_sporttery_collection",
    }

    assert scheduler_ids - monitored_ids - infrastructure_only == set()


def test_sporttery_monitor_logs_one_warning_per_active_incident(monkeypatch, caplog):
    monkeypatch.setattr(
        run_scheduler,
        "_business_now",
        lambda: datetime(2026, 12, 10, 20, tzinfo=ZoneInfo("Asia/Shanghai")),
    )
    monkeypatch.setattr("apps.backend.src.db.get_db", MagicMock())
    issue = {"code": "schedule", "message": "采集持续异常", "alert": True}
    get_issues = MagicMock(side_effect=[[issue], [issue], [], [issue]])
    monkeypatch.setattr(
        "scripts.sporttery_collection_health.get_sporttery_collection_issues", get_issues
    )

    check = run_scheduler._sporttery_collection_monitor()
    for _ in range(4):
        check()
    assert sum("体彩采集告警" in record.message for record in caplog.records) == 2


def test_scheduler_defaults_to_shanghai_timezone(monkeypatch):
    monkeypatch.delenv("FQP_TIMEZONE", raising=False)

    assert _scheduler_timezone_name() == "Asia/Shanghai"


def test_scheduler_timezone_can_be_overridden(monkeypatch):
    monkeypatch.setenv("FQP_TIMEZONE", "Asia/Hong_Kong")

    assert _scheduler_timezone_name() == "Asia/Hong_Kong"


def test_scheduler_business_time_is_timezone_aware(monkeypatch):
    monkeypatch.setenv("FQP_TIMEZONE", "Asia/Shanghai")

    now = _business_now()

    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(hours=8)


def test_scheduler_catches_up_missing_daily_recommendation_after_cutoff():
    now = datetime.fromisoformat("2026-07-14T17:00:00+08:00")

    assert _should_run_recommendation_catchup(now, decision_status=None) is True
    assert _should_run_recommendation_catchup(now, decision_status="failed") is True


def test_scheduler_does_not_duplicate_terminal_daily_decision():
    now = datetime.fromisoformat("2026-07-14T17:00:00+08:00")
    closed_at = now.replace(hour=22)

    assert _should_run_recommendation_catchup(now, decision_status="purchased") is False
    assert _should_run_recommendation_catchup(closed_at, decision_status="abstained") is False
    assert _should_run_recommendation_catchup(now, decision_status="abstained") is True


def test_scheduler_waits_for_daily_recommendation_cutoff():
    now = datetime.fromisoformat("2026-07-14T10:59:59+08:00")

    assert _should_run_recommendation_catchup(now, decision_status=None) is False


def test_scheduler_replays_every_critical_startup_job_until_it_succeeds():
    source = Path("scripts/jobs/run_scheduler.py").read_text()
    assert 'id="startup_recovery"' in source
    assert 'id="seed_agent_registry"' not in source
    assert 'id="run_recommendation_candidate_startup_catchup"' not in source


def test_scheduler_refreshes_health_heartbeat_every_minute(monkeypatch):
    heartbeat = registered_scheduler(monkeypatch).get_job("test_heartbeat")
    assert heartbeat.trigger.interval == timedelta(minutes=1)
    assert heartbeat.executor == "monitor"


def test_pending_recovery_reuses_session_and_owns_features():
    recover, refresh = run_scheduler._startup_handlers()
    with (
        patch(
            "scripts.jobs.startup_recovery_coordinator.run_startup_recovery_plan",
            return_value={"status": "planned", "mode": "execute", "session_id": 41},
        ) as plan,
        patch(
            "scripts.jobs.startup_recovery_executor.execute_recovery_session",
            side_effect=[{"status": "recovering"}, {"status": "completed"}],
        ) as execute,
    ):
        assert recover()["status"] == "recovering"
        assert refresh()["status"] == "skipped"
        assert recover()["status"] == "completed"
        plan.assert_called_once()
        assert [call.args for call in execute.call_args_list] == [(41,), (41,)]


def test_plan_only_retains_normal_feature_startup():
    recover, refresh = run_scheduler._startup_handlers()
    with (
        patch(
            "scripts.jobs.startup_recovery_coordinator.run_startup_recovery_plan",
            return_value={"status": "planned", "mode": "plan"},
        ),
        patch("scripts.jobs.run_feature_snapshot_build.run") as build,
    ):
        recover()
        refresh()
        build.assert_called_once()


def test_refresh_precedes_recommendation(monkeypatch):
    from scripts.jobs import run_recommendation_candidate as candidate

    assert run_scheduler.RECOMMENDATION_DECISION_CRON["hour"] == "11-23"
    order = []
    monkeypatch.setattr(
        run_scheduler, "_business_now", lambda: datetime.fromisoformat("2026-12-31T11:00:00+08:00")
    )
    monkeypatch.setattr(run_scheduler, "_daily_decision_status", lambda day: None)
    monkeypatch.setattr(run_scheduler, "_refresh_fixture_sales", lambda: order.append("publish"))
    monkeypatch.setattr(candidate, "run", lambda: order.append("screen"))
    run_scheduler._run_recommendation_catchup()
    assert order == ["publish", "screen"]
    assert "fixture_independent" in run_scheduler._recommendation_models()


def test_early_kickoff_reads_candidates_without_issuing(monkeypatch):
    from scripts.jobs import run_recommendation_candidate as candidate

    monkeypatch.setattr(run_scheduler, "_refresh_fixture_sales", lambda: {"total": 1})
    monkeypatch.setattr(
        run_scheduler, "_business_now", lambda: datetime.fromisoformat("2026-12-31T11:02:00+08:00")
    )

    def read(db, *, sales_window, read_receipt):
        assert sales_window.is_open
        read_receipt.update(independent_match_ids=[4311])
        return candidate.CandidatePool("ready", "", [{"match_id": 4311}])

    monkeypatch.setattr(candidate, "load_recommendation_candidates", read)
    with patch("apps.backend.src.db.get_db"), patch.object(candidate, "run") as issue:
        result = run_scheduler._publish_and_check_candidates()
        issue.assert_not_called()
    assert result["prediction_read"]["independent_match_ids"] == result["candidate_ids"] == [4311]


def registered_scheduler(monkeypatch, profile="", owner="worker"):
    from scripts.local import scheduler_heartbeat

    monkeypatch.setenv("FQP_SANDBOX", profile)
    monkeypatch.setenv("FQP_ODDS_DISPATCH_OWNER", owner)
    monkeypatch.setenv("OFFICIAL_SOURCE_ENABLED", "true")
    for name in ("write_scheduler_pid", "write_heartbeat", "clear_scheduler_pid"):
        monkeypatch.setattr(scheduler_heartbeat, name, MagicMock())
    with patch.object(BackgroundScheduler, "start", autospec=True, side_effect=SystemExit) as start:
        with pytest.raises(SystemExit):
            run_scheduler.main()
    return start.call_args.args[0]


@pytest.mark.parametrize("profile", ["dev", "test"])
def test_sandbox_never_dispatches_business_jobs(monkeypatch, profile):
    scheduler = registered_scheduler(monkeypatch, profile)
    assert [job.id for job in scheduler.get_jobs()] == ["test_heartbeat"]


@pytest.mark.parametrize("owner", ["worker", "scheduler"])
def test_development_schedule(monkeypatch, owner):
    from scripts.jobs.manual import TASKS

    scheduler = registered_scheduler(monkeypatch, owner=owner)
    jobs = {job.id: job for job in scheduler.get_jobs()}
    assert not TASKS.keys() & jobs.keys()
    assert {
        "run_backtest",
        "mle_train_models",
        "train_probability_calibration",
        "train_feature_explanation",
        "compute_evaluation_metrics",
        "snapshot_runtime",
        "validate_evidence_chain",
        "audit_data_contamination",
    } == set(TASKS)
    assert ("crawl_official_odds" in jobs) == (owner == "scheduler")
    if owner == "scheduler":
        assert jobs["crawl_official_odds"].trigger.interval == timedelta(minutes=1)
    assert jobs["monitor_sporttery_collection"].executor == "monitor"
    assert (
        jobs["run_model_prediction"].executor == jobs["collect_lineup_data"].executor == "prematch"
    )
    assert {
        "settle_finished_matches",
        "settle_tickets",
        "generate_daily_review",
        "crawl_official_schedule",
        "startup_recovery",
    } <= jobs.keys()
    assert (
        jobs["refresh_prediction_count"].executor
        == jobs["refresh_model_performance_history"].executor
        == "maintenance"
    )
    assert not hasattr(jobs["refresh_model_performance_history"], "next_run_time")


def test_maintenance_is_serial_without_blocking_prematch(monkeypatch):
    from threading import Event

    scheduler = registered_scheduler(monkeypatch)
    scheduler.remove_all_jobs()
    release, first, second, prediction = Event(), Event(), Event(), Event()
    scheduler.start()
    try:
        scheduler.add_job(lambda: (first.set(), release.wait(5)), executor="maintenance")
        assert first.wait(2)
        scheduler.add_job(second.set, executor="maintenance")
        scheduler.add_job(prediction.set, executor="prematch")
        assert prediction.wait(2)
        assert not second.is_set()
        release.set()
        assert second.wait(2)
    finally:
        release.set()
        scheduler.shutdown()


def test_manual_tasks_are_exclusive(monkeypatch, tmp_path):
    from scripts.jobs import manual

    monkeypatch.setattr("scripts.incremental.__file__", str(tmp_path / "scripts/incremental.py"))
    monkeypatch.setenv("FQP_SANDBOX", "test")
    monkeypatch.setattr("sys.argv", ["manual", "train_feature_explanation"])
    monkeypatch.setattr(manual.os, "nice", MagicMock())
    for key in (
        "OPENBLAS_NUM_THREADS",
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
    ):
        monkeypatch.setenv(key, "2")

    def simulate():
        with pytest.raises(SystemExit, match="本次未启动"):
            manual.main()
        return {"status": "ok"}

    module = MagicMock()
    module.run.side_effect = simulate
    monkeypatch.setattr(manual, "import_module", MagicMock(return_value=module))
    manual.main()
    assert module.run.call_count == 1


def test_history_yields_without_opening_db(monkeypatch, tmp_path):
    from scripts import incremental
    from scripts.jobs import refresh_model_performance_history as history

    monkeypatch.setenv("FQP_SANDBOX", "test")
    monkeypatch.setattr(incremental, "__file__", str(tmp_path / "scripts/incremental.py"))
    home = tmp_path / ".runtime/sandbox/test"
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    connect = MagicMock()
    monkeypatch.setattr(history, "get_db", connect)
    with incremental.claim("fixture_daily"):
        assert history.run()["status"] == "skipped"
    with incremental.maintenance_slot() as available:
        assert available
        assert history.run()["status"] == "skipped"
        with incremental.claim("fixture_cycle") as forecast:
            assert forecast is not None
    connect.assert_not_called()


@pytest.mark.parametrize(
    "code,kind",
    [
        ("train_feature_explanation", "manual"),
        ("train_probability_calibration", "manual"),
        ("evidence_chain_validation", "manual"),
        ("data_contamination_audit", "manual"),
        ("official_odds_snapshot", "scheduled"),
    ],
)
def test_audit_origin(code, kind):
    from scripts.agents import task_queue

    with patch.object(task_queue, "get_db"), patch.object(task_queue, "start_job_run") as start:
        task_queue.start_tracked_job(code, "qa_agent", {})
    assert start.call_args.args[1]["schedule_type"] == kind


def test_manual_failure_is_recorded_once_and_propagated():
    with (
        patch("apps.backend.src.db.get_db"),
        patch("scripts.agent_storage.start_job_run", return_value=3) as start,
        patch("scripts.agent_storage.finish_job_run") as finish,
        pytest.raises(RuntimeError, match="failed fit"),
    ):
        _audited_job(
            "mle_train_models",
            "MLE",
            "model_agent",
            lambda: {"status": "error", "error": "failed fit"},
            schedule_type="manual",
        )()
    assert start.call_args.args[1]["schedule_type"] == "manual"
    finish.assert_called_once()
    assert finish.call_args.args[2] == "failed"
