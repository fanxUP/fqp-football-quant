"""Fetch supporting evidence for one requested live fixture, in an isolated process."""

import json
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

if __name__ == "__main__":
    sys.path.append(str(Path(__file__).resolve().parents[1] / "data/analysis/stage4/libs"))
from scripts.fixture_fundamentals import supplements
from scripts.fixture_market import load_market

BASE = Path(__file__).resolve().parents[1] / "data/analysis/stage4"


def acquire(folder, forecast, target):
    from scripts.features import event_report
    from scripts.live_squads import ROOT as bulk
    from scripts.sources.titan007.client import TitanClient, acquisition_session

    issues = {}
    folder.mkdir(parents=True, exist_ok=True)
    (folder.parent / "budget").mkdir(exist_ok=True)
    mid = target["titan"]
    if mid:
        try:
            with acquisition_session(folder.parent / "budget", max_requests=4):
                client = TitanClient(timeout=4)
                for page, name in [
                    ("europe", "europe.js"),
                    ("handicap", "handicap-3.html"),
                    ("overunder", "overunder-3.html"),
                ]:
                    try:
                        url = (
                            f"https://1x2d.titan007.com/{int(mid)}.js"
                            if page == "europe"
                            else f"https://vip.titan007.com/changeDetail/{page}.aspx?id={int(mid)}&companyid=3&l=0"
                        )
                        body = client.get(url, referer="https://vip.titan007.com/")
                        with TemporaryDirectory() as tmp:
                            path = Path(tmp) / name
                            path.write_text(body)
                            if not load_market(path.parent, target):
                                raise ValueError("empty market")
                            shutil.copyfile(path, folder / name)
                    except Exception as exc:
                        issues[name] = type(exc).__name__
        except Exception as exc:
            issues["titan"] = type(exc).__name__
    league = forecast["league"]
    if league in ("eng.1", "eng.2", "eng.3", "eng.4"):
        with httpx.Client(timeout=4) as client:

            def summary(event):
                return event_report.summary(
                    bulk,
                    int(event),
                    lambda: client.get(
                        f"https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/summary",
                        params={"event": int(event)},
                    ),
                    pre=int(event) == int(forecast["event"]),
                )

            try:
                raw = summary(forecast["event"])
                path = folder / "007esp.json"
                path.write_text(json.dumps(raw))
                supplements(folder, forecast)
            except Exception as exc:
                (folder / "007esp.json").unlink(missing_ok=True)
                issues["ESPN"] = type(exc).__name__
                return issues
            if league == "eng.1":
                try:
                    shutil.copy2(BASE / "bulk/live-fpl.json", folder / "fpl.json")
                    supplements(folder, forecast)
                except Exception as exc:
                    (folder / "fpl.json").unlink(missing_ok=True)
                    issues["FPL"] = type(exc).__name__
            for team in raw.get("lastFiveGames", [])[:2]:
                for game in team.get("events", [])[:5]:
                    event = int(game["id"])
                    path = folder / f"{event}.json"
                    cache = folder.parent / f"{event}.json"
                    try:
                        if cache.exists():
                            shutil.copyfile(cache, path)
                        else:
                            path.write_text(json.dumps(summary(event)))
                        if not any(
                            s["event"] == str(event)
                            for s in supplements(folder, forecast)[0].values()
                        ):
                            raise ValueError("unmatched")
                        if not cache.exists():
                            shutil.copyfile(path, cache)
                    except Exception as exc:
                        path.unlink(missing_ok=True)
                        issues[str(event)] = type(exc).__name__
    return issues


if __name__ == "__main__":
    from datetime import datetime

    folder = Path(sys.argv[1])
    a, mid = json.load(sys.stdin)
    issues = acquire(
        folder,
        a,
        dict(titan=mid, timing_verified=True, kickoff=datetime.fromisoformat(a["kickoff"])),
    )
    (folder / "issues.json").write_text(json.dumps(issues))
