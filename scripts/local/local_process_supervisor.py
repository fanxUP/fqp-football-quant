"""Supervise the four host application processes without Docker Desktop."""

from __future__ import annotations

import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class ProcessSpec:
    name: str
    command: tuple[str, ...]
    cwd: Path


def build_process_specs(
    *,
    python_bin: str,
    backend_port: int,
    frontend_port: int,
) -> tuple[ProcessSpec, ...]:
    """Return the independently supervised host process definitions."""
    return (
        ProcessSpec(
            "backend",
            (
                python_bin,
                "-m",
                "uvicorn",
                "main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(backend_port),
            ),
            ROOT,
        ),
        ProcessSpec(
            "frontend",
            (
                "npm",
                "--prefix",
                str(ROOT / "apps/frontend"),
                "run",
                "dev",
                "--",
                "--host",
                "127.0.0.1",
                "--port",
                str(frontend_port),
            ),
            ROOT,
        ),
        ProcessSpec(
            "worker",
            (python_bin, "-u", "-m", "scripts.official_crawler_stub"),
            ROOT,
        ),
        ProcessSpec(
            "scheduler",
            (python_bin, "-u", "-m", "scripts.jobs.run_scheduler"),
            ROOT,
        ),
    )


CONTROL = ROOT / ".runtime/local-components.sock"
BUILDS = ROOT / ".runtime/frontend-builds"


def _start(spec: ProcessSpec, environment: dict[str, str]) -> subprocess.Popen[bytes]:
    print(f"[fqp-local-stack] starting {spec.name}", flush=True)
    if environment.get("FQP_PINNED_HOST") == "1":
        from scripts.local.releases import prepare

        tag = json.loads((ROOT / "pins.json").read_text())[spec.name][0]
        return subprocess.Popen(**prepare(ROOT, spec, environment, tag))
    command = spec.command
    if spec.name == "frontend":
        current = BUILDS / "current"
        if current.is_symlink():
            command = (
                "node",
                str(ROOT / "apps/frontend/stable.mjs"),
                os.path.realpath(current),
                command[-1],
            )
        else:
            command = (*command, "--strictPort")
        environment = {
            k: environment[k] for k in ("PATH", "HOME", "VITE_PROXY_TARGET") if k in environment
        }
    return subprocess.Popen(
        command,
        cwd=spec.cwd,
        env=environment,
        start_new_session=True,
    )


def _stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=15)
    except ProcessLookupError, subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def main() -> None:
    backend_port = int(os.getenv("FQP_BACKEND_PORT", "8080"))
    frontend_port = int(os.getenv("FQP_FRONTEND_PORT", "8066"))
    python_bin = os.getenv("FQP_PYTHON_BIN", sys.executable)
    specs = build_process_specs(
        python_bin=python_bin,
        backend_port=backend_port,
        frontend_port=frontend_port,
    )
    environment = os.environ.copy()
    environment.update(
        {
            "FQP_ODDS_DISPATCH_OWNER": "worker",
            "FQP_SCHEDULER_HEARTBEAT_MODE": "local",
            "FQP_API_HEALTH_URL": f"http://127.0.0.1:{backend_port}/health",
            "VITE_PROXY_TARGET": f"http://127.0.0.1:{backend_port}",
        }
    )

    managed = environment.get("FQP_PINNED_HOST") == "1"
    if managed:
        from scripts.local.releases import prepare, switch

        pins = json.loads((ROOT / "pins.json").read_text())
        for spec in specs:
            prepare(ROOT, spec, environment, pins[spec.name][0])

    stop_requested = False

    def request_stop(_signum: int, _frame: object) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    CONTROL.parent.mkdir(exist_ok=True)
    # Hold ownership until all four process groups have stopped.
    owner = CONTROL.with_suffix(".lock").open("a")
    try:
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        owner.close()
        raise SystemExit("本机监管器已运行") from None
    CONTROL.unlink(missing_ok=True)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(CONTROL))
    CONTROL.chmod(0o600)
    listener.listen(2)
    listener.settimeout(1)
    processes: dict[str, subprocess.Popen[bytes]] = {}
    for spec in specs:
        try:
            processes[spec.name] = _start(spec, environment)
        except (OSError, ValueError, KeyError) as exc:
            print(f"[fqp-local-stack] start {spec.name}: {exc}", flush=True)
    try:
        while not stop_requested:
            for spec in specs:
                process = processes.get(spec.name)
                exit_code = process.poll() if process else -1
                if exit_code is None:
                    continue
                print(
                    f"[fqp-local-stack] {spec.name} exited ({exit_code}); restarting",
                    flush=True,
                )
                time.sleep(2)
                if stop_requested:
                    break
                try:
                    processes[spec.name] = _start(spec, environment)
                except (OSError, ValueError, KeyError) as exc:
                    print(f"[fqp-local-stack] retry {spec.name}: {exc}", flush=True)
            try:
                client, _ = listener.accept()
            except TimeoutError:
                continue
            with client:
                client.settimeout(1)
                try:
                    with client.makefile("rb") as stream:
                        action = stream.readline(1024).rstrip(b"\n")
                    extra = {}
                    if managed:
                        try:
                            request = json.loads(action)
                            if not isinstance(request, dict):
                                raise ValueError("非法请求")
                            if request["action"] in ("publish", "rollback"):
                                selected = {spec.name: spec for spec in specs}[request["component"]]
                                switch(ROOT, selected, environment, processes, request, _stop)
                            elif request["action"] != "status":
                                raise ValueError("非法操作")
                        except Exception as exc:
                            extra["error"] = str(exc)
                        try:
                            extra["pins"] = json.loads((ROOT / "pins.json").read_text())
                        except ValueError, OSError:
                            extra["error"] = "版本记录不可读"
                    for spec in specs:
                        if (
                            not managed
                            and spec.name in ("backend", "frontend")
                            and action == spec.name.encode()
                        ):
                            if spec.name in processes:
                                _stop(processes[spec.name])
                            if not stop_requested:
                                processes[spec.name] = _start(spec, environment)
                    state = {
                        **extra,
                        "ports": {"backend": backend_port, "frontend": frontend_port},
                        "pids": {
                            name: proc.pid
                            for name, proc in processes.items()
                            if proc.poll() is None
                        },
                    }
                    client.sendall(json.dumps(state).encode() + b"\n")
                except (OSError, ValueError, KeyError) as exc:
                    print(f"[fqp-local-stack] component control: {exc}", flush=True)
    finally:
        listener.close()
        CONTROL.unlink(missing_ok=True)
        for spec in reversed(specs):
            if spec.name in processes:
                _stop(processes[spec.name])
        owner.close()


if __name__ == "__main__":
    main()
