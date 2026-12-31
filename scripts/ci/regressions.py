"""Build the main pytest invocation. Dedicated database jobs own their fixtures."""

import argparse
import os
import sys
from pathlib import Path

DEDICATED = (
    "tests/test_computation/test_prediction_input_updates_postgres.py",
    "tests/test_computation/test_prediction_input_fence_postgres.py",
    "tests/test_local/test_native_database_runtime.py",
    "tests/test_scripts/test_prematch_schedule.py",
    "tests/test_scripts/test_traditional_market_reference.py",
)
BACKEND = (
    "apps/backend/src",
    "tests/test_api",
    "tests/test_computation",
    "tests/test_auth.py",
    "tests/test_local/test_frontend_publish.py",
    "tests/test_jobs",
    "tests/test_storage",
    "tests/test_sql",
    "tests/test_data_sources/titan007/test_history_backfill.py",
)


def arguments(profile: str, report: Path) -> list[str]:
    args = ["-m", "pytest", f"--junitxml={report}"]
    if profile == "backend":
        args.extend(BACKEND)
    elif profile == "full":
        args.extend(
            [
                "tests",
                "apps/backend/src",
                "--cov=.",
                "--cov-report=xml",
                "--cov-report=term",
                "--cov-fail-under=50",
            ]
        )
    else:
        raise ValueError(profile)
    return args + [f"--ignore={path}" for path in DEDICATED]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", choices=("backend", "full"))
    parser.add_argument("report", type=Path)
    options = parser.parse_args()
    os.execv(sys.executable, [sys.executable, *arguments(options.profile, options.report)])
