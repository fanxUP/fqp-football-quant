"""Resolve a standalone launchd job once, at the scheduler's accepted version."""

import json
import os
import sys
from pathlib import Path

from scripts.local.releases import release

HOME = Path(__file__).resolve().parents[2]


def job_root(home, sandbox=False):
    pins = json.loads((home / "pins.json").read_text())
    return release(home, pins["scheduler"][0], sandbox)


if __name__ == "__main__":
    if os.getenv("FQP_SANDBOX") or len(sys.argv) < 2 or not sys.argv[1].startswith("scripts."):
        raise SystemExit("需要指定正式计划任务模块")
    root = job_root(HOME)
    os.chdir(root)
    for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
        os.environ.pop(key, None)
    os.environ.update(FQP_PINNED_HOST="1", FQP_RELEASE_ID=root.name, PYTHONNOUSERSITE="1")
    python = str(HOME / ".venv/bin/python")
    os.execv(python, [python, "-B", "-m", *sys.argv[1:]])
