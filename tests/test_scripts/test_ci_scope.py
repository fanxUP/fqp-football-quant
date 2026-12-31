import subprocess

import pytest

from scripts.ci.scope import ALL, changed_paths, select


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (["AGENTS.md", "docs/中文.md"], {"docs"}),
        (["apps/frontend/src/pages/Page.tsx"], {"frontend"}),
        (["apps/backend/src/services/foo.py"], {"backend"}),
        (["README.md", "apps/frontend/src/theme/main.css"], {"docs", "frontend"}),
        (["apps/frontend/src/pages/a.tsx", "tests/test_api/test_x.py"], {"frontend", "backend"}),
    ],
)
def test_limited_jobs(paths, expected):
    assert select(paths) == expected


@pytest.mark.parametrize(
    "path",
    [
        "sql/123_patch.sql",
        "apps/frontend/src/core/types.ts",
        "apps/frontend/package-lock.json",
        "apps/backend/src/routers/teams.py",
        "requirements.txt",
        ".github/workflows/ci.yml",
        "scripts/scheduler.py",
        "unknown",
    ],
)
def test_full_suite_takes_priority(path):
    assert select(["README.md", path]) == ALL


@pytest.mark.parametrize("event", ["workflow_dispatch", "schedule", "push", "unknown"])
def test_default_full(event):
    assert select(changed_paths(event, "0" * 40)) == ALL


def test_compare_both_sides_of_rename_and_deleted_files(monkeypatch):
    def diff(args):
        assert "--no-renames" in args and "-z" in args
        assert args[-3:] == ["HEAD^1", "HEAD", "--"]
        return b"sql/deleted.sql\0docs/moved\nfile.md\0"

    monkeypatch.setattr(subprocess, "check_output", diff)
    paths = changed_paths("pull_request", "")
    assert len(paths) == 2
    assert select(paths) == ALL


def test_missing_push_base(monkeypatch):
    def missing(args):
        assert args[-3] == "a" * 40
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(subprocess, "check_output", missing)
    assert select(changed_paths("push", "a" * 40)) == ALL
