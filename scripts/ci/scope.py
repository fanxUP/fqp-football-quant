"""Route changes to fixed test groups. Only manual dispatch requests coverage."""

import json
import os
import re
import subprocess
from pathlib import Path

GROUPS = {
    "api": ("apps/backend/src", "tests/test_api", "tests/test_auth.py"),
    "jobs": ("tests/test_jobs", "tests/test_ops"),
    "data": (
        "tests/test_computation",
        "tests/test_storage",
        "tests/test_sql",
        "tests/test_features",
        "tests/test_data_sources",
    ),
    "scripts": ("tests/test_scripts", "tests/test_agents"),
    "local": ("tests/test_local",),
}
FAST = (
    "tests/test_scripts/test_ci_scope.py",
    *(
        f"tests/test_computation/test_{name}.py"
        for name in ("elo_model", "poisson_model", "odds_conversion")
    ),
)
ALL = {"docs", "frontend", "bridge", *GROUPS}
FALLBACK = {"docs", "frontend", "bridge", "api", "data", "jobs", "fast"}
TEST_FILES = {p.as_posix() for p in Path("tests").rglob("test_*.py")}
RELATED_TESTS = {
    "apps/backend/src/services/detail_progress.py": ("tests/test_api/test_ops.py",),
    "configs/titan007/verified_team_links.json": (
        "tests/test_data_sources/titan007/test_verified_team_links.py",
    ),
    "apps/backend/src/routers/dashboard.py": (
        "tests/test_api/test_dashboard_router.py",
        "tests/test_api/test_day_reads.py",
    ),
    "apps/backend/src/services/pipeline_status.py": (
        "tests/test_api/test_day_reads.py",
        "tests/test_api/test_ops.py",
    ),
    "scripts/bind_live_day.py": ("tests/test_scripts/test_fixture_discovery.py",),
    "scripts/bulk_players.py": (
        "tests/test_scripts/test_bulk_details.py",
        "tests/test_scripts/test_season_update.py",
    ),
    "scripts/bulk_stats.py": (
        "tests/test_scripts/test_bulk_details.py",
        "tests/test_scripts/test_season_update.py",
    ),
    "scripts/cross_details.py": (
        "tests/test_scripts/test_cross_details.py",
        "tests/test_scripts/test_cross_details_schedules.py",
        "tests/test_scripts/test_incremental.py",
    ),
    "scripts/english_fixture_history.py": (
        "tests/test_api/test_english_form.py",
        "tests/test_scripts/test_english_analysis.py",
        "tests/test_scripts/test_fixture_forecast.py",
        "tests/test_scripts/test_incremental.py",
    ),
    "scripts/fixture_cycle.py": (
        "tests/test_scripts/test_fixture_cycle.py",
        "tests/test_scripts/test_fixture_cycle_postgres.py",
    ),
    "scripts/fixture_daily.py": (
        "tests/test_scripts/test_fixture_daily.py",
        "tests/test_scripts/test_incremental.py",
    ),
    "scripts/fixture_forecast.py": (
        "tests/test_scripts/test_fixture_forecast.py",
        "tests/test_scripts/test_incremental.py",
    ),
    "scripts/fixture_archive.py": (
        "tests/test_api/test_day_reads.py",
        "tests/test_api/test_predictions.py",
        "tests/test_scripts/test_fixture_official.py",
        "tests/test_scripts/test_fixture_report.py",
        "tests/test_scripts/test_incremental.py",
    ),
    "scripts/fixture_publication.py": (
        "tests/test_features/test_listed_identity.py",
        "tests/test_scripts/test_fixture_cycle_postgres.py",
        "tests/test_scripts/test_fixture_official.py",
    ),
    "scripts/fixture_refresh.py": (
        "tests/test_scripts/test_fixture_cycle.py",
        "tests/test_scripts/test_fixture_daily.py",
    ),
    "scripts/features/official_clubs.py": ("tests/test_features/test_listed_identity.py",),
    "scripts/features/season_prefix.py": (
        "tests/test_features/test_event_report.py",
        "tests/test_features/test_listed_context.py",
        "tests/test_features/test_listed_identity.py",
    ),
    "scripts/jobs/crawl_official_schedule.py": (
        "tests/test_jobs/test_run_scheduler.py",
        "tests/test_scripts/test_official_crawler.py",
    ),
    "scripts/jobs/manual.py": ("tests/test_jobs/test_run_scheduler.py",),
    "scripts/jobs/refresh_model_performance_history.py": ("tests/test_jobs/test_run_scheduler.py",),
    "scripts/league_reference_storage.py": (
        "tests/test_computation/test_football_fixture_identity_postgres.py",
        "tests/test_computation/test_league_reference_postgres.py",
        "tests/test_data_sources/titan007/test_verified_team_links.py",
    ),
    "scripts/official_crawler_stub.py": (
        "tests/test_jobs/test_run_scheduler.py",
        "tests/test_local/test_all_local_runtime.py",
        "tests/test_scripts/test_odds_worker.py",
    ),
    "scripts/report_batch.py": (
        "tests/test_features/test_event_report.py",
        "tests/test_scripts/test_fixture_report.py",
        "tests/test_scripts/test_incremental.py",
    ),
    "scripts/scoreboard_details.py": (
        "tests/test_scripts/test_bulk_details.py",
        "tests/test_scripts/test_incremental.py",
        "tests/test_scripts/test_scoreboard_details_reuse.py",
        "tests/test_scripts/test_season_feeds.py",
        "tests/test_scripts/test_season_rosters.py",
        "tests/test_scripts/test_season_update.py",
    ),
    "scripts/sources/titan007/assets.py": (
        "tests/test_data_sources/titan007/test_project_cache.py",
        "tests/test_features/test_event_report.py",
    ),
    "scripts/sources/titan007/cli.py": (
        "tests/test_data_sources/titan007/test_acquisition.py",
        "tests/test_data_sources/titan007/test_english_links.py",
        "tests/test_features/test_event_report.py",
    ),
    "scripts/sources/titan007/client.py": (
        "tests/test_data_sources/titan007/test_acquisition.py",
        "tests/test_data_sources/titan007/test_refresh.py",
    ),
    "ops/local/run_local_dev.sh": ("tests/test_local/test_native_database_runtime.py",),
}
CI_TESTS = {
    ".github/workflows/ci.yml": ("tests/test_scripts/test_ci_scope.py",),
    "scripts/ci/regressions.py": ("tests/test_scripts/test_ci_scope.py",),
    "scripts/ci/scope.py": ("tests/test_scripts/test_ci_scope.py",),
}


def route(path: str) -> set[str]:
    if path.endswith(".md") or path == "scripts/check_handoff.py":
        return {"docs"}
    if path.startswith("apps/frontend/") and not path.startswith("apps/frontend/src/"):
        return {"frontend"}
    if path.startswith("apps/frontend/"):
        return {
            "style"
            if path.startswith("apps/frontend/src/") and path.endswith(".css")
            else "frontend"
        }
    if path.startswith("apps/model-bridge/"):
        return {"bridge", "api"}  # Python clients share the bridge contract.
    if path.startswith("configs/titan007/"):
        return {"data"}
    if path in FAST or path in {
        p.replace("tests/test_computation/test_", "scripts/") for p in FAST[1:]
    }:
        return {"fast"}
    if path in {".github/workflows/ci.yml", "scripts/ci/scope.py", "scripts/ci/regressions.py"}:
        return {"fast"}
    if path.startswith(("apps/backend/src/routers/", "apps/backend/src/services/")):
        return {"api"}
    if path.startswith("scripts/jobs/"):
        return {"jobs", "data"}
    if path.startswith(("sql/", "scripts/ci/")):
        return {"data", "api", "jobs"}
    if path.startswith(("ops/server/", "ops/local/", "scripts/local/")):
        return {"local"}
    if path.startswith("scripts/"):
        return {"scripts", "jobs", "data"}
    for group, roots in GROUPS.items():
        if path.startswith("tests/") and any(
            path == root or path.startswith(root + "/") for root in roots
        ):
            return {group}
    return FALLBACK.copy()


def select(paths: list[str]) -> set[str]:
    jobs: set[str] = set() if paths else FALLBACK.copy()
    for path in paths:
        jobs.update(route(path))
    if "frontend" in jobs:
        jobs.discard("style")
    if "scripts" in jobs and "data" in jobs:
        jobs.discard("fast")
    return jobs


def tests_for_source(path: str) -> set[str]:
    if path in RELATED_TESTS:
        return {name for name in RELATED_TESTS[path] if name in TEST_FILES}
    if path in CI_TESTS:
        return {name for name in CI_TESTS[path] if name in TEST_FILES}
    if path.startswith("tests/") and path in TEST_FILES:
        return {path}
    if not path.endswith(".py"):
        return set()
    stem = Path(path).stem
    candidates = {
        name
        for name in TEST_FILES
        if Path(name).name
        in {
            f"test_{stem}.py",
            f"test_{stem}_postgres.py",
        }
    }
    return candidates


def test_targets(paths: list[str], jobs: set[str]) -> tuple[str, ...]:
    selected: set[str] = set()
    fallback: set[str] = set()
    for path in paths:
        exact = tests_for_source(path)
        if exact:
            selected.update(exact)
        else:
            fallback.update(route(path).intersection(GROUPS))
            if path in CI_TESTS or path in {".github/workflows/ci.yml"}:
                selected.update(FAST)
    if not paths:
        fallback.update(jobs.intersection(GROUPS))
        if "fast" in jobs:
            selected.update(FAST)
    selected.update(root for group in fallback for root in GROUPS[group])
    return tuple(sorted(selected))


def changed_paths(event: str, before: str) -> list[str]:
    if event == "pull_request":
        # Actions checks out the synthetic merge. Its first parent is the PR base.
        before = "HEAD^1"
    elif event != "push" or not re.fullmatch("[0-9a-f]{40}", before) or before == "0" * 40:
        return []
    try:
        raw = subprocess.check_output(
            ["git", "diff", "--no-renames", "--name-only", "-z", before, "HEAD", "--"]
        )
    except subprocess.CalledProcessError:
        print("Base unavailable; running cross-component checks")
        return []
    return [os.fsdecode(name) for name in raw.split(b"\0") if name]


def outputs(event: str, paths: list[str]) -> dict[str, str]:
    jobs = select(paths) if event != "workflow_dispatch" else ALL.copy()
    groups = sorted(jobs.intersection(GROUPS))
    python_paths = sorted(path for path in paths if path.endswith(".py"))
    mypy_paths = sorted(
        path for path in python_paths if path.startswith(("apps/backend/src/", "scripts/"))
    )
    ruff_all = (
        event == "workflow_dispatch"
        or not paths
        or any(
            path in {".github/workflows/ci.yml", "pyproject.toml", ".ruff.toml"} for path in paths
        )
    )
    ruff_paths = ["."] if ruff_all else python_paths
    mypy_all = event == "workflow_dispatch" or not paths or "pyproject.toml" in paths
    selected_tests = test_targets(paths, jobs)
    result = {
        key: str(key in jobs).lower() for key in ("docs", "frontend", "bridge", "style", "fast")
    }
    result["backend"] = str(bool(groups)).lower()
    result["profile"] = (
        "full"
        if event == "workflow_dispatch"
        else "paths:" + "|".join(selected_tests)
        if selected_tests and groups
        else ""
    )
    result["ruff"] = str(bool(ruff_paths)).lower()
    result["ruff_paths"] = json.dumps(ruff_paths)
    result["mypy"] = str(mypy_all or bool(mypy_paths)).lower()
    result["mypy_all"] = str(mypy_all).lower()
    result["mypy_paths"] = json.dumps(mypy_paths)
    return result


if __name__ == "__main__":
    event = os.environ["GITHUB_EVENT_NAME"]
    plan = outputs(event, changed_paths(event, os.getenv("BEFORE", "")))
    print("CI jobs:", plan)
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as out:
        for key, value in plan.items():
            print(f"{key}={value}", file=out)
