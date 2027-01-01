"""Opt-in integration smoke against the running dev sandbox only."""

import json
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from scripts.local import releases
from scripts.local.sandbox import environment


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return str(sock.getsockname()[1])


def check(home):
    env = environment("dev")
    env.update(
        FQP_PINNED_HOST="1",
        OFFICIAL_SOURCE_ENABLED="false",
        FQP_BACKEND_PORT=port(),
        FQP_FRONTEND_PORT=port(),
    )
    assert env["FQP_BACKEND_PORT"] != env["FQP_FRONTEND_PORT"]
    a, b = [releases.build(home, True) for _ in range(2)]
    releases.initialize(home, a, True)
    subprocess.run(["bash", "-n", home / "ops/local/run_all_local.sh"], check=True)
    assert "export FQP_PINNED_HOST=1" in (home / "ops/local/run_all_local.sh").read_text()
    assert (home / "scripts/local/pinned_job.py").is_file()
    (home / ".runtime/sandbox").mkdir()
    (home / ".runtime/sandbox/dev").symlink_to(env["HOME"], target_is_directory=True)

    def request(action="status", **kwargs):
        return releases.send(home, dict(action=action, **kwargs))

    def teams():
        url = "http://127.0.0.1:" + env["FQP_FRONTEND_PORT"] + "/api/teams"
        with build_opener(ProxyHandler({})).open(url, timeout=3) as response:
            assert len(json.load(response)["teams"]) == 8

    proc = subprocess.Popen(
        [sys.executable, "-m", "scripts.local.local_process_supervisor"], cwd=home, env=env
    )
    try:
        for _ in range(60):
            time.sleep(0.25)
            if proc.poll() is not None:
                raise RuntimeError("supervisor exited")
            try:
                teams()
                break
            except OSError:
                continue
        teams()
        state = request()
        assert set(state["pids"]) == set(releases.NAMES)
        try:
            request("publish", component="worker", tag=b)
        except RuntimeError as exc:
            assert "维护窗口" in str(exc)
        else:
            raise AssertionError("worker not protected")
        assert request() == state
        for name in releases.NAMES:
            for action, expected in (("publish", b), ("rollback", a)):
                after = request(action, component=name, tag=b, maintenance=name == "worker")
                assert after["pins"][name][0] == expected
                assert [
                    key for key in releases.NAMES if state["pids"][key] != after["pids"][key]
                ] == [name]
                cwd = subprocess.check_output(
                    ["lsof", "-a", "-p", str(after["pids"][name]), "-d", "cwd", "-Fn"], text=True
                )
                assert "n" + str(home / "releases" / expected) in cwd.splitlines(), cwd
                teams()
                print(name, action, "OK")
                state = after
        (home / "releases" / b / "main.py").write_text("raise SystemExit(1)")
        try:
            request("publish", component="backend", tag=b)
        except RuntimeError as exc:
            assert "已恢复" in str(exc), str(exc)
        else:
            raise AssertionError("bad version accepted")
        after = request()
        assert after["pins"] == state["pins"]
        assert all(after["pids"][n] == state["pids"][n] for n in releases.NAMES if n != "backend")
        teams()
        print("automatic rollback OK")
    finally:
        proc.terminate()
        proc.wait(timeout=75)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir="/tmp") as directory:
        check(Path(directory).resolve())
