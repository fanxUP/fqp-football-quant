"""Temporary opt-in for the running pre-socket macOS stack on default ports."""

import os
import signal
import subprocess
import time

from scripts.local.local_process_supervisor import BUILDS, CONTROL, ROOT

MARKER = BUILDS / "legacy.pid"
COMMANDS = {
    "frontend": "npm run dev --host 127.0.0.1 --port 8066",
    "backend": " -m uvicorn main:app --host 127.0.0.1 --port 8080",
    "worker": " -u -m scripts.official_crawler_stub",
    "scheduler": " -u -m scripts.jobs.run_scheduler",
}


def snapshot(owner):
    rows = subprocess.check_output(
        ["ps", "-axww", "-o", "pid=,ppid=,pgid=,command="], text=True, errors="replace"
    )
    found = {}
    valid = False
    for row in rows.splitlines():
        fields = row.split(None, 3)
        if len(fields) != 4:
            continue
        pid, parent, group, cmd = fields
        if pid == owner and parent == "1":
            valid = cmd.endswith(" -u -m scripts.local.local_process_supervisor")
        if parent == owner and group == pid:
            for name, suffix in COMMANDS.items():
                if cmd.rstrip().endswith(suffix):
                    if name in found:
                        raise SystemExit("组件进程不唯一")
                    found[name] = int(pid)
    if not valid or CONTROL.exists():
        raise SystemExit("旧监管器已失效")
    return found


def legacy_control(action):
    owner = MARKER.read_text().strip()
    if not owner.isdecimal() or action not in ("status", "frontend", "backend"):
        raise SystemExit("无效的过渡控制请求")
    cwd = subprocess.check_output(["lsof", "-a", "-p", owner, "-d", "cwd", "-Fn"], text=True)
    if f"n{ROOT}" not in cwd.splitlines():
        raise SystemExit("监管器目录不符")
    pids = snapshot(owner)
    if action != "status":
        if pids.keys() != COMMANDS.keys() or snapshot(owner) != pids:
            raise SystemExit("组件状态变化，停止操作")
        os.killpg(pids[action], signal.SIGTERM)
        for _ in range(40):
            time.sleep(0.5)
            current = snapshot(owner)
            if action in current and current[action] != pids[action]:
                pids = current
                break
        else:
            raise RuntimeError("旧监管器未完成组件重启")
    return {"ports": {"frontend": 8066, "backend": 8080}, "pids": pids, "mode": "legacy"}
