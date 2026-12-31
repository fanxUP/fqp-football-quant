"""Generate a standalone user LaunchAgent for the local fqp database."""

import argparse
import plistlib
from pathlib import Path

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--paired", action="store_true", help="Generate separate local four-version forecast cycle"
    )
    paired = parser.parse_args().paired
    root = Path(__file__).resolve().parents[1]
    logs = root / "data/analysis/stage5"
    logs.mkdir(parents=True, exist_ok=True)
    label = "local.fqp.fixture-paired" if paired else "local.fqp.fixture-daily"
    command = (
        ["scripts.fixture_cycle", "--save", str(logs / "paired")]
        if paired
        else ["scripts.fixture_daily", "--due"]
    )
    job = dict(
        Label=label,
        WorkingDirectory=str(root),
        ProgramArguments=[str(root / ".venv/bin/python"), "-m", *command],
        RunAtLoad=True,
        StartInterval=900,
        ProcessType="Background",
        StandardOutPath=str(logs / ("paired.log" if paired else "daily.jsonl")),
        StandardErrorPath=str(logs / ("paired-errors.log" if paired else "daily.log")),
    )
    path = Path.home() / "Library/LaunchAgents" / (label + ".plist")
    with path.open("xb") as out:
        plistlib.dump(job, out)
