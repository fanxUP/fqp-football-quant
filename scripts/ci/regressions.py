"""Build the main pytest invocation. Dedicated database jobs own their fixtures."""

import argparse
import os
import sys
from pathlib import Path

from scripts.ci.scope import FAST, GROUPS

DEDICATED = (
    "tests/test_computation/test_prediction_input_updates_postgres.py",
    "tests/test_computation/test_prediction_input_fence_postgres.py",
    "tests/test_local/test_native_database_runtime.py",
    "tests/test_scripts/test_prematch_schedule.py",
    "tests/test_scripts/test_traditional_market_reference.py",
)


def targets(profile: str) -> tuple[str, ...]:
    if profile == "full":
        return ("tests", "apps/backend/src")
    if profile == "fast":
        return FAST
    if profile.startswith("paths:"):
        return tuple(path for path in profile.removeprefix("paths:").split("|") if path)
    return tuple(root for group in profile.split(",") for root in GROUPS[group])


def required_modules(profile: str, modules: set[str]) -> set[str]:
    roots = tuple(root.removesuffix(".py").replace("/", ".") + "." for root in targets(profile))
    return {module for module in modules if (module + ".").startswith(roots)}


def arguments(profile: str, report: Path) -> list[str]:
    args = ["-m", "pytest", f"--junitxml={report}"]
    args.extend(targets(profile))
    if profile == "full":
        args.extend(["--cov=.", "--cov-report=xml", "--cov-report=term", "--cov-fail-under=50"])
    return args + [f"--ignore={path}" for path in DEDICATED]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("profile")
    parser.add_argument("report", type=Path)
    options = parser.parse_args()
    os.execv(sys.executable, [sys.executable, *arguments(options.profile, options.report)])
