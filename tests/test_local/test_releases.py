import json

import pytest

from scripts.local import releases
from scripts.local.local_process_supervisor import build_process_specs
from scripts.local.pinned_job import job_root

TAG = "test-0123456789ab-tmpfirst"
OTHER = "test-0123456789ab-tmpsecond"


@pytest.fixture
def home(tmp_path):
    home = tmp_path.resolve()
    for tag in (TAG, OTHER):
        root = home / "releases" / tag
        root.mkdir(parents=True)
        releases.save(root / "manifest.json", dict(tag=tag, sandbox=True))
        (root / "requirements.txt").write_text("pinned")
        (root / "main.py").touch()
    (home / "requirements.txt").write_text("pinned")
    releases.save(home / "pins.json", {name: [TAG, None] for name in releases.NAMES})
    return home


def test_reject_wrong_environment_and_paths(home):
    for tag in (TAG, "../../main", None, "/tmp/bad"):
        with pytest.raises(ValueError):
            releases.release(home, tag, False)
    with pytest.raises(ValueError):
        releases.build(releases.SOURCE / "test")
    with pytest.raises(ValueError):
        releases.initialize(home, TAG, True)


def test_job_uses_only_accepted_scheduler_pin(home):
    previous = job_root(home, True)
    pins = json.loads((home / "pins.json").read_text())
    pins["scheduler"] = [OTHER, TAG]
    releases.save(home / "pins.json", pins)
    assert job_root(home, True).name == OTHER
    assert previous.name == TAG
    with pytest.raises(ValueError):
        job_root(home)


def test_clean_import_path_and_dependency_guard(home):
    backend = build_process_specs(python_bin="python", backend_port=1, frontend_port=2)[0]
    env = dict(FQP_SANDBOX="dev", PYTHONPATH="checkout", PYTHONHOME="bad")
    opts = releases.prepare(home, backend, env, TAG)
    assert opts["cwd"] == home / "releases" / TAG
    assert opts["env"]["FQP_RELEASE_ID"] == TAG
    assert opts["env"]["OFFICIAL_SOURCE_ENABLED"] == "false"
    assert "PYTHONPATH" not in opts["env"] and "PYTHONHOME" not in opts["env"]
    (opts["cwd"] / "requirements.txt").write_text("different")
    with pytest.raises(ValueError, match="依赖"):
        releases.prepare(home, backend, env, TAG)


def test_no_stop_when_missing_release_or_worker_window(home):
    specs = build_process_specs(python_bin="python", backend_port=1, frontend_port=2)
    for spec in (specs[0], specs[2]):
        for request in (dict(action="rollback"), dict(action="publish", tag="../invalid")):
            with pytest.raises(ValueError):
                releases.switch(
                    home, spec, {}, {spec.name: object()}, request, lambda _: pytest.fail("stop")
                )
