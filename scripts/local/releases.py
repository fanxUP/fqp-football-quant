"""Build pinned local releases and control an explicitly initialized external host."""

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

SOURCE = Path(__file__).resolve().parents[2]
NAMES = ("backend", "frontend", "scheduler", "worker")
INPUTS = (
    "apps",
    "scripts",
    "ops/local/run_all_local.sh",
    "configs",
    "templates",
    "sql",
    "main.py",
    "requirements.txt",
    "VERSION",
    "pyproject.toml",
)


def save(path, payload):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, sort_keys=True))
    tmp.replace(path)


def build(home, sandbox=False):
    if home.is_relative_to(SOURCE) or SOURCE.is_relative_to(home):
        raise ValueError("发布目录必须独立于源码")
    base = home / "releases"
    base.mkdir(parents=True, exist_ok=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=SOURCE).decode().strip()
    stage = Path(tempfile.mkdtemp(dir=base))
    try:
        if sandbox:
            files = subprocess.check_output(
                [
                    "git",
                    "ls-files",
                    "-z",
                    "--cached",
                    "--others",
                    "--exclude-standard",
                    "--",
                    *INPUTS,
                ],
                cwd=SOURCE,
            )
            for raw in files.split(b"\0"):
                if not raw:
                    continue
                path = Path(os.fsdecode(raw))
                if (SOURCE / path).is_symlink() or path.name.startswith(".env"):
                    raise ValueError(path)
                (stage / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(SOURCE / path, stage / path)
        else:
            archive = stage / "source.tar"
            subprocess.run(
                ["git", "archive", "-o", archive, revision, *INPUTS], cwd=SOURCE, check=True
            )
            shutil.unpack_archive(archive, stage, filter="data")
            archive.unlink()
        web = stage / "apps/frontend"
        env = {
            "HOME": os.environ["HOME"],
            "PATH": os.environ["PATH"],
            "GOMAXPROCS": "2",
            "RAYON_NUM_THREADS": "2",
        }
        if sandbox:
            shutil.copytree(
                SOURCE / "apps/frontend/node_modules", web / "node_modules", symlinks=True
            )
        else:
            subprocess.run(["npm", "ci", "--no-audit", "--no-fund"], cwd=web, env=env, check=True)
        subprocess.run(["nice", "-n", "15", "npm", "run", "build"], cwd=web, env=env, check=True)
        (web / "dist/index.html").read_bytes()
        tag = ("test-" if sandbox else "git-") + revision[:12] + "-" + stage.name
        for name in (".runtime", "data", ".venv"):
            (stage / name).symlink_to(home / name, target_is_directory=True)
        save(stage / "manifest.json", dict(tag=tag, revision=revision, sandbox=sandbox))
        stage.rename(base / tag)
        return tag
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def release(home, tag, sandbox):
    if not isinstance(tag, str) or not re.fullmatch(r"(git|test)-[a-f0-9]{12}-tmp[\w-]+", tag):
        raise ValueError("无效版本")
    path = home / "releases" / tag
    info = json.loads((path / "manifest.json").read_text())
    if path.resolve() != path or info["tag"] != tag or info["sandbox"] is not sandbox:
        raise ValueError("版本与环境不匹配")
    return path


def initialize(home, tag, sandbox=False):
    root = release(home, tag, sandbox)
    if (home / "scripts").exists() or (home / "pins.json").exists():
        raise ValueError("宿主已初始化")
    files = (
        "scripts/__init__.py",
        "scripts/local/__init__.py",
        "scripts/local/releases.py",
        "scripts/local/pinned_job.py",
        "scripts/local/local_process_supervisor.py",
        "scripts/local/local_stack_launch_agent.py",
        "ops/local/run_all_local.sh",
        "requirements.txt",
    )
    if not all((root / name).is_file() for name in files):
        raise ValueError("版本缺少隔离宿主文件，请先提交完整版本")
    runner = (root / "ops/local/run_all_local.sh").read_text()
    entry = 'exec "$PYTHON_BIN" -u -m scripts.local.local_process_supervisor'
    if runner.count(entry) != 1:
        raise ValueError("启动入口不兼容")
    for name in files:
        (home / name).parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(root / name, home / name)
    (home / "ops/local/run_all_local.sh").write_text(
        runner.replace(
            entry,
            "unset PYTHONPATH PYTHONHOME VIRTUAL_ENV\n"
            "export FQP_PINNED_HOST=1 PYTHONNOUSERSITE=1\n"
            'export FQP_PYTHON_BIN="$PROJECT_ROOT/.venv/bin/python"\n'
            'exec "$FQP_PYTHON_BIN" -u -m scripts.local.local_process_supervisor',
        )
    )
    for name in (".runtime", "data"):
        (home / name).mkdir(exist_ok=True)
    save(home / "pins.json", {name: [tag, None] for name in NAMES})


def prepare(home, spec, env, tag):
    root = release(home, tag, env.get("FQP_SANDBOX") in {"dev", "test"})
    if env.get("FQP_SANDBOX") in {"dev", "test"}:
        env = dict(env, OFFICIAL_SOURCE_ENABLED="false")
    command = spec.command
    if spec.name == "frontend":
        web = root / "apps/frontend"
        command = ("node", str(web / "stable.mjs"), str(web / "dist"), command[-1])
        (web / "dist/index.html").read_bytes()
        if not (web / "stable.mjs").is_file():
            raise ValueError("缺少前端入口")
        env = {k: env[k] for k in ("HOME", "PATH", "VITE_PROXY_TARGET")}
    else:
        if (home / "requirements.txt").read_bytes() != (root / "requirements.txt").read_bytes():
            raise ValueError("Python 依赖变化需要独立运行环境")
        entry = {
            "backend": "main.py",
            "worker": "scripts/official_crawler_stub.py",
            "scheduler": "scripts/jobs/run_scheduler.py",
        }[spec.name]
        if not (root / entry).is_file():
            raise ValueError("缺少组件入口")
        env = {k: v for k, v in env.items() if k not in {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"}}
        env.update(FQP_RELEASE_ID=tag, PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    return dict(args=command, cwd=root, env=env, start_new_session=True)


def ready(name, proc, options, started):
    root = options["cwd"]
    opener = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        time.sleep(0.25)
        if proc.poll() is not None:
            break
        try:
            if name in ("frontend", "backend"):
                route = "/" if name == "frontend" else "/health/ready"
                with opener.open(
                    f"http://127.0.0.1:{options['args'][-1]}{route}", timeout=1
                ) as response:
                    body = response.read()
                if name == "frontend":
                    if body != (root / "apps/frontend/dist/index.html").read_bytes():
                        continue
                elif json.loads(body).get("status") != "ok":
                    continue
            else:
                heartbeat = root / ".runtime" / (name + "_heartbeat.json")
                if heartbeat.stat().st_mtime_ns < started or not json.loads(
                    heartbeat.read_text()
                ).get("heartbeat_at"):
                    continue
                if (
                    name == "scheduler"
                    and int((root / ".runtime/scheduler.pid").read_text()) != proc.pid
                ):
                    continue
            time.sleep(0.5)
            if proc.poll() is None:
                return
        except OSError, ValueError:
            continue
    raise RuntimeError(name + " 启动失败")


def switch(home, spec, env, processes, request, stop):
    name = spec.name
    pins = json.loads((home / "pins.json").read_text())
    previous, backup = pins[name]
    if name == "worker" and request.get("maintenance") is not True:
        raise ValueError("采集进程需要明确维护窗口")
    target = backup if request["action"] == "rollback" else request["tag"]
    if not target or target == previous:
        raise ValueError("无可切换版本")
    new = prepare(home, spec, env, target)
    old = prepare(home, spec, env, previous)

    def replace(options):
        if name in processes:
            stop(processes[name])
            processes[name].wait(timeout=5)
        started = time.time_ns()
        processes[name] = subprocess.Popen(**options)
        ready(name, processes[name], options, started)

    try:
        replace(new)
        pins[name] = [target, previous]
        save(home / "pins.json", pins)
    except Exception as exc:
        try:
            replace(old)
        except Exception as recovery:
            raise RuntimeError("回滚失败，请检查组件日志") from recovery
        raise RuntimeError("发布失败，已恢复原版本") from exc


def send(home, request):
    if not (home / "pins.json").is_file():
        raise ValueError("不是已初始化的隔离宿主")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(110)
        client.connect(str(home / ".runtime/local-components.sock"))
        client.sendall(json.dumps(request).encode() + b"\n")
        result = json.loads(client.makefile("rb").readline())
    if "pins" not in result or result.get("error"):
        raise RuntimeError(result.get("error", "非隔离监管器"))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("home", type=Path)
    parser.add_argument("action", choices=("build", "init", "status", "publish", "rollback"))
    parser.add_argument("component", nargs="?", choices=NAMES)
    parser.add_argument("--tag")
    parser.add_argument("--maintenance", action="store_true")
    args = parser.parse_args()
    home = args.home.resolve()
    if args.action == "build":
        print(build(home))
    elif args.action == "init":
        initialize(home, args.tag)
    else:
        print(
            send(
                home,
                dict(
                    action=args.action,
                    component=args.component,
                    tag=args.tag,
                    maintenance=args.maintenance,
                ),
            )
        )


if __name__ == "__main__":
    main()
