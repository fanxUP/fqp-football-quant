"""Install the local low-priority incremental lineup job, without restarting other agents."""

import os
import plistlib
import subprocess
from pathlib import Path

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    label = "local.fqp.english-reports"
    path = Path.home() / "Library/LaunchAgents" / (label + ".plist")
    logs = root / "data/analysis/stage4/bulk"
    logs.mkdir(parents=True, exist_ok=True)
    job = dict(
        Label=label,
        WorkingDirectory=str(root),
        ProgramArguments=[
            str(root / ".venv/bin/python"),
            "-B",
            "-m",
            "scripts.report_batch",
            "--requests",
            "24",
            "--apply",
        ],
        StartInterval=3600,
        RunAtLoad=True,
        Nice=15,
        ProcessType="Background",
        StandardOutPath=str(logs / "reports.log"),
        StandardErrorPath=str(logs / "reports.err"),
    )
    with path.open("xb") as stream:
        plistlib.dump(job, stream)
    subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)], check=True)
