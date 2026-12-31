"""StatsBomb Open Data, Ligue 1 2015/16. Keep only starting IDs and shot aggregates."""

import hashlib
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path("data/analysis/stage5/ind02")


def fetch(m, root=ROOT):
    fid = m["match_id"]
    path = root / f"{fid}.events"
    if path.exists():
        return
    try:
        raw = subprocess.check_output(
            [
                "curl",
                "-fsSL",
                "--max-time",
                "35",
                "--retry",
                "1",
                f"https://raw.githubusercontent.com/statsbomb/open-data/master/data/events/{fid}.json",
            ]
        )
        events = json.loads(raw)
        sides = []
        for s in ("home", "away"):
            team = m[s + "_team"][s + "_team_id"]
            rows = [e for e in events if e["team"]["id"] == team]
            xi = {p["player"]["id"]: p["position"]["id"] for p in rows[0]["tactics"]["lineup"]}
            if len(xi) != 11:
                raise ValueError(fid)
            shots = [e["shot"] for e in rows if "shot" in e]
            sides.append(
                dict(
                    xi=xi,
                    xg=sum(s["statsbomb_xg"] for s in shots),
                    shots=len(shots),
                    on=sum(
                        s["outcome"]["name"] in ("Goal", "Saved", "Saved To Post") for s in shots
                    ),
                )
            )
        path.write_text(json.dumps(dict(sha=hashlib.sha256(raw).hexdigest(), sides=sides)))
    except Exception as exc:
        print(fid, type(exc).__name__)


if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    path = ROOT / "7.json"
    if not path.exists():
        subprocess.run(
            [
                "curl",
                "-fsSL",
                "https://raw.githubusercontent.com/statsbomb/open-data/master/data/matches/7/27.json",
                "-o",
                str(path),
            ],
            check=True,
        )
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(fetch, json.loads(path.read_bytes())))
