"""Install the local low-priority daily season feed job, without restarting other agents."""

import argparse
import os
import plistlib
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    live = parser.parse_args().live
    label = "local.fqp.live-squads" if live else "local.fqp.season-feeds"
    path = Path.home() / "Library/LaunchAgents" / (label + ".plist")
    logs = root / "data/analysis/stage4/bulk"
    logs.mkdir(parents=True, exist_ok=True)
    env = {"PYTHONPATH": str(logs.parent / "duck")}
    proxy = urlsplit(os.getenv("HTTPS_PROXY", ""))
    if (
        proxy.hostname in ("localhost", "127.0.0.1")
        and proxy.port
        and proxy.scheme in ("http", "https")
        and not proxy.username
    ):
        env["HTTPS_PROXY"] = f"{proxy.scheme}://{proxy.hostname}:{proxy.port}"
    program_arguments = [
        str(root / ".venv/bin/python"),
        "-B",
        "-m",
        "scripts.season_feeds",
        "--apply",
    ]
    job = dict(
        Label=label,
        WorkingDirectory=str(root),
        ProgramArguments=program_arguments,
        StartCalendarInterval=dict(Hour=10, Minute=25),
        EnvironmentVariables=env,
        RunAtLoad=True,
        Nice=15,
        ProcessType="Standard",
        StandardOutPath=str(logs / "feeds.log"),
        StandardErrorPath=str(logs / "feeds.err"),
    )
    if live:
        job.pop("StartCalendarInterval")
        job.update(
            StartInterval=600,
            ProgramArguments=[*program_arguments[:3], "scripts.live_squads"],
            StandardOutPath=str(logs / "live.log"),
            StandardErrorPath=str(logs / "live.err"),
        )
    with path.open("xb") as stream:
        plistlib.dump(job, stream)
    subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)], check=True)
