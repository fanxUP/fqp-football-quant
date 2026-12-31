"""Daily provider refresh. Immutable candidate files, independent DB imports."""

import argparse
import csv
import fcntl
import hashlib
import json
import os
import subprocess
from datetime import UTC, datetime

import psycopg2

from scripts import (
    espn_performance,
    opta_performance,
    opta_season,
    reported_minutes,
    roster_identity,
    tm_history,
    tm_season,
)

ROOT = opta_season.ROOT.parent
KAGGLE = "https://www.kaggle.com/api/v1/datasets/"
REPO = "peteowen1/pannadata"


def request(url, path=None):
    args = [
        "/usr/bin/curl",
        "-fsSL",
        "--max-time",
        "900",
        "--connect-timeout",
        "20",
        "--retry",
        "1",
        url,
    ]
    if path:
        subprocess.run([*args, "-o", str(path)], check=True, stderr=subprocess.DEVNULL)
    else:
        return json.loads(subprocess.check_output(args, stderr=subprocess.DEVNULL))


def digest(path):
    with path.open("rb") as f:
        return "sha256:" + hashlib.file_digest(f, "sha256").hexdigest()


def refresh(name):
    root = ROOT / name
    root.mkdir(parents=True, exist_ok=True)
    changes = []
    if name == "opta":
        release = request(f"https://api.github.com/repos/{REPO}/releases/tags/opta-latest")
        assets = {a["name"]: a for a in release["assets"]}
        files = [
            "opta_fixtures",
            "opta_lineups",
            "opta_player_stats",
            "events_FA_Cup",
            "events_UCL",
            "events_UEL",
            "events_Club_World_Cup",
        ]
        for key in files:
            item = assets[key + ".parquet"]
            path = root / (key.removeprefix("opta_") + ".parquet")
            if path.exists() and digest(path) == item["digest"]:
                continue
            tmp = path.with_suffix(".part")
            request(f"https://github.com/{REPO}/releases/download/opta-latest/{key}.parquet", tmp)
            if digest(tmp) != item["digest"]:
                raise ValueError("digest mismatch")
            changes.append((tmp, path))
    else:
        version = int(request(KAGGLE + "view/davidcariboo/player-scores")["currentVersionNumber"])
        marker = root / "version"
        if (
            marker.exists()
            and int(marker.read_text()) >= version
            and all(
                (root / (n + ".csv")).exists()
                for n in ["games", "game_lineups", "appearances", "transfers"]
            )
        ):
            return 0
        for key in ["games", "game_lineups", "appearances", "transfers"]:
            path = root / (key + ".csv")
            tmp = path.with_suffix(".part")
            request(
                KAGGLE
                + f"download/davidcariboo/player-scores/{key}.csv?datasetVersionNumber={version}",
                tmp,
            )
            with tmp.open(encoding="utf-8-sig") as f:
                header = next(csv.reader(f))
                if ("transfer_date" if key == "transfers" else "game_id") not in header:
                    raise ValueError("CSV schema")
            if path.exists():
                with path.open(encoding="utf-8-sig") as f:
                    if (
                        not set(next(csv.reader(f))) <= set(header)
                        or tmp.stat().st_size < path.stat().st_size * 0.95
                    ):
                        raise ValueError("CSV regression")
            changes.append((tmp, path))
    for tmp, path in changes:
        tmp.replace(path)
    if name == "tm":
        marker.write_text(str(version))
    return len(changes)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / "feeds.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = {}

        def step(key, fn):
            try:
                state[key] = {"ok": True, "changed": fn()}
            except Exception as exc:
                state[key] = {"ok": False, "error": type(exc).__name__}
            state[key]["at"] = datetime.now(UTC).isoformat()
            print(key, state[key], flush=True)
            if args.apply:
                tmp = ROOT / "feeds.tmp"
                tmp.write_text(json.dumps(state))
                tmp.replace(ROOT / "feeds.json")

        def ingest(fn):
            db = psycopg2.connect(
                os.getenv("DATABASE_URL") or "dbname=fqp",
                options="-c lock_timeout=500 -c statement_timeout=15000",
            )
            try:
                db.autocommit = True
                result = fn(db, args.apply)
                if fn in (reported_minutes.run, reported_minutes.opta_minutes):
                    return result
            finally:
                db.close()

        for provider, functions in [
            ("opta", [opta_season.run, opta_performance.run, opta_performance.events]),
            ("tm", [tm_season.run, tm_history.run]),
        ]:
            if args.apply:
                step(provider, lambda p=provider: refresh(p))
            for fn in functions:
                step(fn.__module__ + "." + fn.__name__, lambda f=fn: ingest(f))
        step("scripts.espn_performance.run", lambda: ingest(espn_performance.run))
        step("reported_minutes", lambda: ingest(reported_minutes.run))
        step("opta_minutes", lambda: ingest(reported_minutes.opta_minutes))
        step("rosters", lambda: roster_identity.daily(ROOT / "rosters14", args.apply))
        report = state["rosters"].get("changed", {})
        if report.get("failed") or report.get("linked", {}).get("errors"):
            state["rosters"]["ok"] = False
            if args.apply:
                tmp = ROOT / "feeds.tmp"
                tmp.write_text(json.dumps(state))
                tmp.replace(ROOT / "feeds.json")
        if not all(v["ok"] for v in state.values()):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
