"""Unscored StatsBomb Open Data reserve. Regulation events by player and position."""

import hashlib
import json
import subprocess
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path("data/analysis/stage5/ind04")
BASE = "https://raw.githubusercontent.com/statsbomb/open-data/master/data"
SOURCES = ("16/4", "16/1", "16/2", "9/281", "12/27")


def aggregate(events, team):
    players = defaultdict(Counter)
    for e in events:
        if e["period"] > 2 or e["team"]["id"] != team or "player" not in e:
            continue
        row = players[e["player"]["id"], e.get("position", {}).get("name")]
        kind = e["type"]["name"]
        row["events"] += 1
        if kind == "Shot":
            row["shots"] += 1
            row["xg"] += e["shot"]["statsbomb_xg"]
        if kind == "Pass":
            row["passes"] += 1
            row["completed"] += int("outcome" not in e["pass"])
            row["key_passes"] += int("assisted_shot_id" in e["pass"])
        if kind in ("Interception", "Block", "Clearance", "Ball Recovery", "Duel", "Goal Keeper"):
            row[kind] += 1
    if len(players) < 11:
        raise ValueError(team)
    return dict(
        team=team,
        xg=sum(p["xg"] for p in players.values()),
        players=[dict(player=i, position=pos, **p) for (i, pos), p in players.items()],
    )


def download(name):
    return subprocess.check_output(
        ["curl", "-fsSL", "--max-time", "25", "--retry", "1", f"{BASE}/{name}.json"]
    )


def reserve(m):
    fid = m["match_id"]
    path = ROOT / f"{fid}.roles"
    if path.exists():
        return
    try:
        raw = download(f"events/{fid}")
        events = json.loads(raw)
        sides = [aggregate(events, m[s + "_team"][s + "_team_id"]) for s in ("home", "away")]
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                dict(match=fid, sha=hashlib.sha256(raw).hexdigest(), sides=sides), allow_nan=False
            )
        )
        tmp.replace(path)
    except Exception as exc:
        print(fid, type(exc).__name__)


if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(3) as pool:
        for source in SOURCES:
            path = ROOT / (source.replace("/", "-") + ".json")
            if not path.exists():
                path.write_bytes(download("matches/" + source))
            games = json.loads(path.read_bytes())
            list(pool.map(reserve, games))
            print(source, len(games), flush=True)
