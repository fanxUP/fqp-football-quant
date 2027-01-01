import sys

import pytest

from scripts.local import components, local_process_supervisor


@pytest.fixture
def builds(tmp_path, monkeypatch):
    monkeypatch.setattr(components, "BUILDS", tmp_path)
    monkeypatch.setattr(components, "CURRENT", tmp_path / "current")
    monkeypatch.setattr(components, "control", lambda: {"pids": {"frontend": 42}})
    monkeypatch.setattr(sys, "argv", ["components", "publish", "web-new"])
    return tmp_path


@pytest.mark.parametrize("previous", [None, "web-old"])
def test_connection_loss_restores_previous_frontend(builds, previous, monkeypatch):
    for name in ("web-old", "web-new"):
        (builds / name).mkdir()
        (builds / name / "index.html").write_text(name)
        (builds / (name + ".ready")).touch()
    if previous:
        components.select_build(builds / previous)
    attempts = []

    def restart(component, before, expected):
        attempts.append((component, expected))
        if len(attempts) == 1:
            raise SystemExit("offline")

    monkeypatch.setattr(components, "restart", restart)
    with pytest.raises(SystemExit, match="offline"):
        components.main()
    assert attempts == [("frontend", b"web-new"), ("frontend", b"web-old" if previous else None)]
    if previous:
        assert components.CURRENT.resolve() == builds / previous
    else:
        assert not components.CURRENT.is_symlink()


def test_unfinished_build_never_restarts(builds, monkeypatch):
    (builds / "web-new").mkdir()
    monkeypatch.setattr(components, "restart", lambda *args: pytest.fail("unexpected restart"))
    with pytest.raises(SystemExit) as error:
        components.main()
    assert error.value.code == 2
    assert not components.CURRENT.is_symlink()


def test_frontend_does_not_inherit_backend_config(tmp_path, monkeypatch):
    monkeypatch.setattr(local_process_supervisor, "BUILDS", tmp_path)
    calls = []
    monkeypatch.setattr(
        local_process_supervisor.subprocess, "Popen", lambda cmd, **kw: calls.append((cmd, kw))
    )
    spec = local_process_supervisor.build_process_specs(
        python_bin="python", backend_port=1, frontend_port=2
    )[1]
    env = {"VITE_PROXY_TARGET": "http://127.0.0.1:1", "DATABASE_URL": "private"}
    local_process_supervisor._start(spec, env)
    assert calls[0][0][-1] == "--strictPort"
    (tmp_path / "web-new").mkdir()
    (tmp_path / "current").symlink_to("web-new")
    local_process_supervisor._start(spec, env)
    assert calls[1][0][-2:] == (str(tmp_path / "web-new"), "2")
    for _, options in calls:
        assert options["env"] == {"VITE_PROXY_TARGET": env["VITE_PROXY_TARGET"]}


def test_return_to_dev_restarts_only_frontend(builds, monkeypatch):
    previous = builds / "web-old"
    previous.mkdir()
    components.select_build(previous)
    calls = []
    monkeypatch.setattr(sys, "argv", ["components", "publish", "dev"])
    monkeypatch.setattr(components, "restart", lambda *args: calls.append(args))
    components.main()
    assert not components.CURRENT.is_symlink()
    assert calls == [("frontend", {"frontend": 42}, None)]


def test_dev_drops_live_backend(monkeypatch):
    monkeypatch.setenv("VITE_PROXY_TARGET", "http://127.0.0.1:8080")
    monkeypatch.setenv("FQP_BACKEND_PORT", "8080")
    monkeypatch.setattr(sys, "argv", ["components", "dev"])

    def check(cmd, args, env):
        assert cmd == "npm" and args[-2:] == ["run", "dev"]
        assert set(env) == {"PATH", "HOME"}
        raise SystemExit(0)

    monkeypatch.setattr(components.os, "execvpe", check)
    with pytest.raises(SystemExit) as exc:
        components.main()
    assert exc.value.code == 0
