"""Select independent CI jobs. Unclassified changes always run the full suite."""

import os
import re
import subprocess
from pathlib import Path

from scripts.check_handoff import ENTRIES

ALL = {"docs", "frontend", "bridge", "backend"}


def select(paths: list[str]) -> set[str]:
    jobs: set[str] = set()
    for path in paths:
        if path in ENTRIES or (path.startswith("docs/") and path.endswith(".md")):
            jobs.add("docs")
        elif (
            path.endswith((".ts", ".tsx", ".css"))
            and path.startswith("apps/frontend/src/")
            and not path.startswith("apps/frontend/src/core/")
        ):
            jobs.add("frontend")
        elif path.endswith(".py") and path.startswith(
            ("apps/backend/src/services/", "tests/test_api/", "tests/test_computation/")
        ):
            jobs.add("backend")
        else:
            return ALL.copy()
    return jobs or ALL.copy()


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
        print("Base unavailable; running all jobs")
        return []
    return [os.fsdecode(name) for name in raw.split(b"\0") if name]


def profile(jobs: set[str]) -> str:
    return "full" if jobs == ALL else "backend"


if __name__ == "__main__":
    selected = select(changed_paths(os.environ["GITHUB_EVENT_NAME"], os.getenv("BEFORE", "")))
    print("CI jobs:", sorted(selected))
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as out:
        print(f"profile={profile(selected)}", file=out)
        for job in sorted(ALL):
            print(f"{job}={str(job in selected).lower()}", file=out)
