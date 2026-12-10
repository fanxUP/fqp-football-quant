"""Local scheduler entrypoint.

Runs long-lived scheduled jobs on the local host.
Codex is used to develop, repair, test, and review this scheduler and its job modules.

Stage 7: all jobs are wrapped with agent audit logging (ai_job_runs table).
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock_time
from typing import Any
from zoneinfo import ZoneInfo

from scripts.daily_decision_storage import RECOMMENDATION_START_HOUR
from scripts.sporttery_sales import get_sporttery_sales_window
from scripts.weather_schedule import weather_collection_cron

# Sporttery may add matches or change sale/pool permissions after midnight.
# Check for newly listed matches before and throughout the 20:30 window.
OFFICIAL_SCHEDULE_CRON = {"minute": "8,18,28,38,48,58"}
TRADITIONAL_SCHEDULE_CRON = {"minute": "5,15,25,35,45,55"}
MODEL_PREDICTION_CRON = {"minute": "*"}
# Recover missed handoffs and finalize after the published weekday/weekend window.
RECOMMENDATION_DECISION_CRON = {"hour": f"{RECOMMENDATION_START_HOUR}-23", "minute": "0,30"}
# Run the bounded statistics refresh after prediction windows and before the
# cold-review jobs, avoiding a same-minute start with cold evidence collection.
PREDICTION_STATISTICS_REFRESH_CRON = {"minute": "18,48"}
# Search aggregators at most once every two hours. The job is registered only
# when the explicit collection flag is enabled, so a newly deployed server
# never starts external news traffic by accident.
NEWS_COLLECTION_CRON = {"hour": "0-22/2", "minute": 20}
# Convert already stored articles into local structured events after collection.
# When the dedicated Agent is ready, at most ten model calls are allowed per run;
# deterministic extraction remains the failure-isolated fallback.
NEWS_EXTRACTION_CRON = {"minute": 25}
# Capture feature states just after the nearest extraction window. The inserts
# are immutable and idempotent, so missed schedules can be reconstructed later.
NEWS_SNAPSHOT_CRON = {"minute": "12,27,42,57"}
# Compare the latest frozen T-45 snapshot with the formal baseline once per hour.
NEWS_SHADOW_CRON = {"minute": 32}
# Daily reports are completion-driven.  The lightweight readiness check repeats
# every 30 minutes during the review window and writes only after the official
# result, the post-match evidence window, and related ticket settlement agree.
DAILY_REPORT_CHECK_CRON = {"hour": "6-23", "minute": "15,45"}
# Start weekly/monthly reports only after the daily completion window.  A small
# bounded retry window absorbs late official-result publication without polling
# continuously; completed runs stay immutable in report_generation_runs.
WEEKLY_REPORT_CHECK_CRON = {
    "day_of_week": "mon-tue",
    "hour": "12,14,16,18,20,22",
    "minute": "0",
}
MONTHLY_REPORT_CHECK_CRON = {
    "day": "2-5",
    "hour": "12,14,16,18,20,22",
    "minute": "0",
}
# The full-season calibration can make many official requests. If its primary
# run is interrupted by a transient upstream TLS/network failure, make only one
# delayed retry rather than polling or repeatedly re-running the whole catalog.
SEASON_RECONCILIATION_RETRY_TIME = clock_time(hour=1, minute=5)
STARTUP_RECOVERY_JOB_CODES = (
    "seed_agent_registry",
    "seed_api_football_registry",
    "seed_stadium_registry",
    "settle_tickets",
    "build_feature_snapshots",
    "run_recommendation_candidate",
)
logger = logging.getLogger(__name__)


def _scheduler_timezone_name() -> str:
    """Return the business timezone used by every cron trigger."""
    return os.getenv("FQP_TIMEZONE", "Asia/Shanghai")


def _business_now(timezone_name: str | None = None) -> datetime:
    """Return an aware wall-clock time for scheduler decisions."""
    return datetime.now(ZoneInfo(timezone_name or _scheduler_timezone_name()))


def _should_run_recommendation_catchup(
    now: datetime,
    decision_status: str | None,
) -> bool:
    """Retry open decisions and recover legacy early abstentions during sales."""
    return (
        now.hour >= RECOMMENDATION_START_HOUR
        and decision_status != "purchased"
        and (decision_status != "abstained" or get_sporttery_sales_window(now).is_open)
    )


def _daily_decision_status(decision_date: date) -> str | None:
    """Read the Agent's decision state for one business date."""
    from apps.backend.src.db import get_db

    with get_db() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT status FROM daily_budget_plans WHERE plan_date = %s",
            (decision_date,),
        )
        row = cur.fetchone()
    return str(row[0]) if row and row[0] else None


def _run_recommendation_catchup() -> dict[str, Any]:
    """Run one daily decision check after the starting time."""
    now = _business_now()
    if now.hour < RECOMMENDATION_START_HOUR:
        return {"status": "skipped", "reason": "before_cutoff"}
    decision_status = _daily_decision_status(now.date())
    if not _should_run_recommendation_catchup(now, decision_status):
        return {"status": "skipped", "reason": "decision_exists"}

    from scripts.jobs.run_recommendation_candidate import run

    result = run()
    print(f"[scheduler] recommendation decision: {result}")
    return result


def _run_scheduled_prediction() -> dict[str, Any]:
    from scripts.jobs.run_model_prediction import run_due

    result = run_due()
    has_new_forecast = (
        result.get("predictions", 0) > 0 or result.get("output_groups_completed", 0) > 0
    )
    if result.get("status") == "ok" and has_new_forecast:
        try:
            _run_recommendation_catchup()
        except Exception:
            logger.exception("Recommendation check after committed predictions failed")
    return result


def _official_source_enabled() -> bool:
    return os.getenv("OFFICIAL_SOURCE_ENABLED", "true").lower() == "true"


def _sporttery_collection_monitor() -> Callable[[], None]:
    """Log each active collection alert once per incident in the scheduler."""
    from apps.backend.src.db import get_db
    from scripts.sporttery_collection_health import get_sporttery_collection_issues

    active: set[str] = set()

    def check() -> None:
        window = get_sporttery_sales_window(_business_now())
        if not window.is_open:
            active.clear()
            return
        with get_db() as conn:
            issues = get_sporttery_collection_issues(conn, window)
        alerts = {issue["code"]: issue["message"] for issue in issues if issue["alert"]}
        for code in alerts.keys() - active:
            logger.warning("体彩采集告警 %s：%s", code, alerts[code])
        active.clear()
        active.update(alerts)

    return check


def _startup_health_snapshot_enabled() -> bool:
    """Write one current health snapshot after a host boot by default."""
    return os.getenv("FQP_STARTUP_HEALTH_SNAPSHOT", "true").lower() == "true"


def _run_startup_health_snapshot() -> dict[str, Any]:
    """Refresh today's operational snapshot before normal cron windows."""
    from scripts.jobs.collect_health_metrics import run

    result = run(dry_run=False)
    print(f"[scheduler] startup health snapshot: {result}")
    return result


def _run_durable_recovery_startup() -> dict[str, Any]:
    """Plan every boot and execute only when the explicit mode is enabled."""
    from scripts.jobs.startup_recovery_coordinator import run_startup_recovery_plan

    plan = run_startup_recovery_plan()
    if plan.get("status") != "planned" or plan.get("mode") != "execute":
        return plan
    from scripts.jobs.startup_recovery_executor import execute_recovery_session

    result = execute_recovery_session(int(plan["session_id"]))
    print(f"[scheduler] durable recovery execution: {result}")
    return result


def _odds_dispatch_owner() -> str:
    """Keep the Worker as the single high-frequency odds dispatcher."""
    return os.getenv("FQP_ODDS_DISPATCH_OWNER", "scheduler").lower()


def _should_retry_season_reconciliation(
    now: datetime, status: str | None, finished_at: datetime | None
) -> bool:
    """Allow one same-day retry only after the primary calibration failed."""
    if str(status or "").lower() not in {"failed", "error"} or finished_at is None:
        return False
    if finished_at.tzinfo is None:
        finished_at = finished_at.replace(tzinfo=UTC)
    else:
        finished_at = finished_at.astimezone(UTC)
    return finished_at.astimezone(now.tzinfo).date() == now.date()


def _last_season_reconciliation_run() -> tuple[str | None, datetime | None]:
    """Read the primary run outcome without creating a retry audit row."""
    from apps.backend.src.db import get_db

    with get_db() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT status, finished_at
            FROM ai_job_runs
            WHERE job_code = %s
            ORDER BY id DESC
            LIMIT 1
            """,
            ("reconcile_event_seasons",),
        )
        row = cur.fetchone()
    return (str(row[0]), row[1]) if row else (None, None)


def _run_season_reconciliation_retry() -> None:
    """Run the single delayed retry only when today's primary run failed."""
    now = _business_now()
    status, finished_at = _last_season_reconciliation_run()
    if not _should_retry_season_reconciliation(now, status, finished_at):
        print("[scheduler] season reconciliation retry skipped: primary run is not failed today")
        return
    _audited_job(
        "reconcile_event_seasons",
        "赛事中心赛季校准（补跑）",
        "crawler_agent",
        lambda: __import__("scripts.jobs.reconcile_event_seasons", fromlist=["run"]).run(),
    )()


def _audited_job(
    job_code: str,
    job_name: str,
    owner_agent: str,
    fn: Callable[[], Any],
    schedule_type: str = "cron",
) -> Callable[[], None]:
    """Wrap a job function with agent audit logging (start/finish in ai_job_runs)."""

    # These entrypoints already call start_tracked_job/finish_tracked_job.
    # Wrapping them again here would create duplicate runs and stale outer
    # records with the wrong owner agent.
    self_tracked = {
        "build_feature_snapshots",
        "collect_injury_data",
        "collect_lineup_data",
        "collect_upset_provider_evidence",
        "collect_weather",
        "run_model_prediction",
        "train_probability_calibration",
        "train_feature_explanation",
        "run_recommendation_candidate",
        "generate_daily_review",
        "validate_evidence_chain",
        "audit_data_contamination",
        "run_backtest",
        "train_xgboost_shadow",
        "train_logistic_shadow",
        "train_random_forest_shadow",
        "train_naive_bayes_shadow",
        "train_svm_shadow",
        "train_negative_binomial_shadow",
        "train_extra_trees_shadow",
        "train_hist_gradient_boosting_shadow",
        "train_adaboost_shadow",
        "train_lda_shadow",
        "train_knn_shadow",
        "train_mlp_shadow",
    }
    if job_code in self_tracked:
        return fn

    def wrapper() -> None:
        run_id = None
        try:
            from apps.backend.src.db import get_db
            from scripts.agent_storage import (
                finish_job_run,
                start_job_run,
            )

            with get_db() as conn:
                run_id = start_job_run(
                    conn,
                    {
                        "job_code": job_code,
                        "job_name": job_name,
                        "owner_agent": owner_agent,
                        "schedule_type": schedule_type,
                        "environment": "prod",
                    },
                )
            if run_id is None:
                raise RuntimeError("scheduler audit owner ID was not returned")
            result = fn()
            if run_id:
                # A returned failure is a failure even when no exception escaped.
                # Legacy procedures returning None/count/dict-without-status retain
                # their historical success contract; explicit unknown states fail.
                status = result.get("status") if isinstance(result, dict) else None
                error = None
                if status in ("ok", "completed", "success"):
                    terminal = "completed"
                elif status in ("skipped", "no_data", "dry_run"):
                    terminal = "skipped"
                elif (
                    (isinstance(result, dict) and "status" in result)
                    or result is False
                    or (isinstance(result, dict) and result.get("error"))
                ):
                    terminal = "failed"
                    error = (
                        str(
                            result.get("error")
                            or result.get("message")
                            or f"任务未完整成功: {status}"
                        )
                        if isinstance(result, dict)
                        else "任务返回 False"
                    )
                else:
                    terminal = "completed"
                with get_db() as conn:
                    kwargs: dict[str, Any] = {"output_refs": {"result": str(result)[:500]}}
                    if error:
                        kwargs["error"] = error[:1000]
                    finish_job_run(conn, run_id, terminal, **kwargs)
        except Exception as e:
            if run_id:
                try:
                    from apps.backend.src.db import get_db
                    from scripts.agent_storage import finish_job_run

                    with get_db() as conn:
                        finish_job_run(conn, run_id, "failed", error=str(e)[:1000])
                except Exception:
                    pass
            print(f"[scheduler] {job_code} error: {e}")

    return wrapper


def _register_feature_explanation_job(scheduler: Any) -> None:
    # Local settled data only: this remains useful with external collection disabled.
    # Shared .runtime artifacts survive API restarts; GET never starts a trainer.
    scheduler.add_job(
        _audited_job(
            "train_feature_explanation",
            "特征解释模型训练",
            "model_agent",
            lambda: __import__("scripts.jobs.train_feature_explanation", fromlist=["run"]).run(),
        ),
        "cron",
        hour=23,
        minute=44,
        next_run_time=datetime.now(UTC) + timedelta(minutes=3),
        id="train_feature_explanation",
        max_instances=1,
        coalesce=True,
    )


def main() -> None:
    print("FQP local scheduler started.")
    from scripts.local.scheduler_heartbeat import clear_scheduler_pid, write_scheduler_pid

    scheduler_pid = write_scheduler_pid()

    try:
        from apscheduler.schedulers.background import BackgroundScheduler

        timezone_name = _scheduler_timezone_name()
        scheduler = BackgroundScheduler(timezone=timezone_name)
        print(f"FQP scheduler timezone: {timezone_name}")

        # ----- health heartbeat (always on) -----
        def test_heartbeat() -> None:
            from scripts.local.scheduler_heartbeat import write_heartbeat

            print(f"scheduler heartbeat: {write_heartbeat()}")

        scheduler.add_job(test_heartbeat, "interval", minutes=1, id="test_heartbeat")
        test_heartbeat()

        _register_feature_explanation_job(scheduler)

        # ----- Startup recovery: retry critical idempotent jobs until ready -----
        from scripts.jobs.startup_recovery import StartupRecovery

        startup_tasks: dict[str, Callable[[], Any]] = {
            "durable_recovery_plan": _run_durable_recovery_startup,
            "seed_agent_registry": lambda: __import__(
                "scripts.jobs.seed_agent_registry", fromlist=["run"]
            ).run(),
        }
        if _startup_health_snapshot_enabled():
            startup_tasks["collect_health_metrics_startup"] = _run_startup_health_snapshot
        if _official_source_enabled():
            startup_tasks.update(
                {
                    "seed_api_football_registry": lambda: __import__(
                        "scripts.jobs.seed_api_football_registry", fromlist=["run"]
                    ).run(),
                    "seed_stadium_registry": lambda: __import__(
                        "scripts.jobs.seed_stadium_registry", fromlist=["run"]
                    ).run(),
                    "settle_tickets": lambda: __import__(
                        "scripts.jobs.settle_tickets", fromlist=["run"]
                    ).run(),
                    "build_feature_snapshots": lambda: __import__(
                        "scripts.jobs.run_feature_snapshot_build", fromlist=["run"]
                    ).run(),
                    "run_recommendation_candidate": _run_recommendation_catchup,
                }
            )
        startup_recovery = StartupRecovery(startup_tasks)

        def run_startup_recovery() -> None:
            result = startup_recovery.run(_business_now(timezone_name))
            print(f"[scheduler] startup recovery: {result}")
            if not result["pending"]:
                scheduler.remove_job("startup_recovery")

        scheduler.add_job(
            run_startup_recovery,
            "interval",
            minutes=1,
            next_run_time=_business_now(timezone_name),
            id="startup_recovery",
        )

        # Backfill settled model picks once, then refresh recent result changes.
        scheduler.add_job(
            _audited_job(
                "refresh_model_performance_history",
                "模型表现历史汇总",
                "backend_agent",
                lambda: __import__(
                    "scripts.jobs.refresh_model_performance_history", fromlist=["run"]
                ).run(),
                schedule_type="interval",
            ),
            "interval",
            minutes=30,
            next_run_time=_business_now(timezone_name),
            id="refresh_model_performance_history",
        )

        # Count history off the request path after the prediction window and
        # before the :20/:50 cold-review chain. The producer owns its audit and
        # cross-process lock; the two starts are deliberately staggered.
        scheduler.add_job(
            lambda: __import__(
                "scripts.prediction_statistics", fromlist=["refresh_prediction_count"]
            ).refresh_prediction_count(),
            "cron",
            **PREDICTION_STATISTICS_REFRESH_CRON,
            max_instances=1,
            coalesce=True,
            id="refresh_prediction_count",
        )

        # ----- Stage 2: official data jobs -----
        if _official_source_enabled():
            # Daily: select one valid season per event before accepting new matches.
            scheduler.add_job(
                _audited_job(
                    "reconcile_event_seasons",
                    "赛事中心赛季校准",
                    "crawler_agent",
                    lambda: __import__(
                        "scripts.jobs.reconcile_event_seasons", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=0,
                minute=5,
                id="reconcile_event_seasons",
            )

            # One guarded retry an hour later handles temporary upstream TLS
            # failures without increasing normal-day traffic.
            scheduler.add_job(
                _run_season_reconciliation_retry,
                "cron",
                hour=SEASON_RECONCILIATION_RETRY_TIME.hour,
                minute=SEASON_RECONCILIATION_RETRY_TIME.minute,
                id="reconcile_event_seasons_retry",
            )

            # Refresh official matches, sale states, and pool permissions.
            scheduler.add_job(
                lambda: __import__("scripts.jobs.crawl_official_schedule", fromlist=["run"]).run(),
                "cron",
                **OFFICIAL_SCHEDULE_CRON,
                id="crawl_official_schedule",
                max_instances=1,
                coalesce=True,
            )

            if _odds_dispatch_owner() == "scheduler":
                scheduler.add_job(
                    lambda: __import__(
                        "scripts.jobs.run_official_odds_snapshot", fromlist=["run"]
                    ).run(),
                    "interval",
                    minutes=1,
                    id="crawl_official_odds",
                )

            scheduler.add_job(
                _sporttery_collection_monitor(),
                "interval",
                minutes=1,
                id="monitor_sporttery_collection",
                max_instances=1,
                coalesce=True,
            )

            # Current selections and official amendments are separate from draw data.
            scheduler.add_job(
                _audited_job(
                    "crawl_traditional_schedule",
                    "传统足彩当前赛程与变更",
                    "crawler_agent",
                    lambda: __import__(
                        "scripts.jobs.crawl_traditional_lottery", fromlist=["run_schedule"]
                    ).run_schedule(),
                ),
                "cron",
                **TRADITIONAL_SCHEDULE_CRON,
                id="crawl_traditional_schedule",
                max_instances=1,
                coalesce=True,
            )

            if os.getenv("FQP_TRADITIONAL_MARKET_REFERENCE_ENABLED", "false").lower() == "true":
                from scripts.traditional_market_reference import (
                    run_due as run_traditional_reference,
                )

                scheduler.add_job(
                    run_traditional_reference,
                    "cron",
                    **MODEL_PREDICTION_CRON,
                    id="traditional_market_reference",
                    max_instances=1,
                    coalesce=True,
                )

            # Hourly from 06:07 through 23:07: traditional draw data.
            scheduler.add_job(
                _audited_job(
                    "crawl_traditional_lottery",
                    "传统足彩采集",
                    "crawler_agent",
                    lambda: __import__(
                        "scripts.jobs.crawl_traditional_lottery", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                minute=7,
                hour="6-23",
                id="crawl_traditional_lottery",
            )

            # Every 30 min: settle finished matches
            scheduler.add_job(
                _audited_job(
                    "settle_finished_matches",
                    "赛果结算",
                    "crawler_agent",
                    lambda: __import__(
                        "scripts.jobs.settle_finished_matches", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                minute="*/30",
                id="settle_finished_matches",
            )

            # ----- Stage 3: feature jobs -----
            # Daily at 02:00: populate teams/leagues
            scheduler.add_job(
                _audited_job(
                    "populate_teams_leagues",
                    "球队联赛映射",
                    "backend_agent",
                    lambda: __import__(
                        "scripts.features.populate_teams_leagues", fromlist=["populate_all"]
                    ).populate_all(),
                ),
                "cron",
                hour=2,
                minute=0,
                id="populate_teams_leagues",
            )

            # Daily after team population: refresh provider aliases used by
            # match-level injury and lineup collection.
            scheduler.add_job(
                _audited_job(
                    "seed_api_football_registry",
                    "API-Football基础标识校准",
                    "feature_agent",
                    lambda: __import__(
                        "scripts.jobs.seed_api_football_registry", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=2,
                minute=3,
                id="seed_api_football_registry_daily",
            )

            # Daily after team population: map supported home teams to stadium coordinates.
            scheduler.add_job(
                _audited_job(
                    "seed_stadium_registry",
                    "球场基础数据校准",
                    "feature_agent",
                    lambda: __import__(
                        "scripts.jobs.seed_stadium_registry", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=2,
                minute=5,
                id="seed_stadium_registry_daily",
            )

            # Every 6 hours: build feature snapshots
            scheduler.add_job(
                _audited_job(
                    "build_feature_snapshots",
                    "特征快照构建",
                    "feature_agent",
                    lambda: __import__(
                        "scripts.jobs.run_feature_snapshot_build", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour="*/6",
                id="build_feature_snapshots",
            )

            # ----- Stage 3b: enrichment data collection jobs -----
            # Daily at 03:00: collect verified current-season official standings.
            scheduler.add_job(
                _audited_job(
                    "collect_standings",
                    "官方当季联赛积分榜采集",
                    "crawler_agent",
                    lambda: __import__("scripts.jobs.collect_standings", fromlist=["run"]).run(),
                ),
                "cron",
                hour=3,
                minute=7,
                id="collect_standings",
            )

            # Shortly after midnight: collect current fixture injuries before
            # the day's early matches. Historical-season injuries are never used.
            scheduler.add_job(
                _audited_job(
                    "collect_injury_data",
                    "伤停数据采集",
                    "crawler_agent",
                    lambda: __import__("scripts.jobs.collect_injury_data", fromlist=["run"]).run(),
                ),
                "cron",
                hour=0,
                minute=7,
                id="collect_injury_data",
            )

            # Every 30 minutes after schedule refresh: query only the short
            # pre-match window where confirmed lineups may be published.
            scheduler.add_job(
                _audited_job(
                    "collect_lineup_data",
                    "首发阵容采集",
                    "crawler_agent",
                    lambda: __import__("scripts.jobs.collect_lineup_data", fromlist=["run"]).run(),
                ),
                "cron",
                minute="12,42",
                id="collect_lineup_data",
            )

            # Rebuild enriched feature snapshots after the lineup window.
            scheduler.add_job(
                _audited_job(
                    "build_feature_snapshots",
                    "临场特征快照刷新",
                    "feature_agent",
                    lambda: __import__(
                        "scripts.jobs.run_feature_snapshot_build", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                minute="14,44",
                id="refresh_pre_match_features",
            )

            # Refresh weather before its six-hour P104 freshness window expires.
            scheduler.add_job(
                _audited_job(
                    "collect_weather",
                    "天气数据采集",
                    "crawler_agent",
                    lambda: __import__("scripts.jobs.collect_weather", fromlist=["run"]).run(),
                ),
                "cron",
                **weather_collection_cron(),
                id="collect_weather",
            )

            # ----- Stage 4: model & recommendation jobs -----
            # Weekly on Monday at 02:00: MLE train model parameters from historical data
            scheduler.add_job(
                _audited_job(
                    "mle_train_models",
                    "MLE模型训练",
                    "model_agent",
                    lambda: __import__("scripts.mle_trainer", fromlist=["run"]).run(),
                ),
                "cron",
                day_of_week="mon",
                hour=2,
                minute=0,
                id="mle_train_models",
            )

            # Daily at 01:00: update Elo ratings from settled matches
            scheduler.add_job(
                _audited_job(
                    "update_elo_ratings",
                    "Elo评分更新",
                    "model_agent",
                    lambda: __import__("scripts.jobs.update_elo_ratings", fromlist=["run"]).run(),
                ),
                "cron",
                hour=1,
                minute=0,
                id="update_elo_ratings",
            )

            # Daily after Elo: update rating uncertainty without delaying the
            # continuous pre-match prediction cadence.
            scheduler.add_job(
                _audited_job(
                    "update_glicko2_ratings",
                    "Glicko-2评分更新",
                    "model_agent",
                    lambda: __import__(
                        "scripts.jobs.update_glicko2_ratings", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=1,
                minute=10,
                id="update_glicko2_ratings",
            )

            # Check due fixtures only, including the 20:30 batch and late additions.
            scheduler.add_job(
                _audited_job(
                    "run_model_prediction",
                    "模型预测执行",
                    "model_agent",
                    _run_scheduled_prediction,
                ),
                "cron",
                **MODEL_PREDICTION_CRON,
                id="run_model_prediction",
                max_instances=1,
                coalesce=True,
            )

            # Start at 16:00 and make bounded checks for missed handoffs and sales close.
            scheduler.add_job(
                _audited_job(
                    "run_recommendation_candidate",
                    "推荐候选生成",
                    "recommendation_agent",
                    _run_recommendation_catchup,
                ),
                "cron",
                **RECOMMENDATION_DECISION_CRON,
                id="run_recommendation_candidate",
                max_instances=1,
                coalesce=True,
            )

            # ----- Stage 5: settlement and review jobs -----
            # Hourly at :15: settle tickets
            scheduler.add_job(
                _audited_job(
                    "settle_tickets",
                    "票单结算",
                    "review_agent",
                    lambda: __import__("scripts.jobs.settle_tickets", fromlist=["run"]).run(),
                ),
                "cron",
                minute=15,
                id="settle_tickets",
            )

            # Twice hourly after official-result and ticket settlement windows:
            # identify objective cold results from complete pre-match markets.
            scheduler.add_job(
                _audited_job(
                    "detect_upsets",
                    "冷门识别",
                    "review_agent",
                    lambda: __import__("scripts.jobs.detect_upsets", fromlist=["run"]).run(),
                ),
                "cron",
                minute="20,50",
                id="detect_upsets",
            )

            scheduler.add_job(
                _audited_job(
                    "collect_upset_provider_evidence",
                    "冷门赛中事件与技术统计采集",
                    "review_agent",
                    lambda: __import__(
                        "scripts.jobs.collect_upset_provider_evidence", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                minute="21,51",
                id="collect_upset_provider_evidence",
            )

            scheduler.add_job(
                _audited_job(
                    "collect_upset_evidence",
                    "冷门证据采集",
                    "review_agent",
                    lambda: __import__(
                        "scripts.jobs.collect_upset_evidence", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                minute="22,52",
                id="collect_upset_evidence",
            )

            scheduler.add_job(
                _audited_job(
                    "generate_upset_reviews",
                    "冷门客观复盘",
                    "review_agent",
                    lambda: __import__(
                        "scripts.jobs.generate_upset_reviews", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                minute="25,55",
                id="generate_upset_reviews",
            )

            # Completion-driven daily review checks for the previous business day.
            scheduler.add_job(
                _audited_job(
                    "generate_daily_review",
                    "日报生成",
                    "review_agent",
                    lambda: __import__(
                        "scripts.jobs.generate_daily_review", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                **DAILY_REPORT_CHECK_CRON,
                id="generate_daily_review",
            )

            # Start the previous-week report after its daily reports are ready.
            scheduler.add_job(
                _audited_job(
                    "generate_weekly_review",
                    "周报生成",
                    "review_agent",
                    lambda: __import__(
                        "scripts.jobs.generate_periodic_reviews", fromlist=["run_weekly"]
                    ).run_weekly(),
                ),
                "cron",
                **WEEKLY_REPORT_CHECK_CRON,
                id="generate_weekly_review",
            )

            # Start the previous-month report after its daily reports are ready.
            scheduler.add_job(
                _audited_job(
                    "generate_monthly_review",
                    "月报生成",
                    "review_agent",
                    lambda: __import__(
                        "scripts.jobs.generate_periodic_reviews", fromlist=["run_monthly"]
                    ).run_monthly(),
                ),
                "cron",
                **MONTHLY_REPORT_CHECK_CRON,
                id="generate_monthly_review",
            )

            # Daily after reports: refresh only time-bounded, source-linked knowledge.
            scheduler.add_job(
                _audited_job(
                    "refresh_upset_knowledge",
                    "冷门研究知识画像刷新",
                    "research_agent",
                    lambda: __import__(
                        "scripts.jobs.refresh_upset_knowledge", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=11,
                minute=0,
                id="refresh_upset_knowledge",
            )

            # Extract only explicitly structured, evidence-backed hypotheses.
            # Validation and feature promotion remain separate audited actions.
            scheduler.add_job(
                _audited_job(
                    "sync_upset_hypotheses",
                    "冷门研究假设同步",
                    "research_agent",
                    lambda: __import__(
                        "scripts.jobs.sync_upset_hypotheses", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=11,
                minute=5,
                id="sync_upset_hypotheses",
            )

            # Daily at 23:45: analyze prediction errors
            scheduler.add_job(
                _audited_job(
                    "analyze_prediction_errors",
                    "错因分析",
                    "review_agent",
                    lambda: __import__(
                        "scripts.jobs.analyze_prediction_errors", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=23,
                minute=45,
                id="analyze_prediction_errors",
            )

            # Daily at 23:40: compute model evaluation metrics (Brier/LogLoss/CLV)
            scheduler.add_job(
                _audited_job(
                    "compute_evaluation_metrics",
                    "模型评估指标计算",
                    "review_agent",
                    lambda: __import__("scripts.evaluation_metrics", fromlist=["run"]).run(),
                ),
                "cron",
                hour=23,
                minute=40,
                id="compute_evaluation_metrics",
            )

            # Daily after settled-metric aggregation: fit shadow-only 1x2
            # calibration profiles. This never changes prediction or decision data.
            scheduler.add_job(
                _audited_job(
                    "train_probability_calibration",
                    "概率校准影子评估",
                    "model_agent",
                    lambda: __import__(
                        "scripts.jobs.train_probability_calibration", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=23,
                minute=42,
                id="train_probability_calibration",
            )

            # Train the pre-match feature classifier after daily settlement.
            # It stores a shadow profile only and cannot promote itself.
            scheduler.add_job(
                _audited_job(
                    "train_xgboost_shadow",
                    "XGBoost 特征模型影子训练",
                    "model_agent",
                    lambda: __import__("scripts.jobs.train_xgboost_shadow", fromlist=["run"]).run(),
                ),
                "cron",
                hour=23,
                minute=47,
                id="train_xgboost_shadow",
            )

            # Train the interpretable feature baseline after XGBoost. Like the
            # nonlinear model, this remains an evaluation-only shadow signal.
            scheduler.add_job(
                _audited_job(
                    "train_logistic_shadow",
                    "逻辑回归特征模型影子训练",
                    "model_agent",
                    lambda: __import__(
                        "scripts.jobs.train_logistic_shadow", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=23,
                minute=50,
                id="train_logistic_shadow",
            )

            scheduler.add_job(
                _audited_job(
                    "train_random_forest_shadow",
                    "随机森林特征模型影子训练",
                    "model_agent",
                    lambda: __import__(
                        "scripts.jobs.train_random_forest_shadow", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=23,
                minute=53,
                id="train_random_forest_shadow",
            )

            scheduler.add_job(
                _audited_job(
                    "train_naive_bayes_shadow",
                    "朴素贝叶斯特征模型影子训练",
                    "model_agent",
                    lambda: __import__(
                        "scripts.jobs.train_naive_bayes_shadow", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=23,
                minute=56,
                id="train_naive_bayes_shadow",
            )

            scheduler.add_job(
                _audited_job(
                    "train_svm_shadow",
                    "支持向量机特征模型影子训练",
                    "model_agent",
                    lambda: __import__("scripts.jobs.train_svm_shadow", fromlist=["run"]).run(),
                ),
                "cron",
                hour=23,
                minute=59,
                id="train_svm_shadow",
            )

            scheduler.add_job(
                _audited_job(
                    "train_negative_binomial_shadow",
                    "负二项进球模型影子训练",
                    "model_agent",
                    lambda: __import__(
                        "scripts.jobs.train_negative_binomial_shadow", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=0,
                minute=2,
                id="train_negative_binomial_shadow",
            )

            scheduler.add_job(
                _audited_job(
                    "train_extra_trees_shadow",
                    "极端随机树特征模型影子训练",
                    "model_agent",
                    lambda: __import__(
                        "scripts.jobs.train_extra_trees_shadow", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=0,
                minute=5,
                id="train_extra_trees_shadow",
            )

            scheduler.add_job(
                _audited_job(
                    "train_hist_gradient_boosting_shadow",
                    "直方图梯度提升特征模型影子训练",
                    "model_agent",
                    lambda: __import__(
                        "scripts.jobs.train_hist_gradient_boosting_shadow", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=0,
                minute=8,
                id="train_hist_gradient_boosting_shadow",
            )

            scheduler.add_job(
                _audited_job(
                    "train_adaboost_shadow",
                    "AdaBoost 特征模型影子训练",
                    "model_agent",
                    lambda: __import__(
                        "scripts.jobs.train_adaboost_shadow", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=0,
                minute=11,
                id="train_adaboost_shadow",
            )

            scheduler.add_job(
                _audited_job(
                    "train_lda_shadow",
                    "LDA 特征模型影子训练",
                    "model_agent",
                    lambda: __import__("scripts.jobs.train_lda_shadow", fromlist=["run"]).run(),
                ),
                "cron",
                hour=0,
                minute=14,
                id="train_lda_shadow",
            )

            scheduler.add_job(
                _audited_job(
                    "train_knn_shadow",
                    "KNN 特征模型影子训练",
                    "model_agent",
                    lambda: __import__("scripts.jobs.train_knn_shadow", fromlist=["run"]).run(),
                ),
                "cron",
                hour=0,
                minute=17,
                id="train_knn_shadow",
            )
            scheduler.add_job(
                _audited_job(
                    "train_mlp_shadow",
                    "MLP 特征模型影子训练",
                    "model_agent",
                    lambda: __import__("scripts.jobs.train_mlp_shadow", fromlist=["run"]).run(),
                ),
                "cron",
                hour=0,
                minute=20,
                id="train_mlp_shadow",
            )

            # News Intelligence is isolated from prediction and betting. External
            # collection requires an explicit opt-in; deterministic extraction
            # only processes append-only local evidence.
            if os.getenv("FQP_NEWS_COLLECTION_ENABLED", "false").lower() == "true":
                scheduler.add_job(
                    _audited_job(
                        "collect_news_intelligence",
                        "新闻情报采集",
                        "crawler_agent",
                        lambda: __import__(
                            "scripts.jobs.collect_news_intelligence", fromlist=["run"]
                        ).run(),
                    ),
                    "cron",
                    **NEWS_COLLECTION_CRON,
                    id="collect_news_intelligence",
                )
            scheduler.add_job(
                _audited_job(
                    "extract_news_events",
                    "新闻事件结构化",
                    "review_agent",
                    lambda: __import__("scripts.jobs.extract_news_events", fromlist=["run"]).run(),
                ),
                "cron",
                **NEWS_EXTRACTION_CRON,
                id="extract_news_events",
            )
            scheduler.add_job(
                _audited_job(
                    "build_news_feature_snapshots",
                    "新闻特征时点快照",
                    "model_agent",
                    lambda: __import__(
                        "scripts.jobs.build_news_feature_snapshots", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                **NEWS_SNAPSHOT_CRON,
                id="build_news_feature_snapshots",
            )
            scheduler.add_job(
                _audited_job(
                    "run_news_shadow_model",
                    "新闻影子模型评估",
                    "model_agent",
                    lambda: __import__(
                        "scripts.jobs.run_news_shadow_model", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                **NEWS_SHADOW_CRON,
                id="run_news_shadow_model",
            )

            # Weekly on Sunday at 04:00: run full backtest
            scheduler.add_job(
                _audited_job(
                    "run_backtest",
                    "全量回测执行",
                    "backtest_agent",
                    lambda: __import__("scripts.jobs.run_backtest", fromlist=["run"]).run(),
                ),
                "cron",
                day_of_week="sun",
                hour=4,
                minute=7,
                id="run_backtest",
            )

            # ----- Stage 8: operational health & monitoring jobs -----
            # Daily at 23:30: validate evidence chains
            scheduler.add_job(
                _audited_job(
                    "validate_evidence_chain",
                    "证据链校验",
                    "ops_agent",
                    lambda: __import__(
                        "scripts.jobs.validate_evidence_chain", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=23,
                minute=30,
                id="validate_evidence_chain",
            )

            # Daily at 23:45: audit data contamination
            scheduler.add_job(
                _audited_job(
                    "audit_data_contamination",
                    "数据污染审计",
                    "ops_agent",
                    lambda: __import__(
                        "scripts.jobs.audit_data_contamination", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=23,
                minute=45,
                id="audit_data_contamination",
            )

            # Daily at 23:48: tag simulation ticket errors (框架 §13)
            scheduler.add_job(
                _audited_job(
                    "tag_errors",
                    "错因标签",
                    "review_agent",
                    lambda: __import__("scripts.jobs.tag_errors", fromlist=["run"]).run(),
                ),
                "cron",
                hour=23,
                minute=48,
                id="tag_errors",
            )

            # Daily at 23:50: snapshot competition data
            scheduler.add_job(
                _audited_job(
                    "snapshot_competition",
                    "竞赛快照",
                    "review_agent",
                    lambda: __import__("scripts.jobs.snapshot_competition", fromlist=["run"]).run(),
                ),
                "cron",
                hour=23,
                minute=50,
                id="snapshot_competition",
            )

            # Daily at 23:55: collect health metrics (runs last to aggregate all daily results)
            scheduler.add_job(
                _audited_job(
                    "collect_health_metrics",
                    "健康指标采集",
                    "ops_agent",
                    lambda: __import__(
                        "scripts.jobs.collect_health_metrics", fromlist=["run"]
                    ).run(),
                ),
                "cron",
                hour=23,
                minute=55,
                id="collect_health_metrics",
            )

            # Daily at 23:59: reset agent competition budget
            scheduler.add_job(
                _audited_job(
                    "reset_agent_budget",
                    "竞赛代理资金重置",
                    "review_agent",
                    lambda: __import__("scripts.jobs.reset_agent_budget", fromlist=["run"]).run(),
                ),
                "cron",
                hour=23,
                minute=59,
                id="reset_agent_budget",
            )

            # Weekly on Sunday at 00:00: snapshot runtime environment
            scheduler.add_job(
                _audited_job(
                    "snapshot_runtime",
                    "运行时环境快照",
                    "ops_agent",
                    lambda: __import__("scripts.local.snapshot_runtime", fromlist=["run"]).run(),
                ),
                "cron",
                day_of_week="sun",
                hour=0,
                minute=0,
                id="snapshot_runtime",
            )

            job_ids = ", ".join(job.id for job in scheduler.get_jobs())
            print(f"APScheduler started with {len(scheduler.get_jobs())} jobs: {job_ids}")
        else:
            print(
                "APScheduler started with 3 jobs: test_heartbeat, startup_recovery, train_feature_explanation. "
                "Official data jobs disabled (OFFICIAL_SOURCE_ENABLED != true)."
            )

        scheduler.start()

        while True:
            time.sleep(3600)

    except ImportError:
        print("APScheduler not available; falling back to basic sleep loop.")
        while True:
            print(f"scheduler heartbeat: {_business_now().isoformat(timespec='seconds')}")
            time.sleep(3600)
    finally:
        clear_scheduler_pid(scheduler_pid)


if __name__ == "__main__":
    main()
