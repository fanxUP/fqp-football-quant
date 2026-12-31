"""Local component delivery. Never invoke launchctl or apply migrations."""

import argparse
import fcntl
import json
import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from scripts.local.local_process_supervisor import BUILDS, CONTROL, ROOT

WEB = ROOT / "apps/frontend"
CURRENT = BUILDS / "current"


def control(action="status"):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(25)
        try:
            client.connect(str(CONTROL))
        except OSError as exc:
            if not CONTROL.exists() and (BUILDS / "legacy.pid").is_file():
                from scripts.local.legacy_control import legacy_control

                return legacy_control(action)
            raise SystemExit("组件控制不可用，请在维护窗口启用新版监管器") from exc
        client.sendall(action.encode() + b"\n")
        with client.makefile("rb") as stream:
            return json.loads(stream.readline())


def select_build(path: Path | None):
    if path is None:
        CURRENT.unlink(missing_ok=True)
        return
    link = BUILDS / ".next"
    link.unlink(missing_ok=True)
    link.symlink_to(path.name)
    link.replace(CURRENT)


def restart(component, before, expected=None):
    state = control(component)
    port = state["ports"][component]
    route = "/health" if component == "backend" else "/"
    opener = build_opener(ProxyHandler({}))
    for _ in range(20):
        time.sleep(1)
        try:
            with opener.open(f"http://127.0.0.1:{port}{route}", timeout=2) as response:
                if response.status != 200:
                    continue
                if component == "frontend":
                    body = response.read()
                    if expected is None and b"/@vite/client" not in body:
                        continue
                    if expected is not None and body != expected:
                        continue
        except OSError:
            continue
        after = control()["pids"]
        if (
            component not in after
            or component not in state["pids"]
            or after[component] != state["pids"][component]
            or after[component] == before.get(component)
        ):
            raise RuntimeError("目标进程未稳定启动")
        print("进程变更前后", before, after)
        for name in before.keys() - {component}:
            if after.get(name) != before[name]:
                print(f"注意：{name} 进程同时发生变化，请核查日志")
        return
    raise RuntimeError("组件健康检查超时")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["dev", "build", "publish", "api", "status"])
    parser.add_argument("release", nargs="?")
    args = parser.parse_args()
    if args.action == "dev":
        target = "http://127.0.0.1:" + os.getenv("FQP_BACKEND_PORT", "8080")
        os.environ["VITE_PROXY_TARGET"] = target
        os.execvp(
            "npm",
            [
                "npm",
                "--prefix",
                str(WEB),
                "run",
                "dev",
                "--",
                "--host",
                "127.0.0.1",
                "--port",
                "8067",
                "--strictPort",
            ],
        )
    if args.action == "status":
        print("当前前端", CURRENT.resolve().name if CURRENT.is_symlink() else "dev")
        print(control())
        return
    BUILDS.mkdir(parents=True, exist_ok=True)
    with (BUILDS / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "build":
            path = Path(tempfile.mkdtemp(prefix="web-", dir=BUILDS))
            subprocess.run(
                ["nice", "-n", "15", "npm", "run", "build", "--", "--outDir", str(path)],
                env={**os.environ, "GOMAXPROCS": "2", "RAYON_NUM_THREADS": "2"},
                cwd=WEB,
                check=True,
            )
            (path / "index.html").read_bytes()
            (BUILDS / (path.name + ".ready")).touch()
            print(path.name)
            return
        before = control()["pids"]
        if args.action == "api":
            restart("backend", before)
            return
        name = args.release or ""
        if name == "dev":
            path = expected = None
        else:
            path = BUILDS / name
            if (
                not name.startswith("web-")
                or Path(name).name != name
                or path.is_symlink()
                or not (BUILDS / (name + ".ready")).is_file()
            ):
                parser.error("请指定 build 成功输出的版本目录名")
            expected = (path / "index.html").read_bytes()
            if not expected.strip():
                parser.error("构建首页为空")
        previous = CURRENT.resolve() if CURRENT.is_symlink() else None
        print("原版本", previous.name if previous else "dev")
        select_build(path)
        try:
            restart("frontend", before, expected)
        except Exception, KeyboardInterrupt, SystemExit:
            select_build(previous)
            restart(
                "frontend",
                control()["pids"],
                (previous / "index.html").read_bytes() if previous else None,
            )
            raise


if __name__ == "__main__":
    main()
