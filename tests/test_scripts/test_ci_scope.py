import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.ci.regressions import DEDICATED, arguments, required_modules, targets
from scripts.ci.scope import FALLBACK, changed_paths, outputs, select


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (["README.md", "docs/中文.md"], {"docs"}),
        (["apps/frontend/src/a.css"], {"style"}),
        (["apps/frontend/src/a.css", "apps/frontend/src/core/types.ts"], {"frontend"}),
        (["apps/frontend/package-lock.json"], {"frontend"}),
        (
            ["apps/backend/src/routers/teams.py", "apps/frontend/src/pages/Page.tsx"],
            {"api", "frontend"},
        ),
        (["scripts/jobs/run_scheduler.py"], {"jobs", "data"}),
        (["sql/163_patch.sql"], {"api", "data", "jobs"}),
        (["scripts/fixture_cycle.py"], {"scripts", "jobs", "data"}),
        (["scripts/elo_model.py"], {"fast"}),
        (["scripts/local/sandbox.py"], {"local"}),
        (["apps/model-bridge/package.json"], {"bridge", "api"}),
        (["tests/test_jobs/test_scheduler.py"], {"jobs"}),
        ([".github/workflows/ci.yml"], {"fast"}),
        (["requirements.txt"], FALLBACK),
    ],
)
def test_route(paths, expected):
    assert select(paths) == expected
    plan = outputs("push", paths)
    assert plan["profile"] != "full"
    if plan["backend"] == "true":
        assert all(Path(p).exists() for p in targets(plan["profile"]))
    else:
        assert plan["profile"] == ""


def test_rename(monkeypatch):
    def diff(args):
        assert "--no-renames" in args and "-z" in args
        assert args[-3:] == ["HEAD^1", "HEAD", "--"]
        return b"sql/deleted.sql\0docs/moved\nfile.md\0"

    monkeypatch.setattr(subprocess, "check_output", diff)
    assert select(changed_paths("pull_request", "")) == {"api", "data", "jobs", "docs"}


def test_missing_base(monkeypatch):
    def missing(args):
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(subprocess, "check_output", missing)
    assert select(changed_paths("push", "a" * 40)) == FALLBACK


def test_required_modules():
    api = "tests.test_api.test_match_catalog_postgres"
    service = "apps.backend.src.services.test_foo"
    db = "tests.test_computation.test_prediction_run_postgres"
    modules = {api, service, db}
    assert required_modules("api", modules) == {api, service}
    assert required_modules("data,jobs", modules) == {db}
    assert required_modules("full", modules) == modules
    exact = "paths:tests/test_scripts/test_incremental.py"
    assert targets(exact) == ("tests/test_scripts/test_incremental.py",)
    assert required_modules(exact, modules) == set()
    for profile in ("full", "api,data,jobs", "local", "fast", exact):
        args = arguments(profile, Path("out.xml"))
        assert ("--cov-fail-under=50" in args) == (profile == "full")
        assert all(f"--ignore={p}" in args for p in DEDICATED)


def test_source_changes_select_related_tests_and_static_targets():
    plan = outputs("push", ["scripts/fixture_forecast.py"])
    assert plan["profile"] == (
        "paths:tests/test_scripts/test_fixture_forecast.py|tests/test_scripts/test_incremental.py"
    )
    assert plan["ruff"] == "true"
    assert plan["ruff_paths"] == '["scripts/fixture_forecast.py"]'
    assert plan["mypy"] == "true"
    assert plan["mypy_all"] == "false"
    assert plan["mypy_paths"] == '["scripts/fixture_forecast.py"]'


def test_python_test_changes_skip_unrelated_mypy_and_keep_exact_test():
    path = "tests/test_api/test_english_form.py"
    plan = outputs("pull_request", [path])
    assert plan["profile"] == "paths:" + path
    assert plan["mypy"] == "false"
    assert plan["ruff_paths"] == '["tests/test_api/test_english_form.py"]'


def test_api_service_uses_its_router_regression():
    plan = outputs("push", ["apps/backend/src/services/detail_progress.py"])
    assert plan["profile"] == "paths:tests/test_api/test_ops.py"


def test_typechecker_configuration_change_runs_full_typecheck():
    plan = outputs("pull_request", ["pyproject.toml"])
    assert plan["mypy"] == plan["mypy_all"] == "true"
    assert plan["ruff_paths"] == '["."]'


def test_workflow():
    workflow = yaml.load(Path(".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"push", "pull_request", "workflow_dispatch"}
    assert set(workflow["jobs"]["scope"]["outputs"]) == set(outputs("push", []))
    assert outputs("workflow_dispatch", [])["profile"] == "full"
    assert outputs("push", ["scripts/poisson_model.py"])["backend"] == "false"
    assert all(Path(p).is_file() for p in targets("fast"))
